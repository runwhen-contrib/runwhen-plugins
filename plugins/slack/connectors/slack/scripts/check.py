from runwhen_capability.contracts import permission_hash
from runwhen_capability.rwerrors import RwError
from slack_api import principal


def main(ctx, rules):
    if (
        not isinstance(rules, list)
        or len(rules) > 100
        or any(not isinstance(r, dict) for r in rules)
    ):
        raise RwError("invalid_input", "Expected at most 100 permission rules")
    team, bot = principal(ctx)
    reader_team, _ = principal(ctx, reader=True)
    if team != reader_team:
        raise RwError("permission_denied", "Slack reader belongs to another workspace")
    return {
        "principal": {"authority": team, "botUserId": bot},
        "access": {
            "checkedAt": ctx.now().strftime("%Y-%m-%dT%H:%M:%SZ"),
            "rules": [
                {
                    "hash": permission_hash(rule),
                    "rule": rule,
                    "verdict": "unverified",
                    "evidence": "Authentication verified; grant this scope in the Slack app and verify source access separately",
                }
                for rule in rules
            ],
        },
    }
