"""Bounded Slack Web API calls; credentials expand only inside curl, never in argv."""

import json
import os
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


def bind_message(message, ref):
    edited = message.get("edited") or {}
    if "edited" in message and (not edited.get("user") or not edited.get("ts")):
        raise RwError("permission_denied", "Slack edit has no verifiable initiating editor")
    version = edited.get("ts") or message.get("ts")
    actor = edited.get("user") or message.get("user")
    if (
        message.get("ts") != ref.get("ts")
        or version != ref.get("version")
        or actor != ref.get("actor")
    ):
        raise RwError(
            "permission_denied", "Slack message no longer matches the verified occurrence"
        )
    if message.get("thread_ts", message.get("ts")) != ref.get("thread_ts", ref.get("ts")):
        raise RwError("permission_denied", "Slack subject changed")
    return identifier(actor)


def envelope(message, team, channel, bot, actor=None, version=None):
    edited = message.get("edited") or {}
    if "edited" in message and (not edited.get("user") or not edited.get("ts")):
        raise RwError("permission_denied", "Slack edit has no verifiable initiating editor")
    ts = timestamp(message.get("ts"))
    root = timestamp(message.get("thread_ts", ts))
    actor = identifier(actor or (message.get("edited") or {}).get("user") or message.get("user"))
    version = timestamp(version or (message.get("edited") or {}).get("ts") or ts)
    text = message.get("text", "")
    if not isinstance(text, str) or len(text) > 40000:
        raise RwError("invalid_input", "Slack message text is invalid or exceeds 40000 characters")
    # Own replies can contain private account-link proofs; keep routing, never their body.
    is_self = message.get("user") == bot
    addressed = f"<@{bot}>" in text
    direct = channel.startswith("D")
    kind = "created" if (direct or addressed) and not message.get("edited") else "updated"
    payload = {
        "team": team,
        "channel": channel,
        "ts": ts,
        "thread_ts": root,
        "root_ts": root,
        "text": "" if is_self else text,
        "author": message.get("user", ""),
        "conversation_type": "im" if direct else "channel",
        "addressed_bot": addressed,
    }
    return {
        "version": version + ":" + ts,
        "kind": kind,
        "subject": {"type": "thread", "key": team + "/" + channel + "/" + root},
        "actor": {"authority": team, "id": actor},
        "self": is_self,
        "payload": payload,
    }


def refetch(ctx, ref):
    try:
        ref = json.loads(ref)
    except (TypeError, ValueError):
        raise RwError("invalid_input", "Slack reference must be a JSON object") from None
    if not isinstance(ref, dict):
        raise RwError("invalid_input", "Slack reference must be a JSON object")
    team, bot = principal(ctx)
    if ref.get("team") != team:
        raise RwError("permission_denied", "Slack authority does not match connection")
    channel = identifier(ref.get("channel"))
    ts = timestamp(ref.get("ts"))
    root = timestamp(ref.get("thread_ts", ts))
    if ref.get("action") in ("message_deleted", "deleted"):
        return []  # one deleted message never closes the thread subject
    reader_team, _ = principal(ctx, reader=True)
    if reader_team != team:
        raise RwError("permission_denied", "Slack reader belongs to a different workspace")
    # Restrict to the occurrence timestamp, including when the thread has more than one page.
    method = "conversations.replies" if root != ts else "conversations.history"
    body = {"channel": channel, "oldest": ts, "latest": ts, "inclusive": True, "limit": 15}
    if method.endswith("replies"):
        body["ts"] = root
    doc = call(ctx, method, body, reader=True)
    messages = [m for m in doc.get("messages", []) if m.get("ts") == ts]
    if len(messages) != 1:
        raise RwError(
            "not_found", "Slack occurrence is unavailable; do not substitute another message"
        )
    actor = bind_message(messages[0], ref)
    return [envelope(messages[0], team, channel, bot, actor, ref["version"])]


def poll(ctx, cursor, filter=None):
    team, bot = principal(ctx)
    reader_team, _ = principal(ctx, reader=True)
    if reader_team != team:
        raise RwError("permission_denied", "Slack reader belongs to a different workspace")
    cursor = dict(cursor or {})
    configured = list(ctx.settings.channels)
    allowed = (filter or {}).get("channel")
    if allowed:
        allowed = allowed if isinstance(allowed, list) else [allowed]
        configured = [c for c in configured if c in allowed]
    channels = sorted(identifier(c) for c in configured)
    if not channels:
        raise RwError("invalid_input", "Configure at least one Slack channel or DM ID")
    # Each scan is a bounded snapshot; vendor page tokens are retained until exhausted.
    queue = list(cursor.get("queue") or [{"channel": c} for c in channels])
    roots = dict(cursor.get("roots") or {})
    lower = str(cursor.get("watermark") or ctx.settings.start_at)
    upper = str(cursor.get("upper") or f"{ctx.now().timestamp():.6f}")
    events = []
    for _ in range(ctx.settings.max_pages):
        if not queue:
            break
        item = dict(queue.pop(0))
        channel = identifier(item["channel"])
        if channel not in channels:
            continue
        body = {
            "channel": channel,
            "oldest": lower,
            "latest": upper,
            "inclusive": True,
            "limit": 15,
        }
        if item.get("root"):
            body["ts"] = timestamp(item["root"])
        if item.get("cursor"):
            body["cursor"] = item["cursor"]
        doc = call(
            ctx,
            "conversations.replies" if item.get("root") else "conversations.history",
            body,
            reader=True,
        )
        for message in doc.get("messages", []):
            if message.get("subtype") in ("message_deleted", "channel_join", "channel_leave"):
                continue
            if not message.get("user"):
                continue
            events.append(envelope(message, team, channel, bot))
            if not item.get("root"):
                key = channel + ":" + timestamp(message.get("ts"))
                if key not in roots:
                    roots[key] = {"channel": channel, "root": message["ts"]}
                    queue.append(dict(roots[key]))
        if len(roots) > 200:
            raise RwError(
                "invalid_input", "Slack poll exceeds 200 tracked threads; use webhook delivery"
            )
        next_page = (doc.get("response_metadata") or {}).get("next_cursor", "")
        if doc.get("has_more") and not next_page:
            raise RwError(
                "internal", "Slack truncated the page without a resume token; cursor unchanged"
            )
        if next_page:
            item["cursor"] = next_page
            queue.insert(0, item)
    next_cursor = {"watermark": lower, "upper": upper, "queue": queue, "roots": roots}
    if not queue:
        next_cursor = {
            "watermark": upper,
            "queue": [{"channel": c} for c in channels] + list(roots.values()),
            "roots": roots,
        }
    return {"events": events, "nextCursor": next_cursor}
