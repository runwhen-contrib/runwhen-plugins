"""check: what the connection's account may do on each host, one verdict per declared rule.

Linux has no permission API to ask, so the check probes, per host of the connection:

1. `id` (as `probe`): the login works; the uid and user name; sshexec also reports whether the
   connection uses sudo and whether the host key was verified.
2. one `command -v <program>` per program the rules name, each after an `echo @@<program>`
   marker: the program is installed and on the account's PATH (its path, or nothing).
3. for rules with `root: true` on a host where the account is not root and the connection uses
   sudo: one `sudo -n -l <path>` per program, after the same markers. `sudo -l` with a command
   prints its path only when the sudoers policy lets the account run it without a password.

A rule is `{command: <program>}` or `{command: <program>, root: true}`
(connectors/linux-ssh/schemas/linux-ssh-permission.json). It is granted on a host when the
program is there (and, for root, the account is root or may sudo it without a password), and
the verdict over the connection's hosts is granted (all), partial (some: scope lists them),
or denied (none). A host that cannot be reached is left out of the verdict and named in the
evidence; when no host answers, the check fails with the hosts' error (permission_denied when
every host refused the credential, so a bad credential is not reported as `denied` rules).
"""

import re
from collections.abc import Mapping

from runwhen_capability import permissions
from runwhen_capability.contracts import permission_hash

from . import ssh
from .errors import RwError
from .util import clip, stamp

MAX_RULES = 500
MAX_PROGRAMS = 100
EVIDENCE_LIMIT = 400
PROGRAM = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$")
_ID = re.compile(r"uid=(\d+)(?:\(([^)]*)\))?")
_MARK = "@@"


def plain(value):
    """A JSON-plain copy of a value that may be an SDK AttrView (a read-only Mapping)."""
    if isinstance(value, Mapping):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    return value


def parse_rule(rule):
    """((program, root), None) for a rule this check evaluates, else (None, why)."""
    if not isinstance(rule, dict) or not rule:
        return None, "the rule is not an object"
    if set(rule) - {"command", "root"} or "command" not in rule:
        return None, "a rule is {command} or {command, root}"
    program = rule["command"]
    if not isinstance(program, str) or not PROGRAM.match(program):
        return None, "command must be a program name such as nvidia-smi (no path, no arguments)"
    root = rule.get("root", False)
    if not isinstance(root, bool):
        return None, "root must be true or false"
    return (program, root), None


def parse_id(text):
    """(uid, user) from `id` output, or (None, None)."""
    m = _ID.search(text or "")
    if not m:
        return None, None
    return int(m.group(1)), m.group(2) or None


def marker_script(items):
    """`echo @@<label>; <command>; ...` for each (label, command) pair: one remote call whose
    output parse_markers() splits back by label. `;` lets every command run whatever the one
    before it returned."""
    parts = []
    for label, command in items:
        parts.append(ssh.quote("echo", _MARK + label))
        parts.append(command)
    return "; ".join(parts)


def parse_markers(text):
    """{program: [lines printed after its marker]} from a marker script's stdout."""
    out, current = {}, None
    for line in (text or "").splitlines():
        if line.startswith(_MARK):
            current = line[len(_MARK):].strip()
            out.setdefault(current, [])
        elif current is not None and line.strip():
            out[current].append(line.strip())
    return out


def _trim(text):
    text = " ".join(str(text).split())
    return text if len(text) <= EVIDENCE_LIMIT else text[: EVIDENCE_LIMIT - 3] + "..."


def _entry(rule, state, evidence, scope=None):
    try:
        return permissions.verdict(rule, state, evidence=_trim(evidence), scope=scope)
    except RwError:
        shown = plain(rule) if isinstance(rule, dict) else {"rule": str(rule)}
        shown = {str(k): (v if isinstance(v, (str, bool, int)) else str(v)) for k, v in shown.items()}
        entry = {"hash": permission_hash(shown), "rule": shown, "verdict": state, "evidence": _trim(evidence)}
        if scope:
            entry["scope"] = list(scope)
        return entry


