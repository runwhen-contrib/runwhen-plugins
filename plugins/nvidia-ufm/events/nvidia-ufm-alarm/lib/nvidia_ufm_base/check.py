"""check: what the connection's UFM identity may do, one verdict per declared rule.

A rule is one REST route and method in UFM's own access-control terms (the `allowed_urls` of
GET /ufmRest/app/roles_access_control/roles): `{route: /resources/ports, method: GET}`. The route is
written without the API prefix (/ufmRest, /ufmRestV2, /ufmRestV3: the same routes under three ways
in) and with `<...>` for a path parameter (`/resources/ports/<port_name>`).

UFM can't tell a non-admin identity its own role: the user and role reads (app/users,
app/roles_access_control) are System_Admin only. So the check proves the credential with
GET app/ufm_version (any authenticated user may read it; HTTP 401 fails the check) and then
probes each GET route a rule names with one cheap read: a filter that matches nothing, or a name
that does not exist for a route with a parameter. UFM authorizes a route before it looks anything
up, so an answer (200, or the 404 of a name that does not exist) is `granted` and HTTP 403 is
`denied`. A write (any other method) is never sent: `unverified`. A GET route the check has no
cheap probe for is `unverified` too, rather than read in full.
"""

import re

from runwhen_capability import permissions
from runwhen_capability.contracts import permission_hash

from . import client
from .errors import RwError
from .util import stamp

MAX_RULES = 500
PROBE_GUID = "0000000000000000"          # UFM never assigns an all-zero GUID
PROBE_PORT = f"{PROBE_GUID}_0"
PREFIX = re.compile(r"^/?ufmRest(V2|V3)?(?=/|$)")
PARAM = re.compile(r"<[^<>/]*>")
METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
VERSION_ROUTE = "/app/ufm_version"

# normalized route -> (path, params, statuses that prove the route answered)
PROBES = {
    VERSION_ROUTE: ("app/ufm_version", {}, (200,)),
    "/resources/systems": ("resources/systems", {"type": "switch", "brief": "true"}, (200,)),
    "/resources/systems/<>": (f"resources/systems/{PROBE_GUID}", {}, (200, 404)),
    "/resources/ports": ("resources/ports", {"system": PROBE_GUID}, (200, 404)),
    "/resources/ports/<>": (f"resources/ports/{PROBE_PORT}", {}, (200, 404)),
    "/resources/links": ("resources/links", {"system": PROBE_GUID}, (200, 404)),
    "/app/events": ("app/events", {"object_name": PROBE_GUID}, (200,)),
    "/app/alarms": ("app/alarms", {"device_id": PROBE_GUID}, (200, 404)),
    "/app/alarms/<>": ("app/alarms/0", {}, (200, 404)),
    "/app/unhealthy_ports": ("app/unhealthy_ports", {}, (200,)),
    "/telemetry": (
        "telemetry",
        {
            "type": "history",
            "membersType": "Ports",
            "attributes": client.list_param(["SymbolErrorCounter"]),
            "members": client.list_param([PROBE_PORT]),
            "start_time": "-1min",
        },
        (200, 400, 404),
    ),
}


def _entry(rule, verdict, evidence):
    try:
        return permissions.verdict(rule, verdict, evidence=evidence)
    except RwError:
        plain = {str(k): str(v) for k, v in rule.items()}
        return {"hash": permission_hash(plain), "rule": plain, "verdict": verdict, "evidence": evidence}


def normalize_route(route):
    """`/resources/ports/<port_name>` -> `/resources/ports/<>`; the API prefix and a trailing slash
    are dropped. None when it is not a route."""
    if not isinstance(route, str) or not route.strip():
        return None
    text = PREFIX.sub("", route.strip()).rstrip("/")
    if "?" in text or " " in text:
        return None
    text = "/" + text.lstrip("/")
    return PARAM.sub("<>", text)


