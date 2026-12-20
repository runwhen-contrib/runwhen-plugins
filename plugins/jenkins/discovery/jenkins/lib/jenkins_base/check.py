"""check: what the connection's Jenkins user may do, one verdict per declared rule.

A rule is one Jenkins permission as the security matrix and JCasC name it, `{permission: Job/Read}`,
optionally for one item, `{permission: Job/Read, item: Folder/My job}` (project-based matrix and
folder-scoped roles grant per item). Jenkins has no API that lists what an identity may do, so the
check probes with reads, as that user:

- GET /me/api/json (who the token belongs to). HTTP 401 means the token was refused: the check
  fails. HTTP 403 means the user exists but lacks Overall/Read.
- GET /api/json?tree=jobs[name]: 200 proves Overall/Read; 403 denies it, and with it everything
  else (nothing in Jenkins is readable without Overall/Read).
- Job/Read with no item: granted when the user sees at least one item; unverified when it sees
  none (Jenkins hides items a user may not read, so an empty controller and a missing Job/Read look
  the same).
- Job/Read on an item: GET /job/<item>/api/json. 200 granted; 404 or 403 denied (Jenkins answers
  404 for an item the user may not see).
- Any other permission (Job/Build, Job/Configure, Run/Replay, Overall/Administer, ...) is
  unverified: proving it would take a write, and the check never writes.
"""

from runwhen_capability import permissions
from runwhen_capability.contracts import permission_hash

from . import client
from .errors import RwError
from .names import check_full_name, item_path
from .util import stamp

MAX_RULES = 500
READ = ("Overall/Read", "Job/Read")


def _entry(rule, verdict, evidence):
    try:
        return permissions.verdict(rule, verdict, evidence=evidence)
    except RwError:
        plain = {str(k): str(v) for k, v in rule.items()}
        return {"hash": permission_hash(plain), "rule": plain, "verdict": verdict, "evidence": evidence}


def _parse(rule):
    """(permission, item or "") for a Jenkins rule, or None for anything else."""
    if not set(rule) <= {"permission", "item"} or not isinstance(rule.get("permission"), str):
        return None
    perm = rule["permission"].strip()
    if perm.count("/") != 1 or not all(p.isalpha() for p in perm.split("/")):
        return None
    item = rule.get("item", "")
    if not isinstance(item, str):
        return None
    try:
        item = check_full_name(item, "item") if item.strip() else ""
    except RwError:
        return None
    return perm, item


def _me(ctx):
    """(principal dict or None, version, evidence when refused)."""
    try:
        doc, answer = client.json_answer(ctx, "/me/api/json", {"tree": "id,fullName,absoluteUrl"})
    except RwError as exc:
        if (exc.details or {}).get("status") == 403:
            return None, "", f"GET /me/api/json was refused (HTTP 403): {exc}"
        raise
    principal = {"id": str(doc.get("id") or ""), "fullName": str(doc.get("fullName") or "")}
    if doc.get("absoluteUrl"):
        principal["url"] = str(doc["absoluteUrl"])
    return principal, answer.version, ""


def _root(ctx):
    """(top-level item names or None when refused, version, root URL, evidence when refused)."""
    try:
        doc, answer = client.json_answer(ctx, "/api/json", {"tree": "url,jobs[name]"})
    except RwError as exc:
        if (exc.details or {}).get("status") == 403:
            return None, "", "", f"GET /api/json was refused (HTTP 403): {exc}"
        raise
    names = [str(j["name"]) for j in doc.get("jobs") or [] if isinstance(j, dict) and j.get("name")]
    return names, answer.version, str(doc.get("url") or ""), ""


def _item(ctx, full_name, who):
    try:
        doc = client.get_json(ctx, item_path(full_name) + "/api/json", {"tree": "fullName"})
    except RwError as exc:
        status = (exc.details or {}).get("status")
        if status == 404:
            return "denied", (
                f"GET /job/.../api/json for {full_name} answered 404: the item does not exist or "
                f"{who} may not see it (Jenkins hides items a user cannot read)"
            )
        if status == 403:
            return "denied", f"{who} may discover {full_name} but not read it (HTTP 403): {exc}"
        raise
    return "granted", f"{who} read {doc.get('fullName') or full_name} (GET /job/.../api/json answered 200)"


def check(ctx, rules):
    if not isinstance(rules, list) or len(rules) > MAX_RULES:
        raise RwError("invalid_input", f"rules must be a list of at most {MAX_RULES} rules")
    if any(not isinstance(r, dict) or not r for r in rules):
        raise RwError("invalid_input", "every rule must be a non-empty object")
    rules = [dict(r) for r in rules]

    principal, version, me_refused = _me(ctx)
    if not rules and (principal is None or principal["id"] in ("", "anonymous")):
        # No rule asks anything, and a passing check with no rules verifies the connection. A 403
        # on /me is what an anonymous request without Overall/Read gets too, and /me answering as
        # anonymous means the credential never reached Jenkins (a proxy that drops Authorization):
        # neither proves the credential.
        why = me_refused or "GET /me/api/json answered as the anonymous user"
        raise RwError("permission_denied", f"the connection's user is not proven: {why}")
    who = principal["id"] if principal and principal["id"] else "the connection's user"
    if principal is None:
        names, root_version, root_url, root_refused = None, "", "", "GET /api/json was not tried"
    else:
        names, root_version, root_url, root_refused = _root(ctx)
    version = version or root_version
    overall = names is not None
    denied_all = f"{who} lacks Overall/Read, without which nothing in Jenkins is readable ({me_refused or root_refused})"

    item_verdicts = {}
    out = []
    for rule in rules:
        parsed = _parse(rule)
        if parsed is None:
            out.append(_entry(rule, "unverified", "not evaluated: not a Jenkins permission ({permission: Job/Read, item?})"))
            continue
        perm, item = parsed
        if not overall:
            out.append(_entry(rule, "denied", denied_all))
        elif perm == "Overall/Read":
            out.append(_entry(rule, "granted", f"GET /api/json answered 200 as {who} (Jenkins {version or 'unknown version'})"))
        elif perm == "Job/Read" and item:
            if item not in item_verdicts:
                item_verdicts[item] = _item(ctx, item, who)
            verdict, evidence = item_verdicts[item]
            out.append(_entry(rule, verdict, evidence))
        elif perm == "Job/Read":
            if names:
                shown = ", ".join(names[:5]) + (", ..." if len(names) > 5 else "")
                out.append(_entry(rule, "granted", f"{who} reads {len(names)} top-level item{'' if len(names) == 1 else 's'} ({shown})"))
            else:
                out.append(
                    _entry(
                        rule,
                        "unverified",
                        f"{who} sees no item: either the controller has none, or {who} lacks Job/Read "
                        "(Jenkins hides items a user may not read)",
                    )
                )
        else:
            out.append(
                _entry(
                    rule,
                    "unverified",
                    f"Jenkins has no API that reports a user's permissions, and proving {perm} would "
                    "take a write; the check only reads",
                )
            )

    controller = {"version": version, "rootUrl": root_url, "topLevelItems": len(names) if names is not None else None}
    return {
        "access": {"checkedAt": stamp(ctx.now()), "rules": out},
        "principal": principal or {"id": "", "fullName": ""},
        "controller": controller,
    }
