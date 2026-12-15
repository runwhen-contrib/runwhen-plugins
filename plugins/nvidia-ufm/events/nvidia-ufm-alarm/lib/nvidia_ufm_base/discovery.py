"""discover: the fabric's switches and hosts, as an rw.discovery.v1 sync.

A resource is named by its system GUID (`72b68d41e11c7048`, UFM's own `name` for a system): a
system name is free text a person sets (switch names and host descriptions may hold spaces or `/`),
the GUID is one path segment and never changes. The system name is the display name. The
connection is the root (D160), so every chain starts at the discovered type.

Links (GET resources/links) say which switches each system is cabled to; they are kept in the
document as `linkedSwitches` (switch GUIDs) for the connects_to relationship. Ports are not
discovered: a fabric has tens of thousands, and their state changes by the minute.
"""

import time

from . import client, links
from .errors import RwError
from .systems import compact

PLATFORM = "nvidia-ufm"
SOURCE = "nvidia-ufm/discover"
BATCH = 500
TYPES = ("switch", "host")   # UFM system types discovered; gateways and routers are not


def connection_path(resource):
    resource = resource or {}
    if resource.get("type") != f"{PLATFORM}/connection" or not resource.get("path"):
        raise RwError("invalid_input", f"discover runs on a {PLATFORM}/connection, got {resource.get('type')!r}")
    return str(resource["path"])


def port_owners(systems):
    """{port name: system GUID} from each system's `ports` list (an HCA port's node GUID is not
    its host's system GUID, so links are mapped through the ports systems list)."""
    owners = {}
    for system in systems:
        for port in system["ports"]:
            owners[str(port).lower()] = system["name"]
    return owners


def linked_switches(systems, link_rows):
    """{system GUID: sorted switch GUIDs it has a link to}. A link end maps to the system whose port list
    names it, else (a switch port) to the system with the port's node GUID."""
    owners = port_owners(systems)
    names = {s["name"] for s in systems}
    switches = {s["name"] for s in systems if s["type"] == "switch"}
    out = {name: set() for name in names}

    def owner(port):
        # a switch port's node GUID is the switch's own GUID, so a port its system's list leaves out still maps
        port = str(port or "").lower()
        guid = port.rpartition("_")[0]
        return owners.get(port) or (guid if guid in names else None)

    for link in link_rows:
        ends = [owner(link.get(k)) for k in ("sourcePort", "destinationPort")]
        if None in ends or ends[0] == ends[1]:
            continue
        a, b = ends
        if b in switches:
            out[a].add(b)
        if a in switches:
            out[b].add(a)
    return {k: sorted(v) for k, v in out.items()}


def document(system, linked):
    return {
        "systemGuid": system["systemGuid"] or system["name"],
        "systemName": system["systemName"],
        "type": system["type"],
        "role": system["role"],
        "model": system["model"],
        "description": system["description"],
        "vendor": system["vendor"],
        "technology": system["technology"],
        "firmware": system["firmware"],
        "softwareVersion": system["softwareVersion"],
        "ip": system["ip"],
        "psid": system["psid"],
        "portCount": system["portCount"],
        "state": system["state"],
        "severity": system["severity"],
        "totalAlarms": system["totalAlarms"],
        "inMaintenance": system["inMaintenance"],
        "linkedSwitches": linked,
    }


def summarize(counts, partitions, errors, duration_ms):
    totals = {"complete": 0, "failed": 0, "forbidden": 0, "excluded": 0}
    for p in partitions:
        totals[p["status"]] += 1
    summary = {"counts": dict(counts), "partitions": totals, "durationMs": duration_ms}
    if errors:
        summary["errors"] = list(errors)
    return summary


def discover(ctx, max_items):
    """(outputs, sync document)."""
    started = time.monotonic()
    path = connection_path(ctx.resource)
    try:
        rows = [compact(s) for s in client.items(client.get(ctx, "resources/systems"))]
    except RwError as exc:
        if exc.code == "permission_denied" and (exc.details or {}).get("status") == 403:
            raise RwError("permission_denied", f"listing systems was refused: {exc}", details=exc.details) from None
        raise
    rows = [r for r in rows if r["name"] and r["type"] in TYPES]

    errors = []
    try:
        link_rows = [links.compact(link) for link in client.items(client.get(ctx, "resources/links"))]
    except RwError as exc:
        link_rows = []
        reason = f"listing links failed, so no connects_to edges this run: {exc}"
        errors.append({"code": exc.code, "message": reason, "scope": "links"})
        ctx.error(exc.code, reason, scope="links")
    linked = linked_switches(rows, link_rows)

    items, partitions, counts, listing = [], [], {}, []
    for kind in TYPES:
        found = sorted((r for r in rows if r["type"] == kind), key=lambda r: (r["systemName"], r["name"]))
        status, reason = "complete", None
        if len(found) > max_items:
            status = "failed"
            reason = (f"UFM has {len(found)} {kind} systems and maxItems is {max_items}: the partition is not "
                      "complete, so nothing is swept; raise maxItems")
            found = found[:max_items]
            errors.append({"code": "internal", "message": reason, "scope": kind})
            ctx.error("internal", reason, scope=kind)
        partition = {"type": kind, "parentPath": path, "status": status, "count": len(found)}
        if reason:
            partition["reason"] = reason
        partitions.append(partition)
        counts[kind] = len(found)
        for system in found:
            items.append({
                "identity": {"platform": PLATFORM, "chain": [{"type": kind, "name": system["name"]}]},
                "displayName": (system["systemName"] or system["name"])[:255],
                "document": document(system, linked.get(system["name"], [])),
            })
            listing.append({"type": kind, "name": system["name"], "systemName": system["systemName"],
                            "model": system["model"], "severity": system["severity"]})

    summary = summarize(counts, partitions, errors, int((time.monotonic() - started) * 1000))
    batches = [{"seq": i // BATCH + 1, "items": items[i : i + BATCH]} for i in range(0, len(items), BATCH)]
    sync = {
        "apiVersion": "rw.discovery.v1",
        "open": {"source": SOURCE, "scopePath": path, "mode": "full"},
        "batches": batches,
        "commit": {"partitions": partitions, "summary": summary},
    }
    outputs = {
        "summary": summary,
        "systems": {"total": len(listing), "omitted": max(len(listing) - 200, 0), "items": listing[:200]},
    }
    return outputs, sync
