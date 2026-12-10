"""Hosts and host groups: name resolution, the compact host an agent reads, find-hosts and get-host.

https://www.zabbix.com/documentation/6.4/en/manual/api/reference/host/get
https://www.zabbix.com/documentation/6.4/en/manual/api/reference/hostgroup/get
"""

from . import client
from .errors import RwError
from .util import (
    AVAILABILITY,
    INTERFACE_TYPES,
    clamp,
    flag,
    is_id,
    iso,
    number,
    severity_name,
    split,
    tag_filters,
    tag_list,
    tag_strings,
    text,
)

HOST_FIELDS = ["hostid", "host", "name", "status", "maintenance_status", "description", "flags"]
INTERFACE_FIELDS = ["interfaceid", "type", "main", "ip", "dns", "port", "useip", "available", "error"]
MAX_LIMIT = 1000


def group_ids(ctx, names):
    """(groupids, names not found) for host group names (or groupids)."""
    names = split(names)
    if not names:
        return [], []
    wanted_ids = [n for n in names if is_id(n)]
    wanted_names = [n for n in names if not is_id(n)]
    found_ids, missing = list(wanted_ids), []
    if wanted_names:
        groups = client.rows(ctx, "hostgroup.get", {"output": ["groupid", "name"], "filter": {"name": wanted_names}})
        by_name = {g.get("name"): str(g.get("groupid")) for g in groups}
        for name in wanted_names:
            if name in by_name:
                found_ids.append(by_name[name])
            else:
                missing.append(name)
    return found_ids, missing


def host_ids(ctx, names):
    """(hostids, names not found) for host technical names (or hostids)."""
    names = split(names)
    if not names:
        return [], []
    wanted_ids = [n for n in names if is_id(n)]
    wanted_names = [n for n in names if not is_id(n)]
    found_ids, missing = list(wanted_ids), []
    if wanted_names:
        hosts = client.rows(ctx, "host.get", {"output": ["hostid", "host"], "filter": {"host": wanted_names}})
        by_name = {h.get("host"): str(h.get("hostid")) for h in hosts}
        for name in wanted_names:
            if name in by_name:
                found_ids.append(by_name[name])
            else:
                missing.append(name)
    return found_ids, missing


def resolve_filters(ctx, host="", host_group=""):
    """{hostids, groupids} for host and host group name inputs; not_found when every name of an
    input is unknown (the query would otherwise silently widen to everything)."""
    params = {}
    if split(host):
        found, missing = host_ids(ctx, host)
        if not found:
            raise RwError("not_found", f"no host with the technical name {', '.join(missing)}")
        params["hostids"] = found
    if split(host_group):
        found, missing = group_ids(ctx, host_group)
        if not found:
            raise RwError("not_found", f"no host group named {', '.join(missing)}")
        params["groupids"] = found
    return params


def interface(row):
    return {
        "type": INTERFACE_TYPES.get(str(row.get("type")), str(row.get("type") or "")),
        "main": flag(row.get("main")),
        "ip": str(row.get("ip") or ""),
        "dns": str(row.get("dns") or ""),
        "port": str(row.get("port") or ""),
        "available": AVAILABILITY.get(str(row.get("available")), "unknown"),
        "error": str(row.get("error") or ""),
    }


def availability(interfaces):
    """The host's availability as the frontend's badge sums it: unavailable when any main
    interface is, available when one is, else unknown."""
    states = [i["available"] for i in interfaces if i["main"]] or [i["available"] for i in interfaces]
    if "unavailable" in states:
        return "unavailable"
    if "available" in states:
        return "available"
    return "unknown"


def compact(row):
    """The host as tasks return it."""
    interfaces = [interface(i) for i in row.get("interfaces") or [] if isinstance(i, dict)]
    groups = row.get("hostgroups") if row.get("hostgroups") is not None else row.get("groups")
    out = {
        "hostid": str(row.get("hostid") or ""),
        "host": str(row.get("host") or ""),
        "name": str(row.get("name") or ""),
        "status": "monitored" if str(row.get("status")) == "0" else "unmonitored",
        "inMaintenance": flag(row.get("maintenance_status")),
        "availability": availability(interfaces),
        "discovered": str(row.get("flags")) == "4",
        "description": str(row.get("description") or ""),
        "interfaces": interfaces,
        "hostGroups": [str(g.get("name")) for g in groups or [] if isinstance(g, dict) and g.get("name")],
        "hostGroupIds": [str(g.get("groupid")) for g in groups or [] if isinstance(g, dict) and g.get("groupid")],
        "templates": [str(t.get("name")) for t in row.get("parentTemplates") or [] if isinstance(t, dict) and t.get("name")],
        "tags": tag_list(row.get("tags")),
        "tagStrings": tag_strings(row.get("tags")),
    }
    return out


