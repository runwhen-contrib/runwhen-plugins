"""`incident.work_note` reads only incident `work_notes`, never customer-visible
`comments`. Each occurrence is identified by journal creation timestamp and sys_id.
The incident's current state and assignment group are joined at read time. Its
record updater does not establish the journal actor or classify an echo.

The opaque cursor stores a completed watermark and, while a bounded scan is in
progress, its frozen lower/upper timestamps and last
`(sys_created_on, sys_id)` position. Every page is ordered by that tuple.
`X-Total-Count` is required: ServiceNow applies its page limit before ACL filtering,
so a short visible page does not prove exhaustion. Every subsequent query uses a
strict tuple keyset, never an advancing offset. An empty page with positive count
fails closed: ACLs must cover the complete intended journal scope. Denied/missing joined
records or actor fields fail the task without returning an advancing cursor.

After completing a scan, the next scan includes the configured overlap, including
its boundary. Late visibility is recovered only while a record remains inside that
window; visibility delayed longer than it is not guaranteed. Provision journal
read ACLs for the complete intended incident scope, and measure actual latency
before choosing the overlap. New subscriptions start at the current runner time;
their first subsequent scan includes the overlap.

The platform must commit the entire event batch and `nextCursor` atomically, and
deduplicate repeated versions across overlapping scans. If commit fails, reuse the
previous committed cursor. The recorded `failed-cursor-commit-retry` fixture and
unit test verify deterministic plugin replay from that unchanged cursor. They do
not simulate a database transaction rollback. This read-only task never appends a
note; replay cannot itself perform a write.

Journal `sys_created_by` is resolved by exact `sys_user.user_name` lookup to a
unique immutable sys_id. Missing or ambiguous results fail closed. Bot echoes
require both the configured immutable `botUserId` and a valid reserved
`add-work-note` correlation suffix whose text digest matches. An unmarked human
note remains human even when a shared connector account authored it. The suffix
is a correlation convention, not an authentication mechanism. Source credentials
and ACLs establish the actor; platform account links and admission establish their
RunWhen authority.
"""

import hashlib
import json
import os
import re
import subprocess
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode, urlsplit

from runwhen_capability import RwError

JOURNAL_FIELDS = "sys_id,name,element,element_id,value,sys_created_on,sys_created_by"
INCIDENT_FIELDS = "sys_id,number,short_description,state,assignment_group,priority,category"
SYS_ID = re.compile(r"[0-9a-f]{32}\Z")
MARKER = re.compile(r"\n\n\[runwhen-work-note:([0-9a-f]{64}):([0-9a-f]{64})\]\Z")


def fail(message, code="invalid_input"):
    raise RwError(code, message)


def stamp(value):
    return value.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S")


def moment(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", value):
        fail("Invalid journal timestamp")
    try:
        return datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)
    except ValueError:
        fail("Invalid journal timestamp")


def identifier(value):
    if not isinstance(value, str) or not SYS_ID.fullmatch(value):
        fail("Missing or invalid immutable ServiceNow ID", "permission_denied")
    return value


def field(row, key):
    if not isinstance(row, dict) or key not in row:
        fail("Required source field unavailable: " + key, "permission_denied")
    result = row[key]
    if isinstance(result, dict):
        result = result.get("value")
    if not isinstance(result, str):
        fail("Required source field unavailable: " + key, "permission_denied")
    return result


def shown(row, key):
    raw = field(row, key)
    item = row[key]
    return item.get("display_value", raw) if isinstance(item, dict) else raw


def authority(instance):
    try:
        parsed = urlsplit(instance.strip())
        port = parsed.port
    except (ValueError, AttributeError):
        fail("Invalid ServiceNow instance URL")
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or parsed.path not in ("", "/")
        or port
    ):
        fail("Set a canonical HTTPS ServiceNow instance URL without path or credentials")
    if not re.fullmatch(r"[A-Za-z0-9.-]+", parsed.hostname):
        fail("Invalid instance host")
    return parsed.hostname.lower()


def encode_cursor(state):
    return json.dumps(state, sort_keys=True, separators=(",", ":"))


