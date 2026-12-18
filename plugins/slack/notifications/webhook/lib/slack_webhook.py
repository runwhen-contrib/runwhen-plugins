"""One-way Slack incoming webhook delivery."""

import json
import re
import subprocess
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from urllib.parse import urlsplit

from runwhen_capability.rwerrors import RwError


def operation(value, part):
    import uuid

    if not isinstance(value, str) or not value.strip() or len(value) > 1024:
        raise RwError("invalid_input", "A stable operationId is required")
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "slack/thread/" + value + "/" + part))


def search_start(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?Z", value
    ):
        raise RwError("invalid_input", "A UTC operationStartedAt ending in Z is required")
    try:
        started = datetime.fromisoformat(value) - timedelta(minutes=5)
        delta = started - datetime(1970, 1, 1, tzinfo=UTC)
    except (ValueError, OverflowError):
        raise RwError("invalid_input", "Invalid operationStartedAt") from None
    return format(
        Decimal(delta.days * 86400 + delta.seconds) + Decimal(delta.microseconds) / 1000000, ".6f"
    )


def webhook_argv():
    return [
        "curl",
        "-s",
        "--max-time",
        "20",
        "-X",
        "POST",
        "--variable",
        "%SLACK_WEBHOOK_URL",
        "--expand-url",
        "{{SLACK_WEBHOOK_URL:trim}}",
        "-H",
        "Content-Type: application/json",
        "--variable",
        "%SLACK_REQUEST",
        "--expand-data",
        "{{SLACK_REQUEST}}",
        "-w",
        "\n%{http_code}",
    ]


def send_webhook(ctx, target, message, operation_id, operation_started_at):
    search_start(operation_started_at)
    if target != {}:
        raise RwError("invalid_input", "Webhook delivery has no channel target")
    operation(operation_id, "webhook")
    text = message.get("summary") or message.get("text")
    link = (message.get("links") or {}).get("continue")
    if link:
        url = urlsplit(link)
        if (
            url.scheme != "https"
            or not url.hostname
            or url.username
            or len(link) > 2048
            or any(c in link for c in "<>\r\n")
        ):
            raise RwError("invalid_input", "Continue link must be an HTTPS URL")
        text += "\nContinue in RunWhen: " + link
    # A webhook has no key, message identifier or read credential. Keep one write:
    # partial multi-message writes could not be safely reconciled on a later run.
    if not isinstance(text, str) or not text.strip() or len(text) > 40000:
        raise RwError("invalid_input", "Webhook text exceeds Slack's limit; supply a summary")
    try:
        result = ctx.run(
            webhook_argv(),
            timeout=25,
            check=False,
            env={
                "SLACK_REQUEST": json.dumps(
                    {"text": text, "unfurl_links": False, "unfurl_media": False},
                    separators=(",", ":"),
                    sort_keys=True,
                )
            },
        )
    except (subprocess.TimeoutExpired, OSError):
        raise RwError(
            "internal", "Webhook delivery outcome ambiguous; inspect before manual retry"
        ) from None
    raw, _, status = result.stdout.rstrip().rpartition("\n")
    if result.returncode or status.startswith("5") or not status.isdigit():
        raise RwError("internal", "Webhook delivery outcome ambiguous; inspect before manual retry")
    if status == "429":
        raise RwError("rate_limited", "Slack webhook rate limited")
    if status in ("401", "403"):
        raise RwError("permission_denied", "Slack webhook denied access")
    if status in ("404", "410"):
        raise RwError("not_found", "Slack webhook is unavailable")
    if not status.startswith("2"):
        raise RwError("invalid_input", "Slack rejected webhook delivery")
    if raw.strip() != "ok":
        raise RwError("internal", "Webhook delivery outcome ambiguous; inspect before manual retry")
    return {"objects": []}