def host_params(extra=None):
    params = {
        "output": HOST_FIELDS,
        "selectHostGroups": ["groupid", "name"],
        "selectInterfaces": INTERFACE_FIELDS,
        "selectParentTemplates": ["templateid", "name"],
        "selectTags": ["tag", "value"],
    }
    params.update(extra or {})
    return params


def find_hosts(ctx, name, host_group, tag, status, limit):
    """Hosts by name (technical or visible, `*` wildcards), host group, tag and status."""
    limit = clamp(limit, 1, MAX_LIMIT, "limit")
    name = text(name, "name", required=False, limit=255)
    status = text(status, "status", required=False, limit=20).lower()
    if status not in ("", "monitored", "unmonitored"):
        raise RwError("invalid_input", f"status must be monitored, unmonitored or empty; got {status!r}")
    extra = {"sortfield": "name", "limit": limit + 1}
    extra.update(resolve_filters(ctx, "", host_group))
    if name:
        extra.update({"search": {"host": name, "name": name}, "searchByAny": True, "searchWildcardsEnabled": True})
    tags = tag_filters(tag)
    if tags:
        extra.update({"tags": tags, "evaltype": 0})
    if status:
        extra["filter"] = {"status": "0" if status == "monitored" else "1"}
    found = client.rows(ctx, "host.get", host_params(extra))
    items = [compact(h) for h in found[:limit]]
    return {"count": len(items), "more": len(found) > limit, "items": items}


def resolve_host(ctx, host):
    """One host row (hostid, host, name) from a hostid, technical name or visible name."""
    host = text(host, "host", limit=255)
    if is_id(host):
        found = client.rows(ctx, "host.get", {"output": ["hostid", "host", "name"], "hostids": [host]})
    else:
        found = client.rows(ctx, "host.get", {"output": ["hostid", "host", "name"], "filter": {"host": [host]}})
        if not found:
            found = client.rows(ctx, "host.get", {"output": ["hostid", "host", "name"], "filter": {"name": [host]}})
    if not found:
        raise RwError("not_found", f"no host {host!r} (by hostid, technical name or visible name)")
    return found[0]


def get_host(ctx, host, max_problems):
    """One host with its interfaces, groups, templates, item and trigger counts, and the problems
    open on it now."""
    max_problems = clamp(max_problems, 1, 500, "maxProblems")
    ref = resolve_host(ctx, host)
    hostid = str(ref.get("hostid"))
    found = client.rows(
        ctx,
        "host.get",
        host_params({"hostids": [hostid], "selectItems": "count", "selectTriggers": "count"}),
    )
    if not found:
        raise RwError("not_found", f"host {hostid} is no longer visible")
    row = found[0]
    out = compact(row)
    out["itemCount"] = number(row.get("items")) if not isinstance(row.get("items"), list) else len(row["items"])
    out["triggerCount"] = number(row.get("triggers")) if not isinstance(row.get("triggers"), list) else len(row["triggers"])
    problems = client.rows(
        ctx,
        "problem.get",
        {
            "hostids": [hostid],
            "output": ["eventid", "objectid", "clock", "name", "severity", "acknowledged", "suppressed", "r_eventid"],
            "selectTags": ["tag", "value"],
            "sortfield": ["eventid"],
            "sortorder": "DESC",
            "limit": max_problems + 1,
        },
    )
    now_s = int(ctx.now().timestamp())
    out["openProblems"] = [
        {
            "eventid": str(p.get("eventid") or ""),
            "name": str(p.get("name") or ""),
            "severity": int(number(p.get("severity")) or 0),
            "severityName": severity_name(p.get("severity")),
            "acknowledged": flag(p.get("acknowledged")),
            "suppressed": flag(p.get("suppressed")),
            "clock": iso(p.get("clock")),
            "durationSeconds": max(0, now_s - int(number(p.get("clock")) or now_s)),
            "triggerid": str(p.get("objectid") or ""),
            "tagStrings": tag_strings(p.get("tags")),
        }
        for p in problems[:max_problems]
        if str(p.get("r_eventid") or "0") == "0"
    ]
    out["moreProblems"] = len(problems) > max_problems
    return out
