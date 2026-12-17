"""check: what the connection's Splunk identity may do, one verdict per declared rule.

A rule is one Splunk capability, `{capability: search}`: the terms Splunk's roles are written in (authorize.conf).
`GET /services/authentication/current-context` returns the identity's username, roles and effective capabilities
(any authenticated user may read its own context), so a rule is `granted` when the identity has the capability and
`denied` when it does not. Where that endpoint is missing (HTTP 404), the check proves the credential with
`GET /services/server/info` and reports every rule `unverified`. A 401 means the credential itself is wrong: the
check fails with permission_denied.
"""

from runwhen_capability import permissions
from runwhen_capability.contracts import permission_hash

from . import client
from .errors import RwError
from .util import stamp

MAX_RULES = 500


def _entry(rule, verdict, evidence):
    try:
        return permissions.verdict(rule, verdict, evidence=evidence)
    except RwError:
        plain = {str(k): str(v) for k, v in rule.items()}
        return {"hash": permission_hash(plain), "rule": plain, "verdict": verdict, "evidence": evidence}


def _capability_of(rule):
    value = rule.get("capability")
    if set(rule) == {"capability"} and isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _first_content(doc):
    found = client.entries(doc)
    return found[0][1] if found else {}


def _strings(value):
    if isinstance(value, list):
        return [str(v) for v in value if isinstance(v, (str, int))]
    if isinstance(value, str) and value:
        return [v.strip() for v in value.split(",") if v.strip()]
    return []


def server_info(ctx):
    content = _first_content(client.rest_get(ctx, "services/server/info"))
    return {
        "serverName": str(content.get("serverName") or ""),
        "version": str(content.get("version") or ""),
        "productType": str(content.get("product_type") or ""),
    }


def current_context(ctx):
    """The identity as Splunk reports it, or None where the endpoint is missing."""
    try:
        doc = client.rest_get(ctx, "services/authentication/current-context")
    except RwError as exc:
        if exc.code == "not_found":
            return None
        raise
    content = _first_content(doc)
    return {
        "username": str(content.get("username") or ""),
        "realname": str(content.get("realname") or ""),
        "roles": sorted(_strings(content.get("roles"))),
        "capabilities": sorted(set(_strings(content.get("capabilities")))),
        "defaultApp": str(content.get("defaultApp") or ""),
        "type": str(content.get("type") or ""),
    }


def check(ctx, rules):
    if not isinstance(rules, list) or len(rules) > MAX_RULES:
        raise RwError("invalid_input", f"rules must be a list of at most {MAX_RULES} rules")
    if any(not isinstance(r, dict) or not r for r in rules):
        raise RwError("invalid_input", "every rule must be a non-empty object")
    rules = [dict(r) for r in rules]

    me = current_context(ctx)
    server = server_info(ctx)
    out = []
    if me is not None:
        caps = set(me["capabilities"])
        who = f"user {me['username'] or '?'} (roles: {', '.join(me['roles']) or 'none'})"
        for rule in rules:
            capability = _capability_of(rule)
            if capability is None:
                out.append(_entry(rule, "unverified", "not evaluated: not a Splunk capability rule"))
            elif capability in caps:
                out.append(_entry(rule, "granted", f"{who} has the capability {capability}"))
            else:
                out.append(_entry(rule, "denied", f"{who} lacks the capability {capability}"))
        identity = {"source": "current-context", **me}
    else:
        for rule in rules:
            out.append(
                _entry(
                    rule,
                    "unverified",
                    "GET /services/authentication/current-context answered 404, so the identity's capabilities are "
                    "unknown; GET /services/server/info answered, so the credential works",
                )
            )
        identity = {"source": "server-info", "username": "", "roles": [], "capabilities": []}
    return {"access": {"checkedAt": stamp(ctx.now()), "rules": out}, "identity": identity, "server": server}