def decode_cursor(raw):
    try:
        state = json.loads(raw)
    except (TypeError, ValueError):
        fail("Invalid journal cursor")
    if not isinstance(state, dict) or set(state) not in ({"watermark"}, {"watermark", "scan"}):
        fail("Invalid journal cursor")
    moment(state["watermark"])
    if "scan" in state:
        scan = state["scan"]
        if not isinstance(scan, dict) or set(scan) != {"lower", "upper", "last"}:
            fail("Invalid journal scan")
        if moment(scan["lower"]) > moment(scan["upper"]):
            fail("Invalid journal scan bounds")
        if not isinstance(scan["last"], list) or len(scan["last"]) not in (0, 2):
            fail("Invalid journal position")
        if scan["last"]:
            moment(scan["last"][0])
            identifier(scan["last"][1])
    return state


def rows(ctx, table, query, fields, limit=100, offset=0):
    params = {
        "sysparm_display_value": "all",
        "sysparm_limit": str(limit),
        "sysparm_offset": str(offset),
        "sysparm_query": query,
        "sysparm_fields": fields,
    }
    argv = [
        "curl",
        "-sS",
        "--include",
        "--max-time",
        "30",
        "--variable",
        "%SNOW_INSTANCE_URL",
        "--variable",
        "%SNOW_AUTH",
        "--expand-url",
        "{{SNOW_INSTANCE_URL:trim}}/api/now/table/" + table + "?" + urlencode(params),
        "-H",
        "Accept: application/json",
        "--expand-header",
        "Authorization: {{SNOW_AUTH:trim}}",
        "-w",
        "\n%{http_code}",
    ]
    try:
        result = ctx.run(argv, timeout=35, check=False)
    except subprocess.TimeoutExpired:
        fail("ServiceNow journal request timed out", "timeout")
    except FileNotFoundError:
        fail("curl is not installed", "dependency")
    if result.returncode:
        code = {28: "timeout", 127: "dependency"}.get(result.returncode, "unreachable")
        if result.returncode == 2 and "variable" in (result.stderr or "").lower():
            code = "permission_denied"
        fail("ServiceNow journal request failed", code)
    raw, _, status = result.stdout.rstrip().rpartition("\n")
    if status in ("401", "403"):
        fail("Journal, incident or user ACL denied access", "permission_denied")
    if status == "429":
        fail("ServiceNow rate limited journal reads", "rate_limited")
    if not status.startswith("2"):
        code = {
            "400": "invalid_input",
            "405": "invalid_input",
            "422": "invalid_input",
            "404": "not_found",
        }.get(status, "unreachable" if status.startswith("5") else "internal")
        fail("ServiceNow journal request returned HTTP " + status, code)
    raw = raw.replace("\r\n", "\n")
    headers = ""
    while raw.startswith("HTTP/"):
        headers, separator, raw = raw.partition("\n\n")
        if not separator:
            fail("Missing ServiceNow response headers", "internal")
    counts = re.findall(r"(?im)^x-total-count:\s*(\d+)\s*$", headers)
    if len(counts) != 1:
        fail("X-Total-Count required to avoid losing ACL-filtered pages", "permission_denied")
    try:
        result = json.loads(raw)["result"]
    except (ValueError, KeyError, TypeError):
        fail("Invalid ServiceNow journal response", "internal")
    if not isinstance(result, list) or len(result) > limit:
        fail("Invalid ServiceNow result page", "internal")
    return result, int(counts[0])


