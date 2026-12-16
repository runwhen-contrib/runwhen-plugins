"""Ports: list (by system, state, high BER), get one with its cable and recent counters, and the
ports OpenSM holds as unhealthy.

https://networking-docs.nvidia.com/ufmenterpriserestapi/6.26.1/ports-rest-api
https://networking-docs.nvidia.com/ufmenterpriserestapi/6.26.1/unhealthy-ports-rest-api
"""

import re

from . import client, telemetry
from .errors import RwError
from .util import as_int, bare_guid, bounded, count_by, na, severity_rank, text, ufm_time

PORT_NAME = re.compile(r"^(0x)?[0-9a-fA-F]{16}_[0-9]{1,4}$")
ACTIVE = ("", "true", "false")


def cable(info):
    """Cable/transceiver data, from UFM's documented keys (part_number, serial_number, revision) or
    the short ones some versions send (pn, sn, rev)."""
    if not isinstance(info, dict):
        return None
    pick = lambda *keys: next((na(info.get(k)) for k in keys if na(info.get(k)) is not None), None)  # noqa: E731
    return {
        "identifier": pick("identifier"),
        "vendor": pick("vendor"),
        "partNumber": pick("part_number", "pn"),
        "serialNumber": pick("serial_number", "sn"),
        "revision": pick("revision", "rev"),
        "length": pick("length"),
        "technology": pick("technology"),
        "type": pick("type"),
        "temperature": pick("temperature"),
        "fwVersion": pick("fw_version"),
    }


def compact(port):
    out = {
        "name": str(port.get("name") or ""),
        "systemName": port.get("system_name") or "",
        "systemGuid": bare_guid(port.get("systemID") or port.get("system_guid")),
        "guid": bare_guid(port.get("guid")),
        "number": as_int(port.get("number")),
        "dname": na(port.get("dname")),
        "nodeDescription": na(port.get("node_description")),
        "lid": as_int(port.get("lid")),
        "physicalState": na(port.get("physical_state")),
        "logicalState": na(port.get("logical_state")),
        "severity": na(port.get("severity")),
        "activeSpeed": na(port.get("active_speed")),
        "activeWidth": na(port.get("active_width")),
        "highBerSeverity": na(port.get("high_ber_severity")),
        "peer": na(port.get("peer")),
        "peerNodeName": na(port.get("peer_node_name")),
        "peerPortDname": na(port.get("peer_port_dname")),
        "peerGuid": bare_guid(na(port.get("peer_guid")) or na(port.get("peer_node_guid")) or ""),
        "tier": as_int(port.get("tier")),
        "mtu": as_int(port.get("mtu")),
    }
    if "cable_info" in port:
        out["cable"] = cable(port.get("cable_info"))
    return out


def sort_key(port):
    return (port["systemName"], port["number"] if port["number"] is not None else 0, port["name"])


def is_unhealthy(port):
    """Not Active, a high-BER severity, or a severity above Info: the ports worth a look."""
    return (
        (port["logicalState"] or "") != "Active"
        or port["highBerSeverity"] is not None
        or severity_rank(port["severity"]) > severity_rank("Info")
    )


def counts(rows):
    return {
        "byLogicalState": count_by(rows, "logicalState"),
        "bySeverity": count_by(rows, "severity"),
        "highBer": sum(1 for r in rows if r["highBerSeverity"] is not None),
    }


def port_name(value, name="port"):
    value = text(value, name, limit=64)
    if not PORT_NAME.match(value):
        raise RwError("invalid_input", f"{name} must be a UFM port name, <node GUID>_<port number> (e.g. 72b68d41e11c7048_8); got {value!r}")
    return bare_guid(value)


def list_ports(ctx, system, active, high_ber_only, problems_only, include_cable, max_items):
    active = text(active, "active", required=False).lower()
    if active not in ACTIVE:
        raise RwError("invalid_input", "active must be true, false or empty")
    params = {
        "system": text(system, "system", required=False),
        "active": active,
        "high_ber_only": "true" if high_ber_only else "",
        "cable_info": "true" if include_cable else "",
    }
    rows = [compact(p) for p in client.items(client.get(ctx, "resources/ports", params))]
    if problems_only:
        rows = [r for r in rows if is_unhealthy(r)]
    rows.sort(key=sort_key)
    out = bounded(rows, max_items)
    out.update(counts(rows))
    return out


def get_port(ctx, port, window):
    name = port_name(port)
    found = client.one(client.get(ctx, f"resources/ports/{client.segment(name)}", {"cable_info": "true"}))
    if not found:
        raise RwError("not_found", f"UFM returned no port {name}")
    out = compact(found)
    out["counters"] = None
    start = f"-{window}min"
    try:
        series = telemetry.history(ctx, [name], telemetry.DEFAULT_ATTRIBUTES, start, "")
    except RwError as exc:
        ctx.error(exc.code, f"reading the port's telemetry failed: {exc}", scope="telemetry")
    else:
        summary = telemetry.summarize(series, max_points=0).get(name)
        out["counters"] = {"window": start, "attributes": summary or {}}
    return out


def unhealthy(row):
    """One entry of GET app/unhealthy_ports, from UFM's documented keys (UnhealthyGUID, PeerNode,
    Condition, ...) or a flatter snake_case form."""
    pick = lambda *keys: next((na(row.get(k)) for k in keys if na(row.get(k)) is not None), None)  # noqa: E731
    condition = pick("Condition", "reason")
    if isinstance(condition, str):
        condition = [condition]
    guid = bare_guid(pick("UnhealthyGUID", "port_guid") or "")
    number = as_int(pick("UnhealthyPortNumber"))
    name = pick("port") or (f"{guid}_{number}" if guid and number is not None else None)
    return {
        "port": name,
        "node": pick("UnhealthyNode", "system_name"),
        "dname": pick("UnhealthyPortDname", "dname"),
        "guid": guid or None,
        "peerNode": pick("PeerNode", "peer_node_name"),
        "peerPort": pick("PeerPort", "peer_port"),
        "peerGuid": bare_guid(pick("PeerGUID") or "") or None,
        "state": pick("State", "state"),
        "condition": [str(c) for c in condition or []],
        "statusTime": pick("StatusTime", "timestamp"),
        "statusTimeIso": ufm_time(pick("timestamp")),
    }


def list_unhealthy_ports(ctx, max_items):
    rows = [unhealthy(r) for r in client.items(client.get(ctx, "app/unhealthy_ports"))]
    rows.sort(key=lambda r: (str(r["node"] or ""), str(r["port"] or "")))
    return bounded(rows, max_items)
