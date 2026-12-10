"""check: what the connection's access token may do, one verdict per declared rule.

A rule is one token scope, `{scope: problems.read}`. The token's scopes come from
`POST /api/v2/apiTokens/lookup` (any token may look itself up), so a rule is `granted` when the
token has the scope and `denied` when it does not. Where the lookup endpoint is missing (HTTP 404:
an older Managed cluster) each read scope this plugin knows how to probe is tested with one
`pageSize=1` read instead: 200 granted, 403 denied. Any other scope is then `unverified`.
"""

from runwhen_capability import permissions
from runwhen_capability.contracts import permission_hash

from . import client
from .errors import RwError
from .util import stamp

MAX_RULES = 500

# The cheapest read that proves each scope, for the fallback.
PROBES = {
    "problems.read": ("problems", {"pageSize": 1}),
    "entities.read": ("entities", {"entitySelector": 'type("HOST")', "pageSize": 1}),
    "events.read": ("events", {"pageSize": 1}),
    "metrics.read": ("metrics", {"pageSize": 1}),
}
# Probed when no rule names a probe-able scope, so a check always proves the token authenticates.
DEFAULT_PROBE = "metrics.read"


def _entry(rule, verdict, evidence):
    try:
        return permissions.verdict(rule, verdict, evidence=evidence)
    except RwError:
        plain = {str(k): str(v) for k, v in rule.items()}
        return {"hash": permission_hash(plain), "rule": plain, "verdict": verdict, "evidence": evidence}


def _scope_of(rule):
    scope = rule.get("scope")
    if set(rule) == {"scope"} and isinstance(scope, str) and scope.strip():
        return scope.strip()
    return None


def _lookup(ctx):
    """The token's metadata, or None when this environment has no lookup endpoint."""
    try:
        return client.lookup_token(ctx)
    except RwError as exc:
        if exc.code == "not_found":
            return None
        raise


def _probe(ctx, scope):
    path, params = PROBES[scope]
    try:
        client.get(ctx, path, params)
    except RwError as exc:
        if (exc.details or {}).get("status") == 403:
            return "denied", f"GET /api/v2/{path} was refused (HTTP 403): {exc}"
        raise
    return "granted", f"GET /api/v2/{path} with pageSize=1 answered"


def check(ctx, rules):
    if not isinstance(rules, list) or len(rules) > MAX_RULES:
        raise RwError("invalid_input", f"rules must be a list of at most {MAX_RULES} rules")
    if any(not isinstance(r, dict) or not r for r in rules):
        raise RwError("invalid_input", "every rule must be a non-empty object")
    rules = [dict(r) for r in rules]

    meta = _lookup(ctx)
    out = []
    if meta is not None:
        scopes = [s for s in meta.get("scopes") or [] if isinstance(s, str)]
        who = f"token {meta.get('id') or '?'} ({meta.get('name') or 'unnamed'})"
        enabled = meta.get("enabled") is not False
        for rule in rules:
            scope = _scope_of(rule)
            if scope is None:
                out.append(_entry(rule, "unverified", "not evaluated: not a Dynatrace token scope"))
            elif not enabled:
                out.append(_entry(rule, "denied", f"{who} is disabled"))
            elif scope in scopes:
                out.append(_entry(rule, "granted", f"{who} has the scope {scope}"))
            else:
                out.append(_entry(rule, "denied", f"{who} lacks the scope {scope}"))
        token = {
            "source": "lookup",
            "id": meta.get("id") or "",
            "name": meta.get("name") or "",
            "owner": meta.get("owner") or "",
            "enabled": enabled,
            "scopes": sorted(scopes),
            "expirationDate": meta.get("expirationDate"),
        }
    else:
        wanted = []
        for rule in rules:
            scope = _scope_of(rule)
            if scope in PROBES and scope not in wanted:
                wanted.append(scope)
        results = {scope: _probe(ctx, scope) for scope in wanted or [DEFAULT_PROBE]}
        for rule in rules:
            scope = _scope_of(rule)
            if scope is None:
                out.append(_entry(rule, "unverified", "not evaluated: not a Dynatrace token scope"))
            elif scope in results:
                verdict, evidence = results[scope]
                out.append(_entry(rule, verdict, evidence))
            else:
                out.append(
                    _entry(
                        rule,
                        "unverified",
                        "this environment has no token lookup (POST /api/v2/apiTokens/lookup "
                        f"answered 404) and {scope} has no read probe",
                    )
                )
        token = {
            "source": "probe",
            "scopes": sorted(s for s, (v, _) in results.items() if v == "granted"),
        }
    return {"access": {"checkedAt": stamp(ctx.now()), "rules": out}, "token": token}
