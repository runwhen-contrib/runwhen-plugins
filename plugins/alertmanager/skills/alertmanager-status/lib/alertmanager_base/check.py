"""check: what the connection may read, one verdict per declared rule.

Alertmanager has no roles: an identity that passes its web config (or the proxy in front) reads and
writes everything. A proxy can narrow it per path, so a rule is one family of read paths,
`{api: alerts}`, and the check proves each family the rules name with one cheap GET:

    status     status                                        (status: cluster, version, config)
    receivers  receivers                                     (receivers)
    alerts     alerts?filter=alertname="<none>"               (alerts, alerts/groups)
    silences   silences?filter=alertname="<none>"             (silences, silence/<id>)

A 2xx is granted. 401 or 403 is denied, and 404 or 405 is denied as "not served", once another probe
has proved the credential; when every probe that answered was refused the check fails with
permission_denied (a bad credential and a missing right look the same). A probe that cannot reach
the server leaves its rule unverified and records the error. Any rule that is not one family is
unverified.
"""

from runwhen_capability import permissions
from runwhen_capability.contracts import permission_hash

from . import client
from .errors import RwError
from .util import epoch, iso

MAX_RULES = 500
FAMILIES = ("status", "receivers", "alerts", "silences")
DEFAULT_PROBE = "status"
NOTHING = 'alertname="runwhen-check-none"'


def probe_request(family):
    """(path, params) of the cheapest read that proves `family`."""
    if family == "status":
        return "status", []
    if family == "receivers":
        return "receivers", []
    if family == "alerts":
        return "alerts", [("filter", NOTHING)]
    if family == "silences":
        return "silences", [("filter", NOTHING)]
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


def _probe(ctx, family):
    """(outcome, evidence, data or the failure): outcome is ok, refused, absent or failed. A missing
    credential or curl is raised: nothing else can be probed either."""
    path, params = probe_request(family)
    try:
        data = client.get(ctx, path, params)
    except RwError as exc:
        status = (exc.details or {}).get("status")
        if status in (401, 403):
            return "refused", f"GET /api/v2/{path} was refused (HTTP {status})", None
        if status in (404, 405):
            return "absent", f"this server does not serve GET /api/v2/{path} (HTTP {status})", None
        if status is None and exc.code in ("permission_denied", "dependency"):
            raise
        return "failed", f"GET /api/v2/{path} failed ({exc.code}): {exc}", exc
    return "ok", f"GET /api/v2/{path} answered", data


def _server(data):
    if not isinstance(data, dict):
        return {"source": "none"}
    version = data.get("versionInfo") if isinstance(data.get("versionInfo"), dict) else {}
    cluster = data.get("cluster") if isinstance(data.get("cluster"), dict) else {}
    out = {"source": "status"}
    for key in ("version", "revision", "branch", "goVersion"):
        if isinstance(version.get(key), str):
            out[key] = version[key]
    if isinstance(cluster.get("status"), str):
        out["clusterStatus"] = cluster["status"]
    if isinstance(cluster.get("peers"), list):
        out["clusterPeers"] = len(cluster["peers"])
    if isinstance(data.get("uptime"), str):
        out["uptime"] = data["uptime"]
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
    results = {f: _probe(ctx, f) for f in order}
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
        # No rule asks anything, and a passing check with no rules verifies the connection. A proxy
        # may serve alerts but not status, so read alerts (matching nothing) before giving up; when
        # neither is served nothing proved the credential.
        fallback = _probe(ctx, "alerts")
        if fallback[0] == "refused":
            raise RwError("permission_denied", f"the credential is not accepted: {fallback[1]}")
        if fallback[0] == "failed":
            raise fallback[2]
        if fallback[0] != "ok":
            raise RwError(
                "not_found",
                f"the connection is not proven: {results[DEFAULT_PROBE][1]}; {fallback[1]}",
            )
    for family, (outcome, _, exc) in results.items():
        if outcome == "failed":
            ctx.error(exc.code, f"probing {family}: {exc}", scope=family)

    out = []
    for rule in rules:
        family = family_of(rule)
        if family is None:
            out.append(_entry(rule, "unverified", "not evaluated: not an Alertmanager API family "
                                                  f"({', '.join(FAMILIES)})"))
            continue
        outcome, evidence, _ = results[family]
        verdict = {"ok": "granted", "refused": "denied", "absent": "denied"}.get(outcome, "unverified")
        out.append(_entry(rule, verdict, evidence))

    server = _server(results["status"][2] if "status" in results else None)
    server["families"] = {f: results[f][0] for f in order}
    return {"access": {"checkedAt": iso(now), "rules": out}, "server": server}
