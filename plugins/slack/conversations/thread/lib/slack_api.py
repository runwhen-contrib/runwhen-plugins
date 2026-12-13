"""Bounded Slack Web API calls; credentials expand only inside curl, never in argv."""

import json
import os
import re
import subprocess
from datetime import UTC, datetime, timedelta
from decimal import Decimal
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


# Keep every vendor read bounded. If the bound hides a possible earlier write,
# refuse to create another message rather than treating an incomplete scan as absence.
MAX_PAGES = 20
MAX_CHUNKS = 64
CHUNK = 3500


def operation(value, part):
    import uuid

    if not isinstance(value, str) or not value.strip() or len(value) > 1024:
        raise RwError("invalid_input", "A stable operationId is required")
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "slack/thread/" + value + "/" + part))


def chunks(value):
    if not isinstance(value, str) or not value.strip() or len(value) > CHUNK * MAX_CHUNKS:
        raise RwError("invalid_input", "Slack report must contain 1–224000 characters")
    return [value[i : i + CHUNK] for i in range(0, len(value), CHUNK)]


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


def message_page(ctx, method, body):
    doc = call(ctx, method, body, reader=True)
    page = doc.get("messages")
    if not isinstance(page, list) or any(not isinstance(m, dict) for m in page):
        raise RwError("internal", "Slack returned invalid message history")
    root = body.get("ts")
    if root and any(m.get("thread_ts", m.get("ts")) != root for m in page):
        raise RwError("permission_denied", "Slack history crossed the source thread")
    return doc, page


def messages(ctx, channel, root="", oldest=None):
    method = "conversations.replies" if root else "conversations.history"
    body = {"channel": channel, "limit": 15, "include_all_metadata": True}
    if root:
        body["ts"] = root
    if oldest is not None:
        body["oldest"] = oldest
    for _ in range(MAX_PAGES):
        doc, page = message_page(ctx, method, body)
        yield from page
        cursor = (doc.get("response_metadata") or {}).get("next_cursor", "")
        if not doc.get("has_more") and not cursor:
            return
        if not isinstance(cursor, str) or not cursor:
            break
        body["cursor"] = cursor
    raise RwError(
        "internal",
        "Slack reconciliation bound reached; message may already be there; inspect before retry",
    )


def thread_message(ctx, channel, root, ts):
    body = {"channel": channel, "limit": 1, "include_all_metadata": True, "ts": root}
    if ts != root:
        body.update(oldest=ts, latest=ts, inclusive=True)
    _, page = message_page(ctx, "conversations.replies", body)
    found = [m for m in page if m.get("ts") == ts]
    if len(found) != 1:
        raise RwError("permission_denied", "Slack source message could not be verified")
    return found[0]


def ledger(channel, timestamps, action="created"):
    return {
        "objects": [
            {
                "kind": "slack/message",
                "id": object_id(channel, ts),
                "title": "Slack reply",
                "action": action,
            }
            for ts in timestamps
        ]
    }