def parse_rule(rule):
    """(normalized route, METHOD) or (None, None) for a rule that is not {route, method}."""
    if not isinstance(rule, dict) or set(rule) != {"route", "method"}:
        return None, None
    route = normalize_route(rule.get("route"))
    method = str(rule.get("method") or "").strip().upper()
    if route is None or method not in METHODS:
        return None, None
    return route, method


def shown(path, params):
    """The probe as a person reads it: `GET resources/ports?system=0000000000000000`."""
    query = "&".join(f"{k}={v}" for k, v in (params or {}).items())
    return f"GET {path}" + (f"?{query}" if query else "")


def _probe(ctx, route):
    """(verdict, evidence) for one GET route. Raises for a refused credential or no answer."""
    path, params, ok = PROBES[route]
    doc, status, raw = client.call(ctx, path, params)
    probe = shown(path, params)
    if status == 401:
        raise RwError(
            "permission_denied",
            f"UFM refused the credential (HTTP 401) on {probe}: {client.message(doc, raw, status)}",
            details={"status": 401},
        )
    if status in ok and 200 <= status <= 299:
        return "granted", f"{probe} answered HTTP {status}: the identity may read this route"
    if status in ok:
        return "granted", f"{probe} answered HTTP {status} for a probe that matches nothing: the route is open to the identity"
    if status == 403:
        return "denied", f"{probe} was refused (HTTP 403): {client.message(doc, raw, status)}"
    if 500 <= status <= 599:
        ctx.error("unreachable", f"{probe} answered HTTP {status}", scope=route)
    return "unverified", f"{probe} answered HTTP {status}, which neither grants nor refuses the route"


def _server(doc):
    doc = doc if isinstance(doc, dict) else {}
    versions = {str(k): str(v) for k, v in doc.items() if isinstance(v, (str, int, float)) and not isinstance(v, bool)}
    return {"ufmReleaseVersion": versions.get("ufm_release_version"), "versions": versions}


def check(ctx, rules):
    if not isinstance(rules, list) or len(rules) > MAX_RULES:
        raise RwError("invalid_input", f"rules must be a list of at most {MAX_RULES} rules")
    if any(not isinstance(r, dict) or not r for r in rules):
        raise RwError("invalid_input", "every rule must be a non-empty object")
    rules = [dict(r) for r in rules]

    # Prove the credential first: every identity that can sign in may read the version.
    doc, status, raw = client.call(ctx, *PROBES[VERSION_ROUTE][:2])
    if status == 401:
        raise RwError(
            "permission_denied",
            f"UFM refused the credential (HTTP 401): {client.message(doc, raw, status)}",
            details={"status": 401},
        )
    results = {}
    if 200 <= status <= 299:
        results[VERSION_ROUTE] = ("granted", "GET app/ufm_version answered HTTP 200: the credential signs in and may read the version")
        server = _server(doc)
    elif status == 403:
        results[VERSION_ROUTE] = ("denied", f"GET app/ufm_version was refused (HTTP 403): {client.message(doc, raw, status)}")
        server = _server(None)
    else:
        raise RwError(client.code_for(status), client.message(doc, raw, status), details={"status": status})

    for rule in rules:
        route, method = parse_rule(rule)
        if route and method == "GET" and route in PROBES and route not in results:
            results[route] = _probe(ctx, route)

    out = []
    for rule in rules:
        route, method = parse_rule(rule)
        if route is None:
            out.append(_entry(rule, "unverified", "not evaluated: not a UFM REST rule {route, method}"))
        elif method != "GET":
            out.append(_entry(rule, "unverified", f"not probed: the check never sends {method}; the identity's UFM role decides it (Monitoring_Only may not write)"))
        elif route in results:
            verdict, evidence = results[route]
            out.append(_entry(rule, verdict, evidence))
        else:
            out.append(_entry(rule, "unverified", f"not probed: the check has no cheap read for {route}"))
    return {"access": {"checkedAt": stamp(ctx.now()), "rules": out}, "server": server}
