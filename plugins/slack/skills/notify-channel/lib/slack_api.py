"""Bounded Slack Web API calls; credentials expand only inside curl, never in argv."""

import json
import re
import subprocess
from urllib.parse import urlencode

from runwhen_capability.rwerrors import RwError

ID = re.compile(r"^[A-Z][A-Z0-9]+$")
TS = re.compile(r"^[0-9]+\.[0-9]{6}$")


def identifier(value):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise RwError("invalid_input", "Invalid Slack identifier")
    return value


def timestamp(value):
    if not isinstance(value, str) or not TS.fullmatch(value):
        raise RwError("invalid_input", "Invalid Slack timestamp")
    return value


def argv(method, body, reader=False):
    token = "SLACK_READ_TOKEN" if reader else "SLACK_BOT_TOKEN"
    args = ["curl", "-s", "--max-time", "20"]
    url = "https://slack.com/api/" + method
    if method in ("auth.test", "conversations.history", "conversations.replies"):
        # Read methods accept form/query parameters, including lowercase booleans.
        query = urlencode(
            {k: str(v).lower() if isinstance(v, bool) else v for k, v in body.items()}
        )
        args += [url + ("?" + query if query else "")]
    else:
        args += [
            "-X",
            "POST",
            url,
            "-H",
            "Content-Type: application/json",
            "--variable",
            "%SLACK_REQUEST",
            "--expand-data",
            "{{SLACK_REQUEST}}",
        ]
    return args + [
        "--variable",
        "%" + token,
        "--expand-header",
        "Authorization: Bearer {{" + token + ":trim}}",
        "-w",
        "\n%{http_code}",
    ]


def call(ctx, method, body=None, reader=False, write=False):
    try:
        result = ctx.run(
            argv(method, body or {}, reader),
            timeout=25,
            check=False,
            env={"SLACK_REQUEST": json.dumps(body or {}, separators=(",", ":"), sort_keys=True)},
        )
    except (subprocess.TimeoutExpired, OSError):
        raise RwError(
            "internal" if write else "unreachable",
            "Slack write outcome ambiguous; reconcile before retry"
            if write
            else "Slack API unavailable",
        ) from None
    if result.returncode:
        if result.returncode == 2:
            raise RwError("permission_denied", "Slack credential is missing")
        raise RwError(
            "internal" if write else "unreachable",
            "Slack write outcome ambiguous; reconcile before retry"
            if write
            else "Slack API unavailable",
        )
    raw, _, status = result.stdout.rstrip().rpartition("\n")
    if status == "429":
        raise RwError(
            "rate_limited", "Slack rate limited; defer to a later run without advancing the cursor"
        )
    if status in ("401", "403"):
        raise RwError("permission_denied", "Slack API denied access")
    if not status.startswith("2"):
        raise RwError(
            "internal" if write else "unreachable",
            "Slack write outcome ambiguous; reconcile before retry"
            if write
            else "Slack API request failed",
        )
    try:
        doc = json.loads(raw)
    except ValueError:
        raise RwError("internal", "Slack response invalid; reconcile writes before retry") from None
    if not isinstance(doc, dict) or not doc.get("ok"):
        error = (
            doc.get("error", "invalid_response") if isinstance(doc, dict) else "invalid_response"
        )
        if error == "already_reacted" and method == "reactions.add":
            return {"ok": True}
        code = (
            "permission_denied"
            if error
            in ("missing_scope", "not_authed", "invalid_auth", "token_revoked", "not_in_channel")
            else "not_found"
            if error in ("message_not_found", "channel_not_found", "thread_not_found")
            else "rate_limited"
            if error == "ratelimited"
            else "internal"
            if error in ("internal_error", "fatal_error", "request_timeout", "service_unavailable")
            else "invalid_input"
        )
        # Never copy vendor bodies or arbitrary error strings into diagnostics.
        raise RwError(code, "Slack rejected the API request")
    return doc


def notify(ctx, channel, text):
    channel = identifier(channel)
    if not isinstance(text, str) or not text.strip() or len(text) > 40000:
        raise RwError("invalid_input", "Slack notice must contain 1–40000 characters")
    try:
        doc = call(
            ctx,
            "chat.postMessage",
            {
                "channel": channel,
                "text": text,
                "unfurl_links": False,
                "unfurl_media": False,
            },
            write=True,
        )
        if doc.get("channel") != channel or doc.get("warning") == "message_truncated":
            raise RwError("internal", "Slack write identity differs")
        try:
            ts = timestamp(doc.get("ts"))
        except RwError:
            raise RwError("internal", "Slack accepted the write without a valid receipt") from None
    except RwError as error:
        if error.code in ("internal", "rate_limited", "unreachable"):
            raise RwError(
                "internal",
                "Message may have been posted; check the channel before seeking a new approval",
            ) from None
        raise
    return {
        "objects": [
            {
                "kind": "slack/message",
                "id": channel + ":" + ts,
                "title": "Slack reply",
                "action": "created",
            }
        ]
    }
