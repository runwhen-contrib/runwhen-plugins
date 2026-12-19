"""check: what the connection may read, one verdict per declared rule.

Prometheus has no roles: an identity reads the whole /api/v1 or nothing. What narrows it is what
sits in front (prom-label-proxy, kube-rbac-proxy, an API gateway) and what the server serves (a
Thanos, Mimir or managed querier answers 404 for targets or status). So a rule is one family of
read paths, `{api: query}`, and the check proves each family the rules name with one cheap GET:

    status    status/buildinfo                            (status/*, and the server's version)
    query     query?query=count(up)                        (query, query_range, query_exemplars)
    series    labels over the last 5 minutes, limit=1      (series, labels, label/<name>/values)
    metadata  metadata?limit=1                             (metadata, targets/metadata)
    rules     rules?type=alert&exclude_alerts=true         (rules)
    alerts    alerts                                       (alerts)
    targets   targets?state=active&scrapePool=<none>       (targets)

A 2xx is granted. 401 or 403 is denied, and 404 or 405 is denied as "not served", once another probe
has proved the credential; when every probe is refused the check fails with permission_denied (a
bad credential and a missing right look the same). A probe that cannot reach the server leaves its
rule unverified and records the error. Any rule that is not one family is unverified.
"""

from runwhen_capability import permissions
from runwhen_capability.contracts import permission_hash

from . import client
from .errors import RwError
from .util import api_time, epoch, iso

MAX_RULES = 500
FAMILIES = ("status", "query", "series", "metadata", "rules", "alerts", "targets")
DEFAULT_PROBE = "query"
PROBE_POOL = "runwhen-check-none"


def probe_request(family, now):
    """(path, params) of the cheapest read that proves `family`."""
    if family == "status":
        return "status/buildinfo", []
    if family == "query":
        return "query", [("query", "count(up)"), ("time", api_time(now))]
    if family == "series":
        return "labels", [("start", api_time(now - 300)), ("end", api_time(now)), ("limit", "1")]
    if family == "metadata":
        return "metadata", [("limit", "1")]
    if family == "rules":
        return "rules", [("type", "alert"), ("exclude_alerts", "true")]
    if family == "alerts":
        return "alerts", []
    if family == "targets":
        return "targets", [("state", "active"), ("scrapePool", PROBE_POOL)]
    raise ValueError(family)


def _entry(rule, verdict, evidence):
    try:
        return permissions.verdict(rule, verdict, evidence=evidence)
    except RwError:
        plain = {str(k): str(v) for k, v in rule.items()}
        return {"hash": permission_hash(plain), "rule": plain, "verdict": verdict, "evidence": evidence}


def family_of(rule):
    api = rule.get("api")
    if set(rule) == {"api"} and isinstance(api, str) and api.strip() in FAMILIES:
        return api.strip()
    return None


def _probe(ctx, family, now):
    """(outcome, evidence, data or the failure): outcome is ok, refused, absent or failed. A missing
    credential or curl is raised: nothing else can be probed either."""
    path, params = probe_request(family, now)
    try:
        data, _ = client.get(ctx, path, params)
    except RwError as exc:
        status = (exc.details or {}).get("status")
        if status in (401, 403):
            return "refused", f"GET /api/v1/{path} was refused (HTTP {status})", None
        if status in (404, 405):
            return "absent", f"this server does not serve GET /api/v1/{path} (HTTP {status})", None
        if status is None and exc.code in ("permission_denied", "dependency"):
            raise
        return "failed", f"GET /api/v1/{path} failed ({exc.code}): {exc}", exc
    return "ok", f"GET /api/v1/{path} answered", data


def _server(data):
    if not isinstance(data, dict):
        return {"source": "none"}
    out = {"source": "buildinfo"}
    for key in ("version", "revision", "branch", "goVersion", "buildDate"):
        if isinstance(data.get(key), str):
            out[key] = data[key]
    return out


def check(ctx, rules):
    if not isinstance(rules, list) or len(rules) > MAX_RULES:
        raise RwError("invalid_input", f"rules must be a list of at most {MAX_RULES} rules")
    if any(not isinstance(r, dict) or not r for r in rules):
        raise RwError("invalid_input", "every rule must be a non-empty object")
    rules = [dict(r) for r in rules]
    now = epoch(ctx.now())

    wanted = {family_of(r) for r in rules} - {None}
    order = [f for f in FAMILIES if f in wanted] or [DEFAULT_PROBE]
    results = {f: _probe(ctx, f, now) for f in order}
    outcomes = {outcome for outcome, _, _ in results.values()}
    if "refused" in outcomes and not outcomes & {"ok", "absent"}:
        first = next(r[1] for r in results.values() if r[0] == "refused")
        raise RwError(
            "permission_denied",
            f"every probe that answered was refused, so the credential itself is not accepted: {first}",
        )
    if outcomes == {"failed"}:
        raise next(iter(results.values()))[2]
    if not rules and outcomes != {"ok"}:
        # No rule asks anything, and a passing check with no rules verifies the connection: the
        # default probe is the only proof, so a server that does not serve it fails the check.
        raise RwError("not_found", f"the connection is not proven: {results[DEFAULT_PROBE][1]}")
    for family, (outcome, _, exc) in results.items():
        if outcome == "failed":
            ctx.error(exc.code, f"probing {family}: {exc}", scope=family)

    out = []
    for rule in rules:
        family = family_of(rule)
        if family is None:
            out.append(_entry(rule, "unverified", "not evaluated: not a Prometheus API family "
                                                  f"({', '.join(FAMILIES)})"))
            continue
        outcome, evidence, _ = results[family]
        verdict = {"ok": "granted", "refused": "denied", "absent": "denied"}.get(outcome, "unverified")
        out.append(_entry(rule, verdict, evidence))

    server = _server(results["status"][2] if "status" in results else None)
    server["families"] = {f: results[f][0] for f in order}
    return {"access": {"checkedAt": iso(now), "rules": out}, "server": server}