def probe_host(ctx, name, programs, root_programs):
    """Facts about one host: {name, uid, user, root, sudo, hostKey, paths, sudoable, error?}."""
    facts = {"name": name}
    try:
        res = ssh.run(ctx, "id", target=name, op="probe", what=f"id on {name}")
        ssh.require(res, f"id on {name}")
    except RwError as exc:
        facts["error"] = {"code": exc.code, "message": clip(exc.message, 400)}
        return facts
    uid, user = parse_id(res.stdout)
    config = res.config or {}
    facts.update(
        uid=uid,
        user=user,
        root=uid == 0,
        sudo=config.get("sudo") == "on",
        hostKey=res.host_key or {"verified": config.get("hostkeys") == "pinned", "fingerprints": []},
        paths={},
        sudoable={},
    )
    try:
        if programs:
            script = marker_script([(p, ssh.quote("command", "-v", p)) for p in programs])
            res = ssh.run(ctx, script, target=name, what=f"command -v on {name}")
            found = parse_markers(res.stdout)
            facts["paths"] = {p: (found.get(p) or [None])[0] for p in programs}
        wanted = [p for p in root_programs if facts["paths"].get(p)]
        if wanted and not facts["root"] and facts["sudo"]:
            script = marker_script([(p, ssh.quote("sudo", "-n", "-l", facts["paths"][p])) for p in wanted])
            res = ssh.run(ctx, script, target=name, what=f"sudo -n -l on {name}")
            allowed = parse_markers(res.stdout)
            facts["sudoable"] = {p: bool(allowed.get(p)) for p in wanted}
    except RwError as exc:
        facts["error"] = {"code": exc.code, "message": clip(exc.message, 400)}
    return facts


def host_verdict(facts, program, root):
    """(granted?, evidence) for one rule on one reachable host."""
    name = facts["name"]
    path = facts["paths"].get(program)
    if not path:
        return False, f"{name}: {program} is not installed or not on the account's PATH"
    if not root:
        return True, f"{name}: {path}"
    who = f"{facts.get('user') or 'uid ' + str(facts.get('uid'))}"
    if facts.get("root"):
        return True, f"{name}: {path}, logged in as root"
    if not facts.get("sudo"):
        return False, f"{name}: {path} needs root; {who} is not root and the connection does not use sudo"
    if facts["sudoable"].get(program):
        return True, f"{name}: {path} with sudo -n as {who}"
    return False, f"{name}: sudo -n -l refuses {path} for {who} (no NOPASSWD sudoers entry)"


def check(ctx, rules):
    """The rw.access.v1 report and the hosts' login facts."""
    if not isinstance(rules, list) or len(rules) > MAX_RULES:
        raise RwError("invalid_input", f"rules must be a list of at most {MAX_RULES} rules")
    rules = [plain(r) for r in rules]
    if any(not isinstance(r, dict) or not r for r in rules):
        raise RwError("invalid_input", "every rule must be a non-empty object")
    parsed = [parse_rule(r) for r in rules]
    programs, root_programs = [], []
    for item, _ in parsed:
        if item is None:
            continue
        program, root = item
        if program not in programs:
            programs.append(program)
        if root and program not in root_programs:
            root_programs.append(program)
    programs = programs[:MAX_PROGRAMS]

    names = ssh.hosts(ctx)
    facts = [probe_host(ctx, name, programs, root_programs) for name in names]
    reached = [f for f in facts if "error" not in f]
    failed = [f for f in facts if "error" in f]
    for f in failed:
        ctx.error(f["error"]["code"], f"{f['name']}: {f['error']['message']}", scope=f["name"])
    if not reached:
        codes = {f["error"]["code"] for f in failed}
        code = codes.pop() if len(codes) == 1 else "unreachable"
        raise RwError(code, f"no host of the connection answered: {failed[0]['name']}: {failed[0]['error']['message']}")

    out = []
    unreached = f"; not reached: {', '.join(f['name'] for f in failed)}" if failed else ""
    for rule, (item, why) in zip(rules, parsed):
        if item is None or item[0] not in programs:
            out.append(_entry(rule, "unverified", f"not evaluated: {why or 'too many programs in one check'}"))
            continue
        program, root = item
        results = [(f["name"],) + host_verdict(f, program, root) for f in reached]
        granted = [n for n, ok, _ in results if ok]
        evidence = "; ".join(e for _, _, e in results) + unreached
        if len(granted) == len(results) and not failed:
            out.append(_entry(rule, "granted", evidence))
        elif not granted:
            out.append(_entry(rule, "denied", evidence))
        else:
            out.append(_entry(rule, "partial", evidence, scope=granted))

    login = [
        {
            "name": f["name"],
            "reached": "error" not in f,
            **({"error": f["error"]} if "error" in f else {}),
            **(
                {
                    "uid": f["uid"],
                    "user": f["user"],
                    "root": f["root"],
                    "sudo": f["sudo"],
                    "hostKey": f["hostKey"],
                }
                if "error" not in f
                else {}
            ),
        }
        for f in facts
    ]
    return {"access": {"checkedAt": stamp(ctx.now()), "rules": out}, "hosts": login}
