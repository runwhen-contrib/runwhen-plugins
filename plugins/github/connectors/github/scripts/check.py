import os

from github_api import call, identifier
from runwhen_capability.contracts import permission_hash
from runwhen_capability.rwerrors import RwError

_PERMISSIONS = {"metadata", "issues", "pull_requests", "contents", "checks"}


def verdict(rule, permissions):
    if (
        set(rule) != {"permission", "access"}
        or not isinstance(rule.get("permission"), str)
        or rule.get("permission") not in _PERMISSIONS
        or rule.get("access") not in ("read", "write")
    ):
        return "denied"
    level = permissions.get(rule["permission"])
    allowed = ("read", "write", "admin") if rule["access"] == "read" else ("write", "admin")
    return "granted" if isinstance(level, str) and level in allowed else "denied"


def main(ctx, rules):
    if (
        not isinstance(rules, list)
        or len(rules) > 100
        or any(not isinstance(r, dict) for r in rules)
    ):
        raise RwError("invalid_input", "Expected at most 100 permission rules")
    if os.environ.get("GITHUB_INSTALLATION_STATUS") not in (None, "active"):
        raise RwError("permission_denied", "GitHub installation is suspended or unavailable")
    installation_id = identifier(os.environ.get("GITHUB_INSTALLATION_ID"))
    app_id = identifier(os.environ.get("GITHUB_APP_ID"))
    installation = call(ctx, "/app/installations/" + installation_id, app=True)
    if (
        str(installation.get("id")) != installation_id
        or str(installation.get("app_id")) != app_id
        or installation.get("suspended_at")
    ):
        raise RwError(
            "permission_denied", "GitHub installation is suspended or belongs to another App"
        )
    permissions = installation.get("permissions")
    permissions = permissions if isinstance(permissions, dict) else {}
    # Listing authenticates the installation token separately; it never proves a requested write grant.
    doc = call(ctx, "/installation/repositories?per_page=1")
    if not isinstance(doc.get("repositories"), list):
        raise RwError("permission_denied", "GitHub installation cannot list repositories")
    return {
        "principal": {
            "authority": identifier(os.environ.get("GITHUB_INSTALLATION_ID")),
            "botUserId": identifier(os.environ.get("GITHUB_BOT_USER_ID")),
        },
        "access": {
            "checkedAt": ctx.now().strftime("%Y-%m-%dT%H:%M:%SZ"),
            "rules": [
                {
                    "hash": permission_hash(rule),
                    "rule": rule,
                    "verdict": verdict(rule, permissions),
                    "evidence": "Authenticated App installation permissions were checked for the exact requested rule",
                }
                for rule in rules
            ],
        },
    }
