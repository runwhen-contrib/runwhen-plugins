"""Materialize runner-held tokens without copying credentials to platform outputs."""

import json
import os
import sys
from pathlib import Path


def build(env):
    root = Path(env["RW_AUTH_REF_DIR"])

    def read(name, optional=False):
        path = root / name
        if optional and not path.exists():
            return ""
        value = path.read_text().removesuffix("\n").removesuffix("\r")
        if not value or any(c in value for c in "\r\n\x00"):
            raise ValueError("Token reference must contain a single nonempty line")
        return value

    identity = json.loads(env.get("RW_AUTH_INPUT_EVENT_IDENTITY", "{}"))
    import re

    if not isinstance(identity, dict) or any(
        not re.fullmatch(r"[A-Z][A-Z0-9]+", str(identity.get(k, "")))
        for k in ("authority", "botUserId")
    ):
        raise ValueError("Configure verified team and bot user IDs")
    token = read("botToken")
    reader = read("readToken", optional=True) or token
    return [
        ("SLACK_BOT_TOKEN", token),
        ("SLACK_READ_TOKEN", reader),
        ("SLACK_TEAM_ID", identity["authority"]),
        ("SLACK_BOT_USER_ID", identity["botUserId"]),
    ]


def main(env=None):
    env = os.environ if env is None else env
    try:
        pairs = build(env)
        Path(env["RW_AUTH_OUT_ENV"]).write_text("".join(f"{k}={v}\n" for k, v in pairs))
    except (KeyError, ValueError, OSError, UnicodeError):
        if env.get("RW_AUTH_OUT_ERROR"):
            Path(env["RW_AUTH_OUT_ERROR"]).write_text(
                json.dumps(
                    {
                        "code": "invalid_input",
                        "message": "Slack token reference invalid or unavailable",
                    }
                )
                + "\n"
            )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
