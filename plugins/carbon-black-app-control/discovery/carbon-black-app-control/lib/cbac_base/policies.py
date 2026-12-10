"""Policies: list, and get one with the computers in it that are disconnected.

https://developer.carbonblack.com/reference/enterprise-protection/8.11.0/rest-api/ (policy)
"""

from . import client
from .computers import compact as compact_computer
from .errors import RwError
from .util import clamp, enforcement, escape, is_id, iso, pattern, text

MAX_LIMIT = 1000
MAX_DISCONNECTED = 50


def compact(p):
    level = p.get("enforcementLevel")
    offline_level = p.get("disconnectedEnforcementLevel")
    total = p.get("totalComputers")
    connected = p.get("connectedComputers")
    return {
        "id": p.get("id"),
        "name": p.get("name") or "",
        "description": p.get("description") or "",
        "packageName": p.get("packageName") or "",
        "enforcementLevel": level,
        "enforcement": enforcement(level),
        "disconnectedEnforcementLevel": offline_level,
        "disconnectedEnforcement": enforcement(offline_level),
        "totalComputers": total,
        "connectedComputers": connected,
        "disconnectedComputers": (total - connected) if isinstance(total, int) and isinstance(connected, int) else None,
        "atEnforcementComputers": p.get("atEnforcementComputers"),
        "automatic": p.get("automatic"),
        "readOnly": p.get("readOnly"),
        "hidden": p.get("hidden"),
        "reputationEnabled": p.get("reputationEnabled"),
        "allowAgentUpgrades": p.get("allowAgentUpgrades"),
        "dateModified": iso(p.get("dateModified")),
        "modifiedByUserId": p.get("modifiedByUserId"),
    }


def list_policies(ctx, name, limit):
    limit = clamp(limit, 1, MAX_LIMIT, "limit")
    name = text(name, "name", required=False, limit=256)
    conds = [f"name:{pattern(name)}"] if name else []
    rows = client.get(ctx, "policy", [("q", c) for c in conds] + [("sort", "name ASC"), ("limit", str(limit))])
    if not isinstance(rows, list):
        raise RwError("internal", "App Control's policy answer is not a list")
    items = [compact(p) for p in rows if isinstance(p, dict)]
    total = len(items) if len(items) < limit else client.count(ctx, "policy", conds)
    return {"query": conds, "total": total, "omitted": max(total - len(items), 0), "items": items}


def find_policy(ctx, policy):
    """A policy by id or exact name (case-insensitive)."""
    if is_id(policy):
        return client.get(ctx, f"policy/{client.segment(policy)}")
    rows = client.get(ctx, "policy", [("q", f"name:{escape(policy)}"), ("limit", "10")])
    found = [r for r in rows if isinstance(r, dict) and str(r.get("name", "")).lower() == policy.lower()] if isinstance(rows, list) else []
    if not found:
        raise RwError("not_found", f"no App Control policy is named {policy}")
    return found[0]


def get_policy(ctx, policy, include_disconnected=True):
    policy = text(policy, "policy", limit=256)
    doc = find_policy(ctx, policy)
    if not isinstance(doc, dict) or doc.get("id") is None:
        raise RwError("internal", f"App Control returned no policy for {policy}")
    out = compact(doc)
    if include_disconnected:
        rows = client.get(
            ctx,
            "computer",
            [
                ("q", f"policyId:{doc['id']}"),
                ("q", "connected:false"),
                ("q", "deleted:false"),
                ("sort", "lastPollDate DESC"),
                ("limit", str(MAX_DISCONNECTED)),
            ],
        )
        rows = [compact_computer(c) for c in rows if isinstance(c, dict)] if isinstance(rows, list) else []
        out["disconnected"] = [
            {k: c[k] for k in ("id", "name", "lastPollDate", "daysOffline", "ipAddress", "uninstalled")} for c in rows
        ]
    return out
