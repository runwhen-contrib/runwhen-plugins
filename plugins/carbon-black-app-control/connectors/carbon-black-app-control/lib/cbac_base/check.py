"""check: what the connection's API token may do, one verdict per declared rule.

A rule is one App Control console permission, as the REST API reference names it under
"Required permissions": `{permission: View computers}`. An API token acts as its console user
and has exactly that user's permissions.

1. Lookup. `GET whoAmI` returns the API's current user (id, name, userGroupIds), which proves
   the token. `GET grantedUserPolicyPermission?q=userId:<id>` returns the user's permissions as
   hexadecimal flags (PERMISSION_COMPUTERS_VIEW = 0x1, ...), one row per policy (policyId 0: all
   policies). A rule is `granted` when a policyId 0 row has its flag, `partial` (scope: the
   policies) when only some policies' rows do, `denied` when none does.
2. Probe, when the lookup is missing or refused (404, 401, 403: an older server, or a user
   without "View login accounts and user roles"): one `limit=1` read of the object each
   known permission guards. 200 is `granted`. 401 or 403 is `denied`, but only once some
   call proved the token: App Control answers 401 both to a bad token and to a user without
   the permission, so when every read is refused the check fails with permission_denied. 404 is
   `unverified` (this server has no such object). Any other rule is `unverified`.
"""

from runwhen_capability import permissions
from runwhen_capability.contracts import permission_hash

from . import client
from .errors import RwError
from .util import stamp

MAX_RULES = 500

# Console permission -> (userGroup flag, the object whose limit=1 read proves it). The flags are
# the userGroup `permissions` constants of the REST API v1 reference; the names are the
# "Required permissions" its object sections use (policy's is the console's "View policies").
PERMISSIONS = {
    "view computers": ("PERMISSION_COMPUTERS_VIEW", 0x1, "computer"),
    "view files and applications": ("PERMISSION_FILES_VIEW", 0x10, "fileCatalog"),
    "view policies": ("PERMISSION_POLICIES_VIEW", 0x80, "policy"),
    "view software rules pages": ("PERMISSION_RULES_VIEW", 0x400, "fileRule"),
    "view events": ("PERMISSION_REPORTS_VIEW_EVENTS", 0x20000, "event"),
    "view drift reports and snapshots": ("PERMISSION_REPORTS_VIEW_DRIFT", 0x80000, "driftReport"),
    "view system configuration": ("PERMISSION_ADMINISTRATION_VIEW_CONFIG", 0x8000000, None),
    "view login accounts and user roles": ("PERMISSION_ADMINISTRATION_VIEW_USERS", 0x10000000, "userGroup"),
    "view devices": ("PERMISSION_DEVICES_VIEW", 0x200000000, "device"),
    "view approval requests": ("PERMISSION_VIEW_APPROVAL_REQUESTS", 0x1000000000, "approvalRequest"),
}
# Probed when no rule names a probe-able permission, so a check always proves the token.
DEFAULT_PROBE = "view computers"
USER_FIELDS = ("id", "name", "userGroupIds", "enabled", "readOnly", "external")


def _entry(rule, verdict, evidence, scope=None):
    try:
        if scope:
            return permissions.verdict(rule, verdict, evidence=evidence, scope=scope)
        return permissions.verdict(rule, verdict, evidence=evidence)
    except (RwError, TypeError):
        plain = {str(k): str(v) for k, v in rule.items()}
        out = {"hash": permission_hash(plain), "rule": plain, "verdict": verdict, "evidence": evidence}
        if scope:
            out["scope"] = list(scope)
        return out


def _permission_of(rule):
    name = rule.get("permission")
    if set(rule) == {"permission"} and isinstance(name, str) and name.strip():
        return " ".join(name.split()).lower()
    return None


