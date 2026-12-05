"""Bounded Slack Web API calls; credentials expand only inside curl, never in argv."""

import json
import os
import re
import subprocess
from urllib.parse import urlencode, urlsplit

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
    args = ["curl", "-sS", "--max-time", "20"]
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
            "--data",
            json.dumps(body, separators=(",", ":"), sort_keys=True),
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
        result = ctx.run(argv(method, body or {}, reader), timeout=25, check=False)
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
            else "invalid_input"
        )
        # Never copy vendor bodies or arbitrary error strings into diagnostics.
        raise RwError(code, "Slack rejected the API request")
    return doc


def principal(ctx, reader=False):
    doc = call(ctx, "auth.test", reader=reader)
    team, user = identifier(doc.get("team_id")), identifier(doc.get("user_id"))
    expected_team, expected_bot = (
        os.environ.get("SLACK_TEAM_ID"),
        os.environ.get("SLACK_BOT_USER_ID"),
    )
    if (expected_team and team != expected_team) or (
        expected_bot and not reader and user != expected_bot
    ):
        raise RwError(
            "permission_denied",
            "Slack authenticated identity differs from eventIdentity configuration",
        )
    return team, user


def text_value(text):
    if not isinstance(text, str) or not text.strip() or len(text) > 40000:
        raise RwError("invalid_input", "Text must contain 1–40000 characters")
    return text


def object_id(channel, ts):
    return identifier(channel) + ":" + timestamp(ts)


def parse_object(id):
    try:
        channel, ts = id.split(":")
    except (AttributeError, ValueError):
        raise RwError(
            "invalid_input", "Use the Slack message object ID from the run ledger"
        ) from None
    return identifier(channel), timestamp(ts)


def post(ctx, channel, text, thread_ts="", operation_id=""):
    body = {
        "channel": identifier(channel),
        "text": text_value(text),
        "unfurl_links": False,
        "unfurl_media": False,
    }
    if thread_ts:
        body["thread_ts"] = timestamp(thread_ts)
    if operation_id:
        import uuid

        try:
            body["client_msg_id"] = str(uuid.UUID(operation_id))
        except ValueError:
            raise RwError("invalid_input", "operation_id must be a UUID") from None
    doc = call(ctx, "chat.postMessage", body, write=True)
    return {
        "objects": [
            {
                "kind": "slack/message",
                "id": object_id(doc.get("channel"), doc.get("ts")),
                "title": "Slack reply",
                "action": "created",
            }
        ]
    }


def update(ctx, id, text):
    channel, ts = parse_object(id)
    call(ctx, "chat.update", {"channel": channel, "ts": ts, "text": text_value(text)}, write=True)
    return {
        "objects": [
            {"kind": "slack/message", "id": id, "title": "Slack reply", "action": "updated"}
        ]
    }


def react(ctx, id, name):
    channel, ts = parse_object(id)
    if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9_+-]{1,100}", name):
        raise RwError("invalid_input", "Invalid Slack emoji name")
    call(ctx, "reactions.add", {"channel": channel, "timestamp": ts, "name": name}, write=True)
    return {
        "objects": [
            {"kind": "slack/message", "id": id, "title": "Slack reaction", "action": "updated"}
        ]
    }


def account_link(ctx, actor_id, sign_in_url):
    actor_id = identifier(actor_id)
    url = urlsplit(sign_in_url)
    if (
        url.scheme != "https"
        or not url.hostname
        or url.username
        or any(c in sign_in_url for c in "<>\r\n")
    ):
        raise RwError("invalid_input", "Account link must be an HTTPS sign-in URL")
    channel = (
        call(ctx, "conversations.open", {"users": actor_id}, write=True)
        .get("channel", {})
        .get("id")
    )
    return post(ctx, channel, "Link your RunWhen account to continue: " + sign_in_url)


def working_status(ctx, event):
    if not isinstance(event, dict) or not isinstance(event.get("payload"), dict):
        raise RwError("invalid_input", "Working status requires the admitted source event")
    payload = event["payload"]
    actor = event.get("actor") or {}
    team, _ = principal(ctx)
    if (
        payload.get("team") != team
        or actor.get("authority") != team
        or not actor.get("id")
        or event.get("self")
    ):
        raise RwError(
            "permission_denied", "Working status requires an admitted human in this Slack workspace"
        )
    return post(
        ctx,
        identifier(payload.get("channel")),
        "Working…",
        timestamp(payload.get("thread_ts") or payload.get("ts")),
    )
