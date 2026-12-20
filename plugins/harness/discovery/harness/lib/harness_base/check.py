"""check: what the connection's API key may do in its organization, one verdict per declared rule.

A rule is one Harness RBAC permission, `{permission: core_pipeline_view}`, with an optional
`resourceType` (PIPELINE) when the permission's name does not say it. Harness answers "may this
principal do X" for the caller's own principal with POST /authz/api/acl (Access Control List), so
the check asks it once for every rule in every project of the organization (or the projects the
`projects` setting names): permitted everywhere is `granted`, in some projects `partial` (scope: the
projects), nowhere `denied`. Project and organization permissions are asked at the organization.

Where the ACL endpoint is missing (HTTP 404) the check falls back to one cheap read per rule it can
probe: core_pipeline_view with a one-row pipeline list per project, core_project_view with the
project listing. 200 is granted, 403 denied; any other rule is `unverified`. A 401 anywhere fails the
check (the key is not valid).
"""

import re

from runwhen_capability import permissions
from runwhen_capability.contracts import permission_hash

from . import client
from .errors import RwError
from .projects import resolve
from .util import stamp

MAX_RULES = 500
MAX_PROJECTS = 200
ACL_BATCH = 1000
PERMISSION = re.compile(r"^[a-z][a-z0-9]*(_[a-z0-9]+)+$")
RESOURCE_TYPE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
# core_<resource>_<action>: the resource part -> Harness resourceType.
RESOURCE_TYPES = {
    "pipeline": "PIPELINE",
    "project": "PROJECT",
    "organization": "ORGANIZATION",
    "account": "ACCOUNT",
    "serviceaccount": "SERVICEACCOUNT",
    "service": "SERVICE",
    "environment": "ENVIRONMENT",
    "environmentgroup": "ENVIRONMENT_GROUP",
    "connector": "CONNECTOR",
    "secret": "SECRET",
    "template": "TEMPLATE",
    "user": "USER",
    "usergroup": "USERGROUP",
    "role": "ROLE",
    "resourcegroup": "RESOURCEGROUP",
    "delegate": "DELEGATE",
    "variable": "VARIABLE",
    "file": "FILE",
}
# Types whose permission is asked at the organization (or account), not inside a project.
ORG_LEVEL = {"PROJECT", "ORGANIZATION", "ACCOUNT"}
PROBES = ("core_pipeline_view", "core_project_view")


def _entry(rule, verdict, evidence, scope=None):
    try:
        if scope is not None:
            return permissions.verdict(rule, verdict, evidence=evidence, scope=scope)
        return permissions.verdict(rule, verdict, evidence=evidence)
    except RwError:
        plain = {str(k): str(v) for k, v in rule.items()}
        out = {"hash": permission_hash(plain), "rule": plain, "verdict": verdict, "evidence": evidence}
        if scope is not None:
            out["scope"] = list(scope)
        return out


def parse(rule):
    """(permission, resourceType) of a Harness rule, or None for a rule in another shape."""
    if not set(rule) <= {"permission", "resourceType"} or "permission" not in rule:
        return None
    permission = rule.get("permission")
    if not isinstance(permission, str) or not PERMISSION.match(permission):
        return None
    rtype = rule.get("resourceType")
    if rtype is None:
        middle = permission.split("_")[1:-1]
        rtype = RESOURCE_TYPES.get("".join(middle)) if middle else None
    if rtype is not None and (not isinstance(rtype, str) or not RESOURCE_TYPE.match(rtype)):
        return None
    return permission, rtype


def _items(permission, rtype, projects):
    """(target, ACL permission item) pairs for one rule. target is a project id, or "" for the org."""
    if rtype == "ACCOUNT":
        return [("", {"resourceScope": {"accountIdentifier": client.ACCOUNT}, "resourceType": "ACCOUNT",
                      "resourceIdentifier": client.ACCOUNT, "permission": permission})]
    if rtype == "ORGANIZATION":
        return [("", {"resourceScope": {"accountIdentifier": client.ACCOUNT}, "resourceType": "ORGANIZATION",
                      "resourceIdentifier": client.ORG, "permission": permission})]
    org_scope = {"accountIdentifier": client.ACCOUNT, "orgIdentifier": client.ORG}
    if rtype == "PROJECT":
        if not projects:
            return [("", {"resourceScope": org_scope, "resourceType": "PROJECT", "resourceIdentifier": None,
                          "permission": permission})]
        return [(p, {"resourceScope": org_scope, "resourceType": "PROJECT", "resourceIdentifier": p,
                     "permission": permission}) for p in projects]
    if not projects:
        return [("", {"resourceScope": org_scope, "resourceType": rtype, "resourceIdentifier": None,
                      "permission": permission})]
    return [(p, {"resourceScope": {**org_scope, "projectIdentifier": p}, "resourceType": rtype,
                 "resourceIdentifier": None, "permission": permission}) for p in projects]


def _aggregate(rule, permission, results, where):
    """One verdict from per-target results [(target, permitted)]."""
    yes = [t for t, ok in results if ok]
    no = [t for t, ok in results if not ok]
    if not no:
        targets = ", ".join(t for t in yes if t) or "the organization"
        return _entry(rule, "granted", f"{where}: {permission} is permitted in {targets}")
    if not yes:
        targets = ", ".join(t for t in no if t) or "the organization"
        return _entry(rule, "denied", f"{where}: {permission} is not permitted in {targets}")
    return _entry(
        rule,
        "partial",
        f"{where}: {permission} is permitted in {len(yes)} of {len(results)} projects; not in {', '.join(no)}",
        scope=yes,
    )


