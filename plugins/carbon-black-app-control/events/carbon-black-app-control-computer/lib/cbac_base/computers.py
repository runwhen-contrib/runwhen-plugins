"""Computers (App Control agents): list with filters, get one by id or name.

https://developer.carbonblack.com/reference/enterprise-protection/8.11.0/rest-api/ (computer)
"""

from . import client
from .errors import RwError
from .util import (
    clamp,
    condition,
    enforcement,
    escape,
    is_id,
    iso,
    name_conditions,
    sort_spec,
    split_name,
    text,
    tristate,
)

MAX_LIMIT = 1000
MAX_CONDITIONS = 10


def compact(c):
    """A computer as tasks and events return it: identity, policy and enforcement, connection,
    and agent health, flat."""
    domain, host = split_name(c.get("name"))
    level = c.get("enforcementLevel")
    offline_level = c.get("disconnectedEnforcementLevel")
    return {
        "id": c.get("id"),
        "name": c.get("name") or "",
        "hostName": host,
        "domain": domain,
        "description": c.get("description") or "",
        "computerTag": c.get("computerTag") or "",
        "policyId": c.get("policyId"),
        "policyName": c.get("policyName") or "",
        "enforcementLevel": level,
        "enforcement": enforcement(level),
        "disconnectedEnforcementLevel": offline_level,
        "disconnectedEnforcement": enforcement(offline_level),
        "connected": bool(c.get("connected")),
        "lastPollDate": iso(c.get("lastPollDate")),
        "lastRegisterDate": iso(c.get("lastRegisterDate")),
        "daysOffline": c.get("daysOffline"),
        "isActive": c.get("isActive"),
        "ipAddress": c.get("ipAddress") or "",
        "osShortName": c.get("osShortName") or "",
        "agentVersion": c.get("agentVersion") or "",
        "hasHealthCheckErrors": c.get("hasHealthCheckErrors"),
        "policyStatus": c.get("policyStatus") or "",
        "upgradeStatus": c.get("upgradeStatus") or "",
        "tamperProtectionActive": c.get("tamperProtectionActive"),
        "initializing": c.get("initializing"),
        "deleted": bool(c.get("deleted")),
        "uninstalled": bool(c.get("uninstalled")),
        "template": bool(c.get("template")),
    }


DETAIL_FIELDS = (
    "osName",
    "users",
    "macAddress",
    "virtualized",
    "virtualPlatform",
    "machineModel",
    "processorCount",
    "processorModel",
    "memorySize",
    "dateCreated",
    "previousPolicyId",
    "automaticPolicy",
    "localApproval",
    "policyStatusDetails",
    "upgradeError",
    "upgradeErrorTime",
    "upgradeErrorCount",
    "syncPercent",
    "initPercent",
    "agentQueueSize",
    "agentCacheSize",
    "clVersion",
    "prioritized",
    "supportedKernel",
    "cbSensorId",
    "cbSensorVersion",
    "hasDuplicates",
    "lastRenameDate",
)


def detailed(c):
    out = compact(c)
    for key in DETAIL_FIELDS:
        if key in c:
            value = c[key]
            out[key] = iso(value) if key in ("dateCreated", "upgradeErrorTime", "lastRenameDate") else value
    return out


def conditions(connected="", policy="", name="", extra=(), include_deleted=False):
    """The q conditions list-computers sends, in a stable order."""
    out = []
    state = tristate(connected, "connected")
    if state != "":
        out.append(f"connected:{'true' if state else 'false'}")
    policy = text(policy, "policy", required=False, limit=256)
    if policy:
        out.append(f"policyId:{policy}" if is_id(policy) else f"policyName:{policy.replace('|', chr(92) + '|')}")
    named = name_conditions(text(name, "name", required=False, limit=256))
    if named:
        out.append(named)
    extra = [e for e in (extra or []) if str(e).strip()]
    if len(extra) > MAX_CONDITIONS:
        raise RwError("invalid_input", f"q takes at most {MAX_CONDITIONS} conditions")
    out += [condition(e) for e in extra]
    if not include_deleted and not any(c.lower().startswith("deleted") for c in out):
        out.append("deleted:false")
    return out


def list_computers(ctx, connected, policy, name, q, include_deleted, sort, limit):
    limit = clamp(limit, 1, MAX_LIMIT, "limit")
    if isinstance(q, str):
        q = [q]
    conds = conditions(connected, policy, name, q, include_deleted)
    order = sort_spec(sort, "name ASC")
    rows = client.get(ctx, "computer", [("q", c) for c in conds] + [("sort", order), ("limit", str(limit))])
    if not isinstance(rows, list):
        raise RwError("internal", "App Control's computer answer is not a list")
    items = [compact(c) for c in rows if isinstance(c, dict)]
    total = len(items) if len(items) < limit else client.count(ctx, "computer", conds)
    return {
        "query": conds,
        "sort": order,
        "total": total,
        "omitted": max(total - len(items), 0),
        "connected": sum(1 for i in items if i["connected"]),
        "disconnected": sum(1 for i in items if not i["connected"]),
        "items": items,
    }


def find_by_name(ctx, name):
    """The computer a name names: `US-DC\\USAPP01` or the host part `USAPP01` (case-insensitive).
    Prefers a computer that is not deleted, then the newest id."""
    domain, host = split_name(name)
    if not host or "*" in host:
        raise RwError("invalid_input", "computer must be an id or a computer name without wildcards")
    rows = client.get(ctx, "computer", [("q", f"name:{escape(host)}|*\\\\{escape(host)}"), ("limit", "50")])
    rows = [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []
    wanted = str(name).lower()

    def same(row):
        full = str(row.get("name") or "").lower()
        if domain:
            return full == wanted
        return full == wanted or split_name(full)[1] == host.lower()

    found = [r for r in rows if same(r)]
    if not found:
        raise RwError("not_found", f"no App Control computer is named {name}")
    live = [r for r in found if not r.get("deleted")]
    pool = live or found
    if len(live) > 1:
        ids = ", ".join(str(r.get("id")) for r in live)
        raise RwError("invalid_input", f"{len(live)} computers are named {name} (ids {ids}); pass the id")
    return max(pool, key=lambda r: r.get("id") or 0)


def get_computer(ctx, computer):
    computer = text(computer, "computer", limit=256)
    if is_id(computer):
        doc = client.get(ctx, f"computer/{client.segment(computer)}")
    else:
        doc = find_by_name(ctx, computer)
    if not isinstance(doc, dict) or doc.get("id") is None:
        raise RwError("internal", f"App Control returned no computer for {computer}")
    return detailed(doc)
