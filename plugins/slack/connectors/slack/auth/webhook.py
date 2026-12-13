"""Materialize a Slack webhook URL only on the runner."""

import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit


def build(env):
    value = (Path(env["RW_AUTH_REF_DIR"]) / "webhookUrl").read_text().removesuffix("\n")
    url = urlsplit(value)
    if (
        any(c.isspace() or ord(c) < 32 for c in value)
        or url.scheme != "https"
        or url.netloc != "hooks.slack.com"
        or not re.fullmatch(r"/services/[A-Za-z0-9]+/[A-Za-z0-9]+/[A-Za-z0-9]+", url.path)
        or url.query
        or url.fragment
    ):
        raise ValueError("Invalid Slack incoming webhook reference")
    return [("SLACK_WEBHOOK_URL", value)]


def main(env=None):
    env = os.environ if env is None else env
    try:
        pairs = build(env)
        Path(env["RW_AUTH_OUT_ENV"]).write_text("".join(f"{key}={value}\n" for key, value in pairs))
    except (KeyError, ValueError, OSError, UnicodeError):
        if env.get("RW_AUTH_OUT_ERROR"):
            Path(env["RW_AUTH_OUT_ERROR"]).write_text(
                json.dumps(
                    {
                        "code": "invalid_input",
                        "message": "Slack webhook reference invalid or unavailable",
                    }
                )
                + "\n"
            )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