def event(ctx, note, host, bot_user_id, addressed_marker):
    ticket_id = identifier(field(note, "element_id"))
    records, count = rows(ctx, "incident", f"sys_id={ticket_id}", INCIDENT_FIELDS, 2)
    if count != 1 or len(records) != 1 or field(records[0], "sys_id") != ticket_id:
        fail("Journal incident unavailable under source ACLs", "permission_denied")
    incident = records[0]
    username = field(note, "sys_created_by")
    if not re.fullmatch(r"[A-Za-z0-9_.@+\-]{1,128}", username):
        fail("Journal username cannot be safely resolved", "permission_denied")
    users, count = rows(ctx, "sys_user", f"user_name={username}", "sys_id,user_name", 2)
    if count != 1 or len(users) != 1 or field(users[0], "user_name") != username:
        fail("Journal actor is absent or ambiguous", "permission_denied")
    actor_id = identifier(field(users[0], "sys_id"))
    text = field(note, "value")
    marker = MARKER.search(text)
    correlated = bool(
        marker and hashlib.sha256(text[: marker.start()].encode()).hexdigest() == marker[2]
    )
    own = bool(bot_user_id and actor_id == bot_user_id and correlated)
    addressed = bool(
        addressed_marker
        and re.search(
            r"(?<![\w@])" + re.escape(addressed_marker) + r"(?![\w-])", text, re.IGNORECASE
        )
    )
    match = {key: shown(incident, key) for key in ("assignment_group", "priority", "category")}
    match["addressed_bot"] = addressed
    state = field(incident, "state")
    shown_state = shown(incident, "state")
    body = {
        "instance": host,
        "keyFields": {"instance": host, "sys_id": ticket_id},
        "sys_id": ticket_id,
        "number": field(incident, "number"),
        "short_description": field(incident, "short_description"),
        "state": shown_state,
        **match,
        "journal": {
            "sys_id": identifier(field(note, "sys_id")),
            "element": "work_notes",
            "value": "" if own else text[: marker.start()] if correlated else text,
            "sys_created_on": field(note, "sys_created_on"),
            "sys_created_by": username,
        },
    }
    return {
        "subject": {
            "type": "incident",
            "key": host + "/" + ticket_id,
            "external_id": body["number"],
            "title": body["short_description"][:512],
            "state": shown_state,
        },
        "kind": "closed" if state in ("6", "7", "8") else "created" if addressed else "updated",
        "self": own,
        "version": field(note, "sys_created_on") + "#" + field(note, "sys_id"),
        "actor": {"authority": host, "id": actor_id},
        "match": match,
        "payload": body,
    }


def poll(
    ctx,
    cursor="",
    *,
    max_pages=2,
    page_size=100,
    overlap_seconds=120,
    bot_user_id="",
    addressed_marker="@runwhen",
    instance="",
):
    host = authority(os.environ.get("SNOW_INSTANCE_URL", "") or instance)
    identifier(bot_user_id)
    if not cursor:
        return [], encode_cursor({"watermark": stamp(ctx.now())})
    state = decode_cursor(cursor)
    if moment(state["watermark"]) > ctx.now():
        fail("Journal cursor is ahead of the clock")
    if "scan" not in state:
        state["scan"] = {
            "lower": stamp(moment(state["watermark"]) - timedelta(seconds=overlap_seconds)),
            "upper": stamp(ctx.now()),
            "last": [],
        }
    scan = state["scan"]
    if moment(scan["lower"]) > moment(scan["upper"]):
        fail("Journal cursor is ahead of the clock")
    base = (
        f"name=incident^element=work_notes^sys_created_on>={scan['lower']}"
        f"^sys_created_on<={scan['upper']}"
    )
    events = []
    for _ in range(max_pages):
        query = base
        if scan["last"]:
            timestamp, sys_id = scan["last"]
            # ServiceNow NQ starts another OR branch. Repeat the complete scope
            # on both branches so the keyset can never widen the journal query.
            query = (
                f"{base}^sys_created_on>{timestamp}^NQ"
                f"{base}^sys_created_on={timestamp}^sys_id>{sys_id}"
            )
        query += "^ORDERBYsys_created_on^ORDERBYsys_id"
        batch, total = rows(ctx, "sys_journal_field", query, JOURNAL_FIELDS, page_size)
        if total < len(batch):
            fail("Journal count is smaller than the returned page", "internal")
        if not batch and total:
            fail(
                "Journal ACL hides the next keyset page; full intended-scope read access is required",
                "permission_denied",
            )
        previous = scan["last"]
        for note in batch:
            if field(note, "name") != "incident" or field(note, "element") != "work_notes":
                fail("Journal query returned an unrelated record", "permission_denied")
            key = [field(note, "sys_created_on"), identifier(field(note, "sys_id"))]
            moment(key[0])
            if not scan["lower"] <= key[0] <= scan["upper"] or (previous and key <= previous):
                fail("Journal page violates ordered keyset bounds", "internal")
            previous = key
            events.append(event(ctx, note, host, bot_user_id, addressed_marker))
            scan["last"] = key
        if len(batch) == total:
            return events, encode_cursor({"watermark": scan["upper"]})
    return events, encode_cursor(state)
