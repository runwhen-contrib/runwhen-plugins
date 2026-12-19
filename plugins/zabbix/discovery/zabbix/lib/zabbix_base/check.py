"""check: which API methods the connection's identity may call, one verdict per declared rule.

A rule is one API method, `{method: problem.get}`: Zabbix decides per method, from the user's
role (API access on or off, plus an allow or deny list of methods with wildcards such as
`*.get` or `host.*`) and the user type the method needs. Host group permissions only narrow
what a method returns, never whether it may be called, so they are reported as evidence, not as
verdicts.

1. apiinfo.version (no credential): the server answers, and which version it runs.
2. Lookup: user.checkAuthentication with the connection's own token or session id names the user,
   its type and role; role.get with selectRules reads the role's API rules. Each rule is then
   `granted` or `denied` exactly as Zabbix's CLocalApiClient::isAllowedMethod decides, and
   `unverified` for a method whose minimum user type this check does not know.
3. Fallback, when either lookup call is refused or missing: one small read per method this plugin
   knows how to probe. A result is `granted`, 'No permissions to call "x.y".' is `denied`, any other
   error is `unverified` with Zabbix's message; a rule for any other method is `unverified`.
   A credential Zabbix does not accept fails the check (permission_denied).
"""

from runwhen_capability import permissions
from runwhen_capability.contracts import permission_hash

from . import client
from .errors import RwError
from .util import stamp

MAX_RULES = 500
USER_TYPES = {1: "User", 2: "Admin", 3: "Super admin"}

# The cheapest call that proves each method, for the fallback, and the user type each needs
# (ACCESS_RULES min_user_type in Zabbix's API services: every read here is open to type User).
PROBES = {
    "host.get": {"output": ["hostid"], "limit": 1},
    "hostgroup.get": {"output": ["groupid"], "limit": 1},
    "item.get": {"output": ["itemid"], "limit": 1},
    "trigger.get": {"output": ["triggerid"], "limit": 1},
    "problem.get": {"output": ["eventid"], "limit": 1},
    "event.get": {"output": ["eventid"], "limit": 1},
    "history.get": {"output": ["itemid"], "itemids": ["0"], "limit": 1},
    "trend.get": {"output": ["itemid"], "itemids": ["0"], "limit": 1},
}
MIN_USER_TYPE = {method: 1 for method in PROBES}
MIN_USER_TYPE.update({"role.get": 1, "user.get": 1, "template.get": 1, "maintenance.get": 1,
                      "alert.get": 1, "service.get": 1, "sla.get": 1, "httptest.get": 1,
                      "graph.get": 1, "dashboard.get": 1, "map.get": 1, "valuemap.get": 1,
                      "hostinterface.get": 1, "templategroup.get": 1, "discoveryrule.get": 1})
NO_AUTH = ("apiinfo.version", "user.login", "user.checkauthentication")
# Probed when no rule names a probe-able method, so a check always proves the credential works.
DEFAULT_PROBE = "problem.get"


def _entry(rule, verdict, evidence):
    try:
        return permissions.verdict(rule, verdict, evidence=evidence)
    except RwError:
        plain = {str(k): str(v) for k, v in rule.items()}
        return {"hash": permission_hash(plain), "rule": plain, "verdict": verdict, "evidence": evidence}


def method_of(rule):
    method = rule.get("method")
    if set(rule) == {"method"} and isinstance(method, str) and "." in method.strip():
        return method.strip()
    return None


def role_allows(rules, method):
    """(allowed, why) for `method` under a role's rules, as CLocalApiClient::isAllowedMethod reads
    them: api.access 0 refuses everything; an empty method list allows everything; otherwise the
    method is listed when an entry equals it or is `*`, `*.*`, `*.<method>` or `<service>.*`, and
    api.mode 1 (allow list) allows only listed methods while 0 (deny list) refuses them."""
    rules = rules if isinstance(rules, dict) else {}
    if str(rules.get("api.access", "1")) == "0":
        return False, "API access is disabled"
    listed_methods = [str(m).strip().lower() for m in rules.get("api") or [] if str(m).strip()]
    if not listed_methods:
        return True, "API access is enabled and no method list restricts it"
    allow_list = str(rules.get("api.mode", "0")) == "1"
    service, _, name = method.lower().partition(".")
    masks = {method.lower(), "*", "*.*", f"*.{name}", f"{service}.*"}
    hit = next((m for m in listed_methods if m in masks), None)
    if allow_list:
        if hit:
            return True, f"the allow list has {hit}"
        return False, "the allow list does not include it"
    if hit:
        return False, f"the deny list has {hit}"
    return True, "the deny list does not include it"


def _lookup(ctx):
    """(user, role, note): the user and its role, or None for either with the reason."""
    try:
        user = client.check_authentication(ctx)
    except RwError as exc:
        if exc.code in ("unreachable", "timeout", "dependency"):
            raise
        return None, None, str(exc)
    try:
        roles = client.rows(
            ctx,
            "role.get",
            {"roleids": [str(user.get("roleid") or "0")], "output": ["roleid", "name", "type"], "selectRules": "extend"},
        )
    except RwError as exc:
        if exc.code in ("unreachable", "timeout", "dependency"):
            raise
        return user, None, str(exc)
    if not roles:
        return user, None, f"role.get returned no role {user.get('roleid')}"
    return user, roles[0], None