def payload_identity(message, destination):
    import hashlib

    raw = json.dumps(
        {"message": message, "destination": destination}, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def delivery_metadata(client_id, payload_digest):
    # Only digests and the derived UUID are exposed to workspace metadata readers.
    return {
        "event_type": "runwhen_delivery",
        "event_payload": {"operation_id": client_id, "payload_digest": payload_digest},
    }


def send(ctx, team, bot, channel, text, root, operation_id, part, payload_digest, oldest):
    client_id = operation(operation_id, part)
    metadata = delivery_metadata(client_id, payload_digest)
    for prior in messages(ctx, channel, root, oldest):
        prior_metadata = prior.get("metadata") or {}
        payload = prior_metadata.get("event_payload") if isinstance(prior_metadata, dict) else None
        if (
            prior.get("user") != bot
            or not isinstance(payload, dict)
            or payload.get("operation_id") != client_id
        ):
            continue
        if prior_metadata != metadata or (root and prior.get("thread_ts") != root):
            raise RwError(
                "permission_denied", "Slack operation identity conflicts with the requested write"
            )
        return timestamp(prior.get("ts"))
    body = {
        "channel": channel,
        "text": text,
        "unfurl_links": False,
        "unfurl_media": False,
        "client_msg_id": client_id,
        "metadata": metadata,
    }
    if root:
        body["thread_ts"] = root
    doc = call(ctx, "chat.postMessage", body, write=True)
    if doc.get("channel") != channel:
        raise RwError("internal", "Slack write returned a different channel; inspect before retry")
    if doc.get("warning") == "message_truncated":
        raise RwError("internal", "Slack truncated a write; inspect before retry")
    return timestamp(doc.get("ts"))


def authenticated(ctx):
    team, bot = principal(ctx)
    reader_team, _ = principal(ctx, reader=True)
    if reader_team != team:
        raise RwError("permission_denied", "Slack reader belongs to another workspace")
    return team, bot


def source(ctx, subject, state):
    if (
        not isinstance(subject, dict)
        or subject.get("type") != "thread"
        or not isinstance(state, dict)
    ):
        raise RwError("invalid_input", "An authoritative thread subject and state are required")
    try:
        team, channel, root = subject["key"].split("/")
    except (KeyError, AttributeError, ValueError):
        raise RwError("invalid_input", "Invalid Slack thread key") from None
    identifier(team)
    identifier(channel)
    timestamp(root)
    actual_team, bot = authenticated(ctx)
    if team != actual_team or any(
        k in state and state[k] != v
        for k, v in {"team": team, "channel": channel, "root_ts": root}.items()
    ):
        raise RwError(
            "permission_denied", "Slack thread state differs from the authoritative subject"
        )
    root_message = thread_message(ctx, channel, root, root)
    return team, bot, channel, root, [root_message]


def open_thread(ctx, target, message, operation_id, operation_started_at):
    oldest = search_start(operation_started_at)
    if not isinstance(target, dict) or set(target) != {"channel"}:
        raise RwError("invalid_input", "Slack API delivery requires a channel target")
    channel = identifier(target["channel"])
    parts = chunks(message.get("text"))
    summary = message.get("summary")
    if summary:
        # The supplied summary stays intact; no text is extracted to invent one.
        chunks(summary)
        parts = [summary] + parts
    operation(operation_id, "root")
    team, bot = authenticated(ctx)
    digest = payload_identity(message, target)
    root = send(ctx, team, bot, channel, parts[0], "", operation_id, "root", digest, oldest)
    timestamps = [root]
    for i, text in enumerate(parts[1:]):
        timestamps.append(
            send(ctx, team, bot, channel, text, root, operation_id, f"body/{i}", digest, oldest)
        )
    return {
        "team": team,
        "channel": channel,
        "root_ts": root,
        "state": {"team": team, "channel": channel, "root_ts": root},
        **ledger(channel, timestamps),
    }


def post_thread(ctx, subject, state, message, operation_id, operation_started_at):
    oldest = search_start(operation_started_at)
    parts = chunks(message.get("text"))
    operation(operation_id, "post/0")
    team, bot, channel, root, _ = source(ctx, subject, state)
    digest = payload_identity(message, subject)
    timestamps = [
        send(ctx, team, bot, channel, text, root, operation_id, f"post/{i}", digest, oldest)
        for i, text in enumerate(parts)
    ]
    return ledger(channel, timestamps)


def update_thread(ctx, subject, state, message, operation_id, operation_started_at):
    oldest = search_start(operation_started_at)
    parts = chunks(message.get("text"))
    operation(operation_id, "update")
    team, bot, channel, root, _ = source(ctx, subject, state)
    ts = timestamp(message.get("messageId"))
    existing = [thread_message(ctx, channel, root, ts)]
    if (
        len(existing) != 1
        or existing[0].get("user") != bot
        or existing[0].get("thread_ts", root) != root
    ):
        raise RwError(
            "permission_denied", "Only a verified bot message in the source thread may be updated"
        )
    digest = payload_identity(message, subject)
    metadata = delivery_metadata(operation(operation_id, "update"), digest)
    prior_metadata = existing[0].get("metadata") or {}
    if not isinstance(prior_metadata, dict) or not isinstance(
        prior_metadata.get("event_payload", {}), dict
    ):
        raise RwError("internal", "Slack returned invalid delivery metadata")
    prior_operation = (prior_metadata.get("event_payload") or {}).get("operation_id")
    if prior_operation == metadata["event_payload"]["operation_id"] and prior_metadata != metadata:
        raise RwError(
            "permission_denied", "Slack operation identity conflicts with the requested update"
        )
    if prior_metadata != metadata:
        doc = call(
            ctx,
            "chat.update",
            {"channel": channel, "ts": ts, "text": parts[0], "metadata": metadata},
            write=True,
        )
        if doc.get("channel") != channel or doc.get("ts") != ts:
            raise RwError("internal", "Slack update identity differs; inspect before retry")
    timestamps = [ts]
    for i, text in enumerate(parts[1:]):
        timestamps.append(
            send(ctx, team, bot, channel, text, root, operation_id, f"update/{i}", digest, oldest)
        )
    return ledger(channel, timestamps, "updated")


def ack(ctx, subject, state, operation_id, message_id, name="eyes"):
    operation(operation_id, "ack")
    _, _, channel, root, _ = source(ctx, subject, state)
    ts = timestamp(message_id)
    thread_message(ctx, channel, root, ts)
    if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9_+-]{1,100}", name):
        raise RwError("invalid_input", "Invalid Slack emoji name")
    call(ctx, "reactions.add", {"channel": channel, "timestamp": ts, "name": name}, write=True)
    return ledger(channel, [ts], "updated")


def working(ctx, event):
    import uuid

    if (
        not isinstance(event, dict)
        or not isinstance(event.get("payload"), dict)
        or not isinstance(event.get("actor"), dict)
    ):
        raise RwError("invalid_input", "Working status requires the admitted source event")
    try:
        event_id = str(uuid.UUID(event["id"]))
    except (KeyError, ValueError, TypeError, AttributeError):
        raise RwError(
            "invalid_input", "Working status requires a durable admitted event ID"
        ) from None
    payload, actor = event["payload"], event["actor"]
    team = identifier(payload.get("team"))
    channel = identifier(payload.get("channel"))
    root = timestamp(payload.get("root_ts"))
    timestamp(payload.get("ts"))
    actor_id = identifier(actor.get("id"))
    subject = {"type": "thread", "key": team + "/" + channel + "/" + root}
    actual_team, bot = authenticated(ctx)
    if (
        event.get("self") is not False
        or actor.get("authority") != team
        or team != actual_team
        or actor_id == bot
        or payload.get("thread_ts") != root
        or event.get("subject") != subject
    ):
        raise RwError(
            "permission_denied", "Working status event does not authorize this source thread"
        )
    state = {"team": team, "channel": channel, "root_ts": root}
    operation_id = str(
        uuid.uuid5(uuid.NAMESPACE_URL, "slack/working-status/" + event_id + "/" + subject["key"])
    )
    seconds, micros = payload["ts"].split(".")
    started = datetime.fromtimestamp(int(seconds), UTC).replace(microsecond=int(micros))
    return post_thread(
        ctx,
        subject,
        state,
        {"text": "Working…", "kind": "progress"},
        operation_id,
        started.isoformat().replace("+00:00", "Z"),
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


def open_webhook(ctx, target, message, operation_id, operation_started_at):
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
