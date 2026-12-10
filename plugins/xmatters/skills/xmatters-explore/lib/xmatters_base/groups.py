"""xMatters groups, their members and who is on call.

https://help.xmatters.com/xmapi/#groups and https://help.xmatters.com/xmapi/#on-call
"""

from . import client
from .errors import RwError
from .util import choices, clamp, data_of, full_name, ref_name, split, text, when

GROUP_TYPES = ("ON_CALL", "BROADCAST", "DYNAMIC")
GROUP_STATUSES = ("ACTIVE", "INACTIVE")
MAX_LIST = 1000
MAX_ON_CALL_GROUPS = 30  # the API's limit per request


def _person(ref):
    out = {"targetName": ref_name(ref), "recipientType": str((ref or {}).get("recipientType") or "")}
    name = full_name(ref)
    if name:
        out["name"] = name
    return out


def compact(group):
    """A group as tasks and discovery return it."""
    site = group.get("site") if isinstance(group.get("site"), dict) else {}
    return {
        "id": str(group.get("id") or ""),
        "targetName": str(group.get("targetName") or ""),
        "groupType": str(group.get("groupType") or ""),
        "status": str(group.get("status") or ""),
        "description": str(group.get("description") or ""),
        "site": str(site.get("name") or site.get("id") or ""),
        "observedByAll": group.get("observedByAll"),
        "externallyOwned": group.get("externallyOwned"),
        "supervisors": [ref_name(s) for s in data_of(group.get("supervisors")) if ref_name(s)],
    }


def list_groups(ctx, search, group_type, status, limit):
    limit = clamp(limit, 1, MAX_LIST, "limit")
    params = {
        "search": text(search, "search", required=False, limit=200),
        "groupType": choices(group_type, GROUP_TYPES, "groupType")[:1],
        "status": choices(status, GROUP_STATUSES, "status")[:1],
        "embed": ["supervisors"],
        "sortBy": "NAME",
        "sortOrder": "ASCENDING",
        "offset": 0,
        "limit": limit,
    }
    if params["search"] and len(params["search"]) < 2:
        raise RwError("invalid_input", "search must have at least two characters")
    doc = client.get(ctx, "groups", params)
    rows = [compact(g) for g in doc.get("data") or [] if isinstance(g, dict)]
    total = doc.get("total") if isinstance(doc.get("total"), int) else len(rows)
    return {"total": total, "omitted": max(total - len(rows), 0), "items": rows[:limit]}


def _member(row):
    member = row.get("member") if isinstance(row.get("member"), dict) else {}
    out = _person(member)
    shifts = [ref_name(s) for s in data_of(row.get("shifts")) if ref_name(s)]
    if shifts:
        out["shifts"] = shifts
    return out


def get_group(ctx, group, max_members):
    """A group (by id or name) with its supervisors and members."""
    name = text(group, "group", limit=256)
    max_members = clamp(max_members, 1, MAX_LIST, "maxMembers")
    doc = client.get(ctx, f"groups/{client.segment(name)}", {"embed": ["supervisors"]})
    out = compact(doc)
    members = client.get(
        ctx,
        f"groups/{client.segment(out['id'] or name)}/members",
        {"embed": ["shifts"], "offset": 0, "limit": max_members},
    )
    rows = [_member(r) for r in members.get("data") or [] if isinstance(r, dict)]
    total = members.get("total") if isinstance(members.get("total"), int) else len(rows)
    out["members"] = {"total": total, "omitted": max(total - len(rows), 0), "items": rows}
    return out


def _shift_member(row):
    member = row.get("member") if isinstance(row.get("member"), dict) else {}
    out = _person(member)
    out["position"] = row.get("position")
    out["delay"] = row.get("delay")
    out["escalationType"] = str(row.get("escalationType") or "")
    replacements = data_of(row.get("replacements"))
    if replacements:
        out["replacedBy"] = [ref_name(r.get("replacement")) for r in replacements if isinstance(r.get("replacement"), dict)]
    return out


def on_call(ctx, groups, since, until, members_per_shift):
    """Who is on call for each group: now, or every shift in [since, until]."""
    names = split(groups)
    if not names:
        raise RwError("invalid_input", "groups is required: one or more group names or ids, comma-separated")
    if len(names) > MAX_ON_CALL_GROUPS:
        raise RwError("invalid_input", f"groups names at most {MAX_ON_CALL_GROUPS} groups")
    now = ctx.now()
    start, end = when(since, "since", now), when(until, "until", now)
    if bool(start) != bool(end):
        raise RwError("invalid_input", "since and until go together: give both, or neither for who is on call now")
    params = {
        "groups": names,
        "from": start,
        "to": end,
        "membersPerShift": clamp(members_per_shift, 1, 100, "membersPerShift"),
    }
    found, total, more = client.pages(ctx, "on-call", params, MAX_LIST, page_size=100)
    rows = []
    for row in found:
        if not isinstance(row, dict):
            continue
        members = row.get("members") if isinstance(row.get("members"), dict) else {}
        listed = [_shift_member(m) for m in data_of(members)]
        rows.append(
            {
                "group": ref_name(row.get("group")),
                "shift": ref_name(row.get("shift")),
                "start": row.get("start"),
                "end": row.get("end"),
                "members": listed,
                "membersOmitted": max((members.get("total") or len(listed)) - len(listed), 0)
                if isinstance(members.get("total"), int)
                else 0,
            }
        )
    return {"total": total, "omitted": max(total - len(rows), 0) if more else 0, "items": rows}
