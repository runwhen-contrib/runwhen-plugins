import os

from github_api import call, identifier
from runwhen_capability.contracts import permission_hash
from runwhen_capability.rwerrors import RwError


def main(ctx, rules):
    if (
        not isinstance(rules, list)
        or len(rules) > 100
        or any(not isinstance(r, dict) for r in rules)
    ):
        raise RwError("invalid_input", "Expected at most 100 permission rules")
    if os.environ.get("GITHUB_INSTALLATION_STATUS") not in (None, "active"):
        raise RwError("permission_denied", "GitHub installation is suspended or unavailable")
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
                    "verdict": "unverified",
                    "evidence": "Installation authentication verified; grant each App permission and test selected repository access separately",
                }
                for rule in rules
            ],
        },
    }