def _user_type(user, role):
    for value in ((user or {}).get("type"), (role or {}).get("type")):
        try:
            return int(str(value))
        except (TypeError, ValueError):
            continue
    return 0


def _lookup_verdicts(rules, user, role):
    who = f"user {user.get('username') or user.get('userid')}"
    role_name = role.get("name") or role.get("roleid") or "?"
    user_type = _user_type(user, role)
    type_name = USER_TYPES.get(user_type, f"type {user_type}")
    out = []
    for rule in rules:
        method = method_of(rule)
        if method is None:
            out.append(_entry(rule, "unverified", "not evaluated: not a Zabbix API method rule"))
            continue
        lowered = method.lower()
        if lowered in NO_AUTH:
            out.append(_entry(rule, "granted", f"{method} needs no credential"))
            continue
        allowed, why = role_allows(role.get("rules"), method)
        where = f"{who} has role {role_name} ({type_name}); {why}"
        if not allowed:
            out.append(_entry(rule, "denied", f"{where}: {method} is refused"))
        elif lowered in MIN_USER_TYPE and user_type < MIN_USER_TYPE[lowered]:
            needed = USER_TYPES.get(MIN_USER_TYPE[lowered], "?")
            out.append(_entry(rule, "denied", f"{where}, but {method} needs user type {needed}"))
        elif lowered in MIN_USER_TYPE or user_type >= 3:
            out.append(_entry(rule, "granted", f"{where}: {method} is allowed"))
        else:
            out.append(_entry(rule, "unverified", f"{where}, but the user type {method} needs is not known to this check"))
    return out


def _probe(ctx, method, strict=False):
    """(verdict, evidence) for one probe call. strict re-raises an error that is not a method
    refusal instead of reading it as unverified: for a check with no rules and no user, where the
    probe is the only proof of the token."""
    try:
        client.call(ctx, method, PROBES[method])
    except RwError as exc:
        if client.is_method_denied(exc):
            return "denied", f"{method} was refused: {exc}"
        if exc.code == "permission_denied":
            raise
        if exc.code in ("unreachable", "timeout", "dependency"):
            raise
        if strict:
            raise
        return "unverified", f"{method} answered with an error: {exc}"
    return "granted", f"{method} answered a limit-1 read"


def check(ctx, rules):
    if not isinstance(rules, list) or len(rules) > MAX_RULES:
        raise RwError("invalid_input", f"rules must be a list of at most {MAX_RULES} rules")
    if any(not isinstance(r, dict) or not r for r in rules):
        raise RwError("invalid_input", "every rule must be a non-empty object")
    rules = [dict(r) for r in rules]

    version = client.call(ctx, "apiinfo.version", [], auth=False)
    identity = {"apiVersion": str(version or "")}
    user, role, note = _lookup(ctx)
    if user is not None:
        identity.update(
            {
                "userid": str(user.get("userid") or ""),
                "username": str(user.get("username") or ""),
                "userType": USER_TYPES.get(_user_type(user, role), ""),
                "roleid": str(user.get("roleid") or ""),
            }
        )
    if user is not None and role is not None:
        role_rules = role.get("rules") if isinstance(role.get("rules"), dict) else {}
        identity.update(
            {
                "source": "lookup",
                "role": str(role.get("name") or ""),
                "apiAccess": str(role_rules.get("api.access", "1")) != "0",
                "apiMode": "allow" if str(role_rules.get("api.mode", "0")) == "1" else "deny",
                "apiMethods": [str(m) for m in role_rules.get("api") or []],
            }
        )
        out = _lookup_verdicts(rules, user, role)
    else:
        identity["source"] = "probe"
        if note:
            identity["lookupError"] = note
        wanted = []
        for rule in rules:
            method = (method_of(rule) or "").lower()
            if method in PROBES and method not in wanted:
                wanted.append(method)
        try:
            strict = not rules and user is None
            results = {m: _probe(ctx, m, strict) for m in wanted or [DEFAULT_PROBE]}
        except RwError as exc:
            if exc.code == "permission_denied" and not _version_supports_bearer(identity["apiVersion"]):
                raise RwError(
                    "permission_denied",
                    f"{exc} (Zabbix {identity['apiVersion']} does not read the Authorization: Bearer "
                    "header; this plugin needs Zabbix 6.4 or later)",
                    details=exc.details,
                ) from None
            raise
        out = []
        for rule in rules:
            method = method_of(rule)
            lowered = (method or "").lower()
            if method is None:
                out.append(_entry(rule, "unverified", "not evaluated: not a Zabbix API method rule"))
            elif lowered in NO_AUTH:
                out.append(_entry(rule, "granted", f"{method} needs no credential"))
            elif lowered in results:
                verdict, evidence = results[lowered]
                out.append(_entry(rule, verdict, evidence))
            else:
                out.append(
                    _entry(
                        rule,
                        "unverified",
                        f"the role could not be read ({note or 'no lookup'}) and {method} has no read probe",
                    )
                )
        identity["probed"] = sorted(m for m, (v, _) in results.items() if v == "granted")
    return {"access": {"checkedAt": stamp(ctx.now()), "rules": out}, "identity": identity}


def _version_supports_bearer(version):
    try:
        major, minor = (int(p) for p in str(version).split(".")[:2])
    except ValueError:
        return True
    return (major, minor) >= (6, 4)
