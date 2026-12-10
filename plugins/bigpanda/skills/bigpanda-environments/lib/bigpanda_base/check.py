"""check: what the connection's User API key may do, one verdict per declared rule, by probing.

A rule is `{resource: environments|incidents, access: view|full}`, optionally with `environment: <id>`
(default: the connection's environment). BigPanda has no endpoint that tells a key what its roles allow
(the API Keys and Roles APIs need admin permissions a service key should not hold), so:

- `environments/view` is probed with GET /environments: an answer is granted, 403 denied.
- `incidents/view` is probed with one search of the environment's incidents (the default page, alerts
  not expanded): an answer is granted, 403 denied, 404 denied (the environment does not exist for this
  key).
- `full` (Incident actions, Manage Environments Full Access) is unverified: only a write would prove it,
  and this check never writes.

A 401 means the key is wrong, expired or deactivated: the check fails with permission_denied. With no
probe-able rule the check still lists the environments once, so it always proves the key authenticates.
"""

from runwhen_capability import permissions
from runwhen_capability.contracts import permission_hash

from . import client
from .environments import read_all
from .errors import RwError
from .incidents import page_items
from .util import stamp

MAX_RULES = 500
RESOURCES = ("environments", "incidents")
ACCESS = ("view", "full")
FULL_NOT_PROVEN = (
    "BigPanda has no API that reports what a User API key may change, and this read-only check never "
    "writes, so {what} cannot be proven"
)


def _entry(rule, verdict, evidence):
    try:
        return permissions.verdict(rule, verdict, evidence=evidence)
    except RwError:
        plain = {str(k): str(v) for k, v in rule.items()}
        return {"hash": permission_hash(plain), "rule": plain, "verdict": verdict, "evidence": evidence}


def parse_rule(rule):
    """(resource, access, environment) of a BigPanda rule, or None for a rule in another shape."""
    if not set(rule) <= {"resource", "access", "environment"} or not {"resource", "access"} <= set(rule):
        return None
    resource, access = rule.get("resource"), rule.get("access")
    environment = rule.get("environment", "")
    if resource not in RESOURCES or access not in ACCESS or not isinstance(environment, str):
        return None
    return resource, access, environment.strip()


def _label(environment):
    return f"environment {environment}" if environment else "the connection's environment"


def _probe_environments(ctx):
    try:
        envs = read_all(ctx)
    except RwError as exc:
        if (exc.details or {}).get("status") == 403:
            return ("denied", f"GET /resources/v2.0/environments was refused (HTTP 403): {exc}"), None
        raise
    return ("granted", f"GET /resources/v2.0/environments answered with {len(envs)} environments"), envs


def _probe_incidents(ctx, environment):
    path = f"environments/{client.environment_segment(environment)}/incidents"
    shown = f"GET /resources/v2.0/environments/{environment or '<environmentId>'}/incidents"
    try:
        doc = client.get(ctx, path)
    except RwError as exc:
        status = (exc.details or {}).get("status")
        if status == 403:
            return "denied", f"{shown} was refused (HTTP 403): {exc}"
        if status == 404:
            return "denied", f"{shown} answered 404, so {_label(environment)} does not exist for this key: {exc}"
        raise
    items, total = page_items(doc)
    count = f"{total} incidents match" if isinstance(total, int) else f"{len(items)} incidents on the first page"
    return "granted", f"{shown} answered ({count})"


def check(ctx, rules):
    if not isinstance(rules, list) or len(rules) > MAX_RULES:
        raise RwError("invalid_input", f"rules must be a list of at most {MAX_RULES} rules")
    if any(not isinstance(r, dict) or not r for r in rules):
        raise RwError("invalid_input", "every rule must be a non-empty object")
    rules = [dict(r) for r in rules]
    parsed = [parse_rule(r) for r in rules]

    env_result, env_list, probed = None, None, []
    incident_results = {}
    wants_envs = any(p and p[0] == "environments" and p[1] == "view" for p in parsed)
    wanted_incidents = []
    for p in parsed:
        if p and p[0] == "incidents" and p[1] == "view" and p[2] not in wanted_incidents:
            wanted_incidents.append(p[2])
    if wants_envs or not wanted_incidents:
        env_result, env_list = _probe_environments(ctx)
        probed.append("environments")
    for environment in wanted_incidents:
        incident_results[environment] = _probe_incidents(ctx, environment)
        probed.append(f"incidents:{environment or '<connection>'}")

    out = []
    for rule, p in zip(rules, parsed):
        if p is None:
            out.append(_entry(rule, "unverified", "not evaluated: not a BigPanda permission ({resource, access[, environment]})"))
            continue
        resource, access, environment = p
        if access == "full":
            what = "Incident actions" if resource == "incidents" else "Manage Environments (Full Access)"
            out.append(_entry(rule, "unverified", FULL_NOT_PROVEN.format(what=what)))
        elif resource == "environments":
            verdict, evidence = env_result
            out.append(_entry(rule, verdict, evidence))
        else:
            verdict, evidence = incident_results[environment]
            out.append(_entry(rule, verdict, evidence))

    key = {
        "source": "probe",
        "authenticated": True,
        "environments": sorted(str(e.get("id")) for e in env_list) if env_list is not None else None,
        "probed": probed,
    }
    return {"access": {"checkedAt": stamp(ctx.now()), "rules": out}, "key": key}