def _acl(ctx, parsed, projects):
    """{rule index: [(target, permitted)]} and the principal, or None when there is no ACL endpoint."""
    wanted = []
    for index, value in parsed.items():
        permission, rtype = value
        for target, item in _items(permission, rtype, projects):
            wanted.append((index, target, item))
    answers, principal = [], {}
    for start in range(0, max(len(wanted), 1), ACL_BATCH):
        chunk = wanted[start : start + ACL_BATCH]
        if not chunk and answers:
            break
        try:
            data = client.call(
                ctx, "POST", "authz/api/acl", body={"permissions": [c[2] for c in chunk]}, org=False, expand=True
            )
        except RwError as exc:
            if client.status_of(exc) == 404:
                return None, {}
            raise
        data = data if isinstance(data, dict) else {}
        principal = data.get("principal") if isinstance(data.get("principal"), dict) else principal
        acl = [a for a in data.get("accessControlList") or [] if isinstance(a, dict)]
        if len(acl) != len(chunk):
            raise RwError("internal", f"Harness answered {len(acl)} access checks for {len(chunk)} asked")
        answers.extend(acl)
    results = {}
    for (index, target, item), answer in zip(wanted, answers):
        if answer.get("permission") not in (None, item["permission"]):
            raise RwError("internal", "Harness answered the access checks out of order")
        results.setdefault(index, []).append((target, answer.get("permitted") is True))
    return results, principal


def _probe_pipeline_view(ctx, projects):
    results = []
    for project in projects:
        try:
            client.call(ctx, "POST", "pipeline/api/pipelines/list",
                        {"projectIdentifier": project, "page": 0, "size": 1}, body={"filterType": "PipelineSetup"})
        except RwError as exc:
            if client.status_of(exc) == 403:
                results.append((project, False))
                continue
            raise
        results.append((project, True))
    return results


def check(ctx, rules, configured_projects=""):
    if not isinstance(rules, list) or len(rules) > MAX_RULES:
        raise RwError("invalid_input", f"rules must be a list of at most {MAX_RULES} rules")
    if any(not isinstance(r, dict) or not r for r in rules):
        raise RwError("invalid_input", "every rule must be a non-empty object")
    rules = [dict(r) for r in rules]
    parsed = {i: parse(r) for i, r in enumerate(rules)}

    scope = resolve(ctx, configured_projects)
    if not rules and scope.listing != "ok" and not (scope.listing == "forbidden" and scope.refusal_code):
        # No rule asks anything, and a passing check with no rules verifies the connection. The
        # listing is then the only call. Harness' own JSON 403 (with an error code) shows it
        # accepted the key; a 404, or a 403 without Harness' error envelope (a wrong URL, a gateway
        # or proxy page), shows nothing, so it fails the check.
        code = "not_found" if scope.listing == "missing" else "permission_denied"
        raise RwError(code, f"the key is not proven: {scope.note}")
    projects = scope.identifiers[:MAX_PROJECTS]
    known = {i: v for i, v in parsed.items() if v is not None and v[1] is not None}
    results, principal = _acl(ctx, known, projects) if known else (None, {})

    out = []
    if results is not None:
        where = "POST /authz/api/acl"
        for index, rule in enumerate(rules):
            value = parsed[index]
            if value is None:
                out.append(_entry(rule, "unverified", "not evaluated: not a Harness permission ({permission: core_<resource>_<action>})"))
            elif value[1] is None:
                out.append(_entry(rule, "unverified", f"{value[0]} names no resource type this check knows; add resourceType to the rule"))
            else:
                out.append(_aggregate(rule, value[0], results.get(index, []), where))
        identity = {"source": "acl", "projects": projects, "projectsFrom": scope.source}
        if principal.get("principalIdentifier"):
            identity["principalIdentifier"] = str(principal["principalIdentifier"])
        if principal.get("principalType"):
            identity["principalType"] = str(principal["principalType"])
    else:
        pipeline_view = None
        for index, rule in enumerate(rules):
            value = parsed[index]
            permission = value[0] if value else None
            if value is None:
                out.append(_entry(rule, "unverified", "not evaluated: not a Harness permission ({permission: core_<resource>_<action>})"))
            elif permission == "core_project_view" and value[1] == "PROJECT":
                if scope.listing == "ok":
                    out.append(_entry(rule, "granted", f"GET /ng/api/projects answered with {len(scope.projects)} projects"))
                elif scope.listing == "forbidden":
                    out.append(_entry(rule, "denied", "GET /ng/api/projects was refused (HTTP 403)"))
                else:
                    out.append(_entry(rule, "unverified", "this Harness has no access check (POST /authz/api/acl answered 404) and no project listing (GET /ng/api/projects answered 404)"))
            elif permission == "core_pipeline_view" and value[1] == "PIPELINE":
                if not projects:
                    out.append(_entry(rule, "unverified", f"no project to probe in: {scope.note or 'the organization has no projects'}"))
                    continue
                if pipeline_view is None:
                    pipeline_view = _probe_pipeline_view(ctx, projects)
                out.append(_aggregate(rule, permission, pipeline_view, "a one-row POST /pipeline/api/pipelines/list per project"))
            else:
                out.append(_entry(rule, "unverified", f"this Harness has no access check (POST /authz/api/acl answered 404) and {permission} has no read probe"))
        identity = {"source": "probe", "projects": projects, "projectsFrom": scope.source}
    if scope.note:
        identity["note"] = scope.note
    return {"access": {"checkedAt": stamp(ctx.now()), "rules": out}, "identity": identity}
