"""Systems (switches, hosts, gateways, routers): list and get, as compact records.

https://networking-docs.nvidia.com/ufmenterpriserestapi/6.26.1/systems-rest-api
"""

from . import client, ports
from .errors import RwError
from .util import as_int, at_least, bare_guid, bounded, count_by, is_guid, na, severity, severity_rank, text

TYPES = ("switch", "host", "gateway", "router")
ROLES = ("core", "tor", "endpoint")


def compact(system):
    """A system as the tasks return it: what an engineer looks at."""
    port_names = [p for p in system.get("ports") or [] if isinstance(p, str)]
    return {
        "name": bare_guid(system.get("name") or system.get("system_guid") or system.get("guid")),
        "systemName": system.get("system_name") or "",
        "systemGuid": bare_guid(system.get("system_guid") or system.get("guid")),
        "type": str(system.get("type") or "").lower(),
        "role": na(system.get("role")),
        "model": na(system.get("model")),
        "description": na(system.get("description")),
        "vendor": na(system.get("vendor")),
        "technology": na(system.get("technology")),
        "firmware": na(system.get("fw_version")),
        "softwareVersion": na(system.get("sw_version")),
        "ip": na(system.get("ip")),
        "state": na(system.get("state")),
        "severity": na(system.get("severity")),
        "totalAlarms": as_int(system.get("total_alarms")),
        "inMaintenance": system.get("in_maintenance") if isinstance(system.get("in_maintenance"), bool) else None,
        "isManaged": system.get("is_managed") if isinstance(system.get("is_managed"), bool) else None,
        "temperature": na(system.get("temperature")),
        "uptime": na(system.get("uptime")),
        "psid": na(system.get("psid")),
        "portCount": len(port_names),
        "ports": sorted(port_names, key=_port_order),
    }


def _port_order(name):
    guid, _, number = str(name).rpartition("_")
    return (guid, int(number) if number.isdigit() else 0, str(name))


def _sort_key(system):
    return (-severity_rank(system["severity"]), system["type"], system["systemName"], system["name"])


def list_systems(ctx, system_type, model, role, min_severity, max_items):
    system_type = text(system_type, "type", required=False).lower()
    if system_type and system_type not in TYPES:
        raise RwError("invalid_input", f"type must be one of {', '.join(TYPES)}; got {system_type!r}")
    role = text(role, "role", required=False).lower()
    if role and role not in ROLES:
        raise RwError("invalid_input", f"role must be one of {', '.join(ROLES)}; got {role!r}")
    floor = severity(min_severity, "minSeverity")
    params = {"type": system_type, "model": text(model, "model", required=False), "role": role}
    rows = [compact(s) for s in client.items(client.get(ctx, "resources/systems", params))]
    rows = [r for r in rows if at_least(r["severity"], floor)]
    rows.sort(key=_sort_key)
    out = bounded([{k: v for k, v in r.items() if k != "ports"} for r in rows], max_items)
    out["bySeverity"] = count_by(rows, "severity")
    out["byType"] = count_by(rows, "type")
    return out


def find(ctx, system):
    """One system by its GUID (UFM's system name, `name`) or its system_name (hostname or switch
    name). A GUID is read with GET resources/systems/<guid>; a name that UFM does not answer for is
    matched against the system list."""
    system = text(system, "system")
    if is_guid(system):
        return client.one(client.get(ctx, f"resources/systems/{client.segment(bare_guid(system))}"))
    try:
        found = client.one(client.get(ctx, f"resources/systems/{client.segment(system)}"))
    except RwError as exc:
        if exc.code != "not_found":
            raise
        found = None
    if found:
        return found
    wanted = system.lower()
    for row in client.items(client.get(ctx, "resources/systems")):
        if str(row.get("system_name") or "").lower() == wanted:
            return row
    raise RwError("not_found", f"UFM has no system named {system}")


def get_system(ctx, system, max_items):
    found = find(ctx, system)
    if not found:
        raise RwError("not_found", f"UFM returned no system for {system}")
    out = compact(found)
    out["ports"] = None
    port_rows = []
    try:
        port_rows = [ports.compact(p) for p in client.items(client.get(ctx, "resources/ports", {"system": out["name"]}))]
    except RwError as exc:
        ctx.error(exc.code, f"reading the system's ports failed: {exc}", scope="ports")
    else:
        port_rows.sort(key=ports.sort_key)
        listing = bounded(port_rows, max_items)
        listing.update(ports.counts(port_rows))
        out["ports"] = listing
    return out
