"""discover: the server's host groups and hosts, as an rw.discovery.v1 sync.

A resource is named by its Zabbix id (groupid, hostid): host group names hold spaces and `/`
("Templates/Databases"), host technical names may hold spaces, and both can be renamed. The
display name is the group name or the host's visible name. Both types sit directly under the
connection (D160): a host is in several groups, so it cannot be a group's child; the membership
is a `member_of` edge instead.
"""

import time

from . import client
from .errors import RwError
from .hosts import HOST_FIELDS, INTERFACE_FIELDS, compact
from .util import number, split, text

PLATFORM = "zabbix"
SOURCE = "zabbix/discover"
BATCH = 500  # items per batch (rw.discovery.v1 itemsBatch)
LISTED = 200


def connection_path(resource):
    resource = resource or {}
    if resource.get("type") != f"{PLATFORM}/connection" or not resource.get("path"):
        raise RwError("invalid_input", f"discover runs on a {PLATFORM}/connection, got {resource.get('type')!r}")
    return str(resource["path"])


def labels(tags):
    """Host tags as labels (tag: value); the first value of a tag wins."""
    out = {}
    for tag in tags or []:
        out.setdefault(tag["tag"], tag["value"])
    return out


def _read(ctx, method, params, kind, max_items):
    """(rows, status, reason) for one type: complete only when every row was read."""
    try:
        found = client.rows(ctx, method, dict(params, limit=max_items + 1))
    except RwError as exc:
        if client.is_method_denied(exc):
            return [], "forbidden", f"{method} was refused: {exc}"
        if exc.code in ("invalid_input", "permission_denied", "not_found", "dependency"):
            raise
        return [], "failed", f"listing {kind}s failed: {exc}"
    if len(found) > max_items:
        return found[:max_items], "failed", (
            f"more than {max_items} {kind}s match and maxItems is {max_items}: the partition is not "
            "complete, so nothing is swept; narrow hostGroups or raise maxItems"
        )
    return found, "complete", None


def group_document(row):
    return {
        "groupid": str(row.get("groupid") or ""),
        "name": str(row.get("name") or ""),
        "hostCount": int(number(row.get("hosts")) or 0) if not isinstance(row.get("hosts"), list) else len(row["hosts"]),
        "discovered": str(row.get("flags")) == "4",
    }


def summarize(counts, partitions, errors, duration_ms):
    totals = {"complete": 0, "failed": 0, "forbidden": 0, "excluded": 0}
    for p in partitions:
        totals[p["status"]] += 1
    summary = {"counts": dict(counts), "partitions": totals, "durationMs": duration_ms}
    if errors:
        summary["errors"] = list(errors)
    return summary


def discover(ctx, host_groups, monitored_only, max_items):
    """(outputs, sync document)."""
    started = time.monotonic()
    path = connection_path(ctx.resource)
    wanted = split(text(host_groups, "hostGroups", required=False))
    items, partitions, counts, errors, listing = [], [], {}, [], []

    def record(kind, status, reason, count):
        partition = {"type": kind, "parentPath": path, "status": status, "count": count}
        if reason:
            partition["reason"] = reason
            code = "permission_denied" if status == "forbidden" else "internal"
            errors.append({"code": code, "message": reason, "scope": kind})
            ctx.error(code, reason, scope=kind)
        partitions.append(partition)
        counts[kind] = count

    group_params = {"output": ["groupid", "name", "flags"], "selectHosts": "count", "sortfield": "name"}
    if wanted:
        group_params["filter"] = {"name": wanted}
    groups, status, reason = _read(ctx, "hostgroup.get", group_params, "host group", max_items)
    if wanted and status == "complete":
        missing = sorted(set(wanted) - {str(g.get("name")) for g in groups})
        if missing:
            ctx.error("not_found", f"no host group named {', '.join(missing)}", scope="host-group")
    record("host-group", status, reason, len(groups))
    for row in groups:
        doc = group_document(row)
        if not doc["groupid"]:
            continue
        items.append(
            {
                "identity": {"platform": PLATFORM, "chain": [{"type": "host-group", "name": doc["groupid"]}]},
                "displayName": (doc["name"] or doc["groupid"])[:255],
                "document": doc,
            }
        )
        listing.append({"type": "host-group", "id": doc["groupid"], "displayName": doc["name"]})

    host_params = {
        "output": HOST_FIELDS,
        "selectHostGroups": ["groupid", "name"],
        "selectInterfaces": INTERFACE_FIELDS,
        "selectParentTemplates": ["templateid", "name"],
        "selectTags": ["tag", "value"],
        "sortfield": "hostid",
    }
    if monitored_only:
        host_params["monitored_hosts"] = True
    skip_hosts = False
    if wanted:
        if status != "complete":
            skip_hosts = True
        else:
            host_params["groupids"] = sorted((str(g["groupid"]) for g in groups), key=int)
            skip_hosts = not host_params["groupids"]
    if skip_hosts:
        why = "the host groups to filter on could not be read" if status != "complete" else "no host group matched hostGroups"
        partitions.append({"type": "host", "parentPath": path, "status": "excluded", "count": 0, "reason": why})
        counts["host"] = 0
    else:
        hosts, h_status, h_reason = _read(ctx, "host.get", host_params, "host", max_items)
        record("host", h_status, h_reason, len(hosts))
        for row in hosts:
            doc = compact(row)
            if not doc["hostid"]:
                continue
            item = {
                "identity": {"platform": PLATFORM, "chain": [{"type": "host", "name": doc["hostid"]}]},
                "displayName": (doc["name"] or doc["host"] or doc["hostid"])[:255],
                "document": doc,
            }
            host_labels = labels(doc["tags"])
            if host_labels:
                item["labels"] = host_labels
            items.append(item)
            listing.append({"type": "host", "id": doc["hostid"], "displayName": doc["name"] or doc["host"]})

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
        "resources": {"total": len(listing), "items": listing[:LISTED], "omitted": max(len(listing) - LISTED, 0)},
    }
    return outputs, sync
