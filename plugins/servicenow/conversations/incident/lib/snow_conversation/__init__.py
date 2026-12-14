"""Harness-owned, instance-bound incident journal delivery."""

import os
import re
from urllib.parse import urlsplit

from runwhen_capability import RwError

from . import writes

SUBJECT = "incident"


def authority(ctx):
    value = os.environ.get("SNOW_INSTANCE_URL") or getattr(ctx.settings, "instance", "")
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except (ValueError, AttributeError):
        raise RwError("invalid_input", "Configure a canonical HTTPS ServiceNow instance") from None
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or port
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
        or not re.fullmatch(r"[A-Za-z0-9.-]+", parsed.hostname)
    ):
        raise RwError("invalid_input", "Configure a canonical HTTPS ServiceNow instance")
    return parsed.hostname.lower()


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{32}", value):
        raise RwError("invalid_input", "Use an immutable incident sys_id")
    return value


def append(ctx, id, text, operation):
    return writes.add_work_note(ctx, id, text, operation)


def deliver(ctx, id, message, operation_id):
    if not isinstance(operation_id, str) or not operation_id or len(operation_id) > 512:
        raise RwError("invalid_input", "A bounded stable operationId is required")
    if not isinstance(message, dict) or message.get("kind") not in ("progress", "final"):
        raise RwError("invalid_input", "A progress or final message is required")
    objects = append(ctx, id, message.get("text"), operation_id)
    return {
        "keyFields": {"instance": authority(ctx), "sys_id": id},
        "state": {"sys_id": id},
        "objects": objects,
    }


def open_conversation(ctx, target, message, operation_id):
    authority(ctx)  # refuse invalid authority before any vendor write
    return deliver(ctx, identifier(target.get("sys_id")), message, operation_id)


def post_conversation(ctx, subject, state, message, operation_id):
    host = authority(ctx)
    key = subject.get("key")
    if not isinstance(key, str) or not key.startswith(host + "/"):
        raise RwError("permission_denied", "Conversation subject differs from this connection")
    id = identifier(key[len(host) + 1 :])
    if subject.get("type") != SUBJECT or ("sys_id" in state and state["sys_id"] != id):
        raise RwError(
            "permission_denied", "Conversation subject differs from this connection and state"
        )
    return deliver(ctx, id, message, operation_id)