def parse_flags(value):
    """A permissions value (hex string, with or without 0x, or an integer) as an int; None if not one."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    text = str(value or "").strip().lower()
    if text.startswith("0x"):
        text = text[2:]
    try:
        return int(text, 16) if text else None
    except ValueError:
        return None


def _whoami(ctx):
    """(user dict or None, the status the lookup got). 404/401/403 mean "no lookup here"."""
    try:
        doc = client.get(ctx, "whoAmI")
    except RwError as exc:
        status = client.status_of(exc)
        if status in (401, 403, 404):
            return None, status
        raise
    if isinstance(doc, list):
        doc = next((d for d in doc if isinstance(d, dict)), None)
    if not isinstance(doc, dict) or doc.get("id") is None:
        return None, 200
    user = {k: doc[k] for k in USER_FIELDS if k in doc}
    if isinstance(user.get("userGroupIds"), str):
        user["userGroupIds"] = [g.strip() for g in user["userGroupIds"].split(",") if g.strip()]
    return user, 200


def _grants(ctx, user_id):
    """{policyId: flags} from grantedUserPolicyPermission, or None when it is missing or refused."""
    try:
        rows = client.get(ctx, "grantedUserPolicyPermission", [("q", f"userId:{user_id}"), ("limit", "0")])
    except RwError as exc:
        if client.status_of(exc) in (401, 403, 404):
            return None
        raise
    if not isinstance(rows, list):
        return None
    out = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        flags = parse_flags(row.get("permissions"))
        if flags is None:
            continue
        policy = row.get("policyId") or 0
        out[policy] = out.get(policy, 0) | flags
    return out


def lookup_verdicts(rules, grants, who):
    out = []
    global_flags = grants.get(0, 0)
    for rule in rules:
        name = _permission_of(rule)
        known = PERMISSIONS.get(name) if name else None
        if not known:
            out.append(_entry(rule, "unverified", "not evaluated: not an App Control console permission this check knows"))
            continue
        constant, flag, _ = known
        if global_flags & flag:
            out.append(_entry(rule, "granted", f"{who} has {constant} on all policies (grantedUserPolicyPermission)"))
            continue
        some = sorted(str(p) for p, flags in grants.items() if p and flags & flag)
        if some:
            out.append(
                _entry(
                    rule,
                    "partial",
                    f"{who} has {constant} only on policies {', '.join(some)} (grantedUserPolicyPermission)",
                    scope=[f"policy:{p}" for p in some],
                )
            )
        else:
            out.append(_entry(rule, "denied", f"{who} lacks {constant} (grantedUserPolicyPermission)"))
    return out


def _probe(ctx, obj):
    """(state, evidence, status) of one limit=1 read: state is ok, refused or missing."""
    try:
        client.get(ctx, obj, [("limit", "1")])
    except RwError as exc:
        status = client.status_of(exc)
        if status in (401, 403):
            return "refused", f"GET {obj}?limit=1 was refused (HTTP {status})", status
        if status == 404:
            return "missing", f"GET {obj}?limit=1 answered HTTP 404: this server has no {obj} object", status
        raise
    return "ok", f"GET {obj}?limit=1 answered", 200


def probe_verdicts(ctx, rules, proven):
    wanted = []
    for rule in rules:
        name = _permission_of(rule)
        if name in PERMISSIONS and PERMISSIONS[name][2] and name not in wanted:
            wanted.append(name)
    results = {name: _probe(ctx, PERMISSIONS[name][2]) for name in wanted or [DEFAULT_PROBE]}
    proven = proven or any(state == "ok" for state, _, _ in results.values())
    if not proven and results and all(state == "refused" for state, _, _ in results.values()):
        raise RwError(
            "permission_denied",
            "App Control refused every read (HTTP 401): the API token is invalid, or its console user "
            "has none of the permissions checked",
            details={"status": 401},
        )
    if not proven and not rules:
        # No rule asks anything, and a passing check with no rules verifies the connection: when
        # neither whoAmI nor the default read answered, nothing proved the token.
        raise RwError(
            "not_found",
            f"the token is not proven: whoAmI gave no user and {results[DEFAULT_PROBE][1]}",
            details={"status": 404},
        )
    out = []
    for rule in rules:
        name = _permission_of(rule)
        if name is None:
            out.append(_entry(rule, "unverified", "not evaluated: not an App Control console permission"))
        elif name in results:
            state, evidence, _ = results[name]
            verdict = {"ok": "granted", "refused": "denied", "missing": "unverified"}[state]
            out.append(_entry(rule, verdict, evidence))
        else:
            out.append(
                _entry(
                    rule,
                    "unverified",
                    "no permission lookup on this server (whoAmI or grantedUserPolicyPermission missing "
                    "or refused) and this permission has no read probe",
                )
            )
    granted = sorted(PERMISSIONS[n][0] for n, (s, _, _) in results.items() if s == "ok")
    return out, granted


def check(ctx, rules):
    if not isinstance(rules, list) or len(rules) > MAX_RULES:
        raise RwError("invalid_input", f"rules must be a list of at most {MAX_RULES} rules")
    if any(not isinstance(r, dict) or not r for r in rules):
        raise RwError("invalid_input", "every rule must be a non-empty object")
    rules = [dict(r) for r in rules]

    user, _ = _whoami(ctx)
    grants = _grants(ctx, user["id"]) if user else None
    identity = {"source": "probe"}
    if user:
        identity.update({"userId": user["id"], "userName": str(user.get("name") or "")})
        if isinstance(user.get("userGroupIds"), list):
            identity["userGroupIds"] = [str(g) for g in user["userGroupIds"]]
        if isinstance(user.get("enabled"), bool):
            identity["enabled"] = user["enabled"]
    if grants is not None:
        who = f"user {identity.get('userName') or identity['userId']}"
        out = lookup_verdicts(rules, grants, who)
        identity["source"] = "lookup"
        identity["permissions"] = sorted(
            constant for constant, flag, _ in PERMISSIONS.values() if grants.get(0, 0) & flag
        )
    else:
        out, granted = probe_verdicts(ctx, rules, proven=user is not None)
        identity["permissions"] = granted
    return {"access": {"checkedAt": stamp(ctx.now()), "rules": out}, "identity": identity}
