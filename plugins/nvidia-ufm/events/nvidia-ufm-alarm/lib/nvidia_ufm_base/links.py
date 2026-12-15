"""Links: every cable UFM sees, as source and destination ports, with width and severity.

https://networking-docs.nvidia.com/ufmenterpriserestapi/6.26.1/links-rest-api
"""

from . import client, ports
from .util import bare_guid, bounded, count_by, na, severity_rank, text


def _port_name(link, side):
    """`<guid>_<port>` for one end: UFM's source_port_name/destination_port_name, else built from
    the end's node GUID and port number."""
    name = na(link.get(f"{side}_port_name"))
    if name:
        return bare_guid(name)
    guid, number = bare_guid(link.get(f"{side}_guid")), na(link.get(f"{side}_port"))
    return f"{guid}_{number}" if guid and number is not None else None


def compact(link):
    out = {
        "name": str(link.get("name") or ""),
        "sourcePort": _port_name(link, "source"),
        "sourceGuid": bare_guid(link.get("source_guid")),
        "sourceDname": na(link.get("source_port_dname")),
        "sourceNodeDescription": na(link.get("source_port_node_description")),
        "destinationPort": _port_name(link, "destination"),
        "destinationGuid": bare_guid(link.get("destination_guid")),
        "destinationDname": na(link.get("destination_port_dname")),
        "destinationNodeDescription": na(link.get("destination_port_node_description")),
        "width": na(link.get("width")),
        "severity": na(link.get("severity")),
    }
    if "cable_info" in link:
        out["cable"] = ports.cable(link.get("cable_info"))
    return out


def is_degraded(link):
    """A severity above Info or no width (the link is down): the links worth a look."""
    return severity_rank(link["severity"]) > severity_rank("Info") or not link["width"]


def list_links(ctx, system, problems_only, include_cable, max_items):
    params = {
        "system": text(system, "system", required=False),
        "cable_info": "true" if include_cable else "",
    }
    rows = [compact(link) for link in client.items(client.get(ctx, "resources/links", params))]
    if problems_only:
        rows = [r for r in rows if is_degraded(r)]
    rows.sort(key=lambda r: (-severity_rank(r["severity"]), r["name"]))
    out = bounded(rows, max_items)
    out["bySeverity"] = count_by(rows, "severity")
    out["byWidth"] = count_by(rows, "width")
    return out
