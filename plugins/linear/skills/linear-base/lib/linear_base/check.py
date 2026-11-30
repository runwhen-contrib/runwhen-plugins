"""check: the viewer query and the verdicts built from it."""

from runwhen_capability.contracts import permission_hash

from .errors import RwError
from .graphql import query

MAX_RULES = 500
VIEWER_QUERY = "query { viewer { id name organization { id } } }"
WRITE_EVIDENCE = (
    "Linear reports no key scopes and this check never mutates, so write access is not verified"
)


def _entry(rule):
    try:
        return permission_hash(rule), rule
    except (ValueError, TypeError):
        plain = {str(k): str(v) for k, v in rule.items()}
        return permission_hash(plain), plain


def check(ctx, rules):
    if not isinstance(rules, list) or len(rules) > MAX_RULES:
        raise RwError("invalid_input", f"rules must be a list of at most {MAX_RULES} rules")
    if any(not isinstance(r, dict) or not r for r in rules):
        raise RwError("invalid_input", "every rule must be a non-empty object")
    rules = [dict(r) for r in rules]

    viewer = query(ctx, VIEWER_QUERY).get("viewer")
    if not isinstance(viewer, dict) or not viewer.get("id"):
        raise RwError("internal", "Linear returned no viewer for this key")
    who = f"{viewer.get('name') or 'the key owner'} ({viewer['id']})"

    out = []
    for rule in rules:
        digest, shown = _entry(rule)
        entry = {"hash": digest, "rule": shown}
        if shown == {"access": "read"}:
            entry.update(verdict="granted", evidence=f"the viewer query succeeded as {who}")
        elif shown == {"access": "write"}:
            entry.update(verdict="unverified", evidence=WRITE_EVIDENCE)
        else:
            entry.update(verdict="unverified", evidence="not evaluated: not a Linear permission")
        out.append(entry)

    access = {"checkedAt": ctx.now().strftime("%Y-%m-%dT%H:%M:%SZ"), "rules": out}
    org_id = (viewer.get("organization") or {}).get("id")
    if org_id:
        # The linear/workspace root's canonical key: the same whichever key reaches the workspace.
        access["root"] = {"canonicalKey": {"name": "organizationId", "value": org_id}}
    return {
        "access": access,
        "viewer": {"id": viewer["id"], "name": viewer.get("name") or ""},
    }
