"""Synthetic Slack conversation regressions; no vendor calls or credentials."""

import importlib.util
import json
import subprocess
from pathlib import Path

import pytest
from runwhen_capability.rwerrors import RwError

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "slack_thread", ROOT / "conversations/thread/lib/slack_api.py"
)
api = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(api)
WEBHOOK_SPEC = importlib.util.spec_from_file_location(
    "slack_webhook", ROOT / "notifications/webhook/lib/slack_webhook.py"
)
webhook = importlib.util.module_from_spec(WEBHOOK_SPEC)
WEBHOOK_SPEC.loader.exec_module(webhook)
SUBJECT = {"type": "thread", "key": "T1/C1/100.000001"}
STATE = {"team": "T1", "channel": "C1", "root_ts": "100.000001"}
START = "1970-01-01T00:01:40Z"
ROOT_MESSAGE = {"ts": "100.000001", "user": "U1", "text": "Question"}


class Vendor:
    def __init__(self):
        self.history = []
        self.calls = []
        self.fail_at = None
        self.writes = 0
        self.normalize = False
        self.now = 100

    def __call__(self, ctx, method, body=None, reader=False, write=False):
        body = body or {}
        self.calls.append((method, dict(body)))
        if method == "auth.test":
            return {"ok": True, "team_id": "T1", "user_id": "UBOT"}
        if method.startswith("conversations."):
            from decimal import Decimal

            messages = [
                m
                for m in self.history
                if (
                    m.get("thread_ts", m["ts"]) == body["ts"]
                    if "ts" in body
                    else m.get("thread_ts", m["ts"]) == m["ts"]
                )
            ]
            if "oldest" in body:
                messages = [m for m in messages if Decimal(m["ts"]) >= Decimal(body["oldest"])]
            if "latest" in body:
                messages = [m for m in messages if Decimal(m["ts"]) <= Decimal(body["latest"])]
            messages.sort(key=lambda m: Decimal(m["ts"]), reverse="ts" not in body)
            offset = int(body.get("cursor", "0"))
            limit = body["limit"]
            page = messages[offset : offset + limit]
            cursor = str(offset + limit) if offset + limit < len(messages) else ""
            return {
                "ok": True,
                "messages": page,
                "has_more": bool(cursor),
                "response_metadata": {"next_cursor": cursor},
            }
        if method == "chat.postMessage":
            self.writes += 1
            ts = f"{self.now}.{self.writes:06d}"
            message = {**body, "ts": ts, "user": "UBOT"}
            if self.normalize:
                message["text"] = (
                    message["text"]
                    .replace("https://example.com", "<https://example.com/>")
                    .replace("🎉", ":tada:")
                )
            self.history.append(message)
            if self.fail_at == self.writes:
                raise RwError("internal", "Slack write outcome ambiguous; reconcile before retry")
            return {"ok": True, "channel": body["channel"], "ts": ts}
        if method == "chat.update":
            for message in self.history:
                if message["ts"] == body["ts"]:
                    message["text"] = body["text"]
                    if "metadata" in body:
                        message["metadata"] = body["metadata"]
            return {"ok": True, **body}
        if method == "reactions.add":
            return {"ok": True}
        raise AssertionError(method)


@pytest.fixture
def vendor(monkeypatch):
    value = Vendor()
    monkeypatch.setattr(api, "call", value)
    return value


def test_summary_root_full_report_and_stable_retry(vendor):
    message = {"text": "x" * 8000, "summary": "Provided summary", "kind": "final"}
    result = api.open_thread(None, {"channel": "C1"}, message, "run/1", START)
    assert result["keyFields"]["root_ts"] == "100.000001"
    assert result["state"] == STATE
    assert vendor.history[0]["text"] == "Provided summary"
    assert (
        "".join(m["text"] for m in vendor.history[1:] if m.get("user") == "UBOT") == message["text"]
    )
    assert all(m["thread_ts"] == result["keyFields"]["root_ts"] for m in vendor.history[1:])
    assert max(len(m["text"]) for m in vendor.history) <= 3500
    assert api.open_thread(None, {"channel": "C1"}, message, "run/1", START) == result
    assert vendor.writes == 4


def test_plaintext_without_summary_or_links_is_complete(vendor):
    message = {"text": "full report" * 500, "kind": "final"}
    result = api.open_thread(None, {"channel": "C1"}, message, "run/plain", START)
    assert "".join(m["text"] for m in vendor.history) == message["text"]
    assert len(result["objects"]) == 2


def test_partial_write_and_ambiguous_root_reconcile_on_retry(vendor):
    vendor.fail_at = 2
    message = {"text": "Full report", "summary": "Summary", "kind": "final"}
    with pytest.raises(RwError):
        api.open_thread(None, {"channel": "C1"}, message, "run/partial", START)
    result = api.open_thread(None, {"channel": "C1"}, message, "run/partial", START)
    assert len(result["objects"]) == 2
    assert vendor.writes == 2


@pytest.mark.parametrize("change", [{"team": "T2"}, {"channel": "C2"}, {"root_ts": "200.000001"}])
def test_source_state_mismatch_never_writes(vendor, change):
    with pytest.raises(RwError):
        api.post_thread(None, SUBJECT, {**STATE, **change}, {"text": "reply"}, "run/bad", START)
    assert vendor.writes == 0


def test_source_post_update_ack_are_scoped(vendor):
    vendor.history = [
        ROOT_MESSAGE,
        {"ts": "100.000002", "thread_ts": "100.000001", "user": "UBOT", "text": "Working…"},
    ]
    result = api.update_thread(
        None,
        SUBJECT,
        STATE,
        {"text": "Final report", "messageId": "100.000002"},
        "run/update",
        START,
    )
    assert result["objects"][0]["id"] == "C1:100.000002"
    count = len(vendor.calls)
    api.update_thread(
        None,
        SUBJECT,
        STATE,
        {"text": "Final report", "messageId": "100.000002"},
        "run/update",
        START,
    )
    assert not any(m == "chat.update" for m, _ in vendor.calls[count:])
    api.ack(None, SUBJECT, STATE, "run/ack", "100.000001")
    with pytest.raises(RwError):
        api.update_thread(
            None,
            SUBJECT,
            STATE,
            {"text": "change human", "messageId": "100.000001"},
            "run/update-human",
            START,
        )
    with pytest.raises(RwError):
        api.ack(None, SUBJECT, STATE, "run/ack-wrong", "999.000001")


def test_authority_reader_mismatch_and_malformed_subject(monkeypatch):
    monkeypatch.setattr(
        api, "principal", lambda ctx, reader=False: ("T2" if reader else "T1", "UBOT")
    )
    with pytest.raises(RwError):
        api.post_thread(None, SUBJECT, {}, {"text": "reply"}, "run/reader", START)
    for key in ["T1:C1:100.000001", "T1/C1/bad", "T1/C1/100.000001/extra"]:
        with pytest.raises(RwError):
            api.post_thread(
                None, {"type": "thread", "key": key}, {}, {"text": "reply"}, "run/malformed", START
            )


def test_reconciliation_bound_fails_closed(monkeypatch):
    def call(ctx, method, body, **kwargs):
        return {
            "ok": True,
            "messages": [],
            "has_more": True,
            "response_metadata": {"next_cursor": "next"},
        }

    monkeypatch.setattr(api, "call", call)
    with pytest.raises(RwError, match="bound"):
        list(api.messages(None, "C1"))


def test_changed_payload_same_operation_fails_closed(vendor):
    api.open_thread(None, {"channel": "C1"}, {"text": "first"}, "run/immutable", START)
    with pytest.raises(RwError):
        api.open_thread(None, {"channel": "C1"}, {"text": "changed"}, "run/immutable", START)
    assert vendor.writes == 1


class WebhookContext:
    def __init__(self, stdout="ok\n200", rc=0):
        self.calls = []
        self.stdout = stdout
        self.rc = rc

    def run(self, argv, **kwargs):
        self.calls.append((argv, kwargs))
        return subprocess.CompletedProcess(argv, self.rc, self.stdout, "")


@pytest.mark.parametrize(
    "summary,links",
    [(None, None), ("Summary", {"continue": "https://app.example/sessions/one?continue=1"})],
)
def test_webhook_no_key_no_thread_and_optional_fields(summary, links):
    ctx = WebhookContext()
    message = {"text": "Full report", "kind": "final"}
    if summary is not None:
        message["summary"] = summary
    if links is not None:
        message["links"] = links
    assert webhook.send_webhook(ctx, {}, message, "run/webhook", START) == {"objects": []}
    assert len(ctx.calls) == 1
    argv, kwargs = ctx.calls[0]
    body = json.loads(kwargs["env"]["SLACK_REQUEST"])
    assert body["text"].startswith(summary or "Full report")
    if links:
        assert links["continue"] in body["text"]
        assert links["continue"] not in json.dumps(argv)
    assert "thread_ts" not in body
    assert "%SLACK_WEBHOOK_URL" in argv


@pytest.mark.parametrize(
    "stdout,rc,code",
    [
        ("\n000", 28, "internal"),
        ("error\n503", 0, "internal"),
        ("no\n403", 0, "permission_denied"),
        ("gone\n404", 0, "not_found"),
        ("slow\n429", 0, "rate_limited"),
        ("bad\n400", 0, "invalid_input"),
        ("unknown\n200", 0, "internal"),
    ],
)
def test_webhook_errors_never_retry(stdout, rc, code):
    ctx = WebhookContext(stdout, rc)
    with pytest.raises(RwError) as error:
        webhook.send_webhook(ctx, {}, {"text": "report"}, "run/error", START)
    assert error.value.code == code
    assert len(ctx.calls) == 1


def test_webhook_and_api_reject_oversize_before_write(vendor):
    ctx = WebhookContext()
    with pytest.raises(RwError):
        webhook.send_webhook(ctx, {}, {"text": "x" * 40001}, "run/large", START)
    with pytest.raises(RwError):
        api.open_thread(None, {"channel": "C1"}, {"text": "x" * 224001}, "run/large", START)
    assert ctx.calls == []
    assert vendor.writes == 0


def test_webhook_materialization_rejects_foreign_hosts_and_injection(tmp_path):
    spec = importlib.util.spec_from_file_location(
        "slack_webhook_auth", ROOT / "connectors/slack/auth/webhook.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for value in [
        "https://evil.example/services/T1/B1/proof",
        "https://hooks.slack.com/services/T1/B1/proof\nINJECT=x",
        "https://hooks.slack.com@evil.example/services/T1/B1/proof",
    ]:
        (tmp_path / "webhookUrl").write_text(value)
        with pytest.raises(ValueError):
            module.build({"RW_AUTH_REF_DIR": str(tmp_path)})
    (tmp_path / "webhookUrl").write_text("https://hooks.slack.com/services/T1/B1/synthetic\n")
    assert module.build({"RW_AUTH_REF_DIR": str(tmp_path)}) == [
        ("SLACK_WEBHOOK_URL", "https://hooks.slack.com/services/T1/B1/synthetic")
    ]


def test_working_status_is_fixed_and_source_threaded(vendor):
    vendor.history = [ROOT_MESSAGE]
    result = api.working(None, admitted_event())
    assert vendor.history[-1]["text"] == "Working…"
    assert vendor.history[-1]["thread_ts"] == "100.000001"
    assert result["objects"]


def test_cross_thread_vendor_history_is_refused(monkeypatch):
    monkeypatch.setattr(api, "authenticated", lambda ctx: ("T1", "UBOT"))
    monkeypatch.setattr(
        api,
        "call",
        lambda *args, **kwargs: {
            "ok": True,
            "messages": [{"ts": "100.000001", "thread_ts": "200.000001", "user": "UBOT"}],
        },
    )
    with pytest.raises(RwError):
        api.post_thread(None, SUBJECT, STATE, {"text": "reply"}, "run/cross-thread", START)


@pytest.mark.parametrize(
    "error,code",
    [
        ("missing_scope", "permission_denied"),
        ("channel_not_found", "not_found"),
        ("ratelimited", "rate_limited"),
        ("internal_error", "internal"),
        ("invalid_arguments", "invalid_input"),
    ],
)
def test_api_vendor_error_classification_and_safe_diagnostics(error, code):
    ctx = WebhookContext(
        json.dumps({"ok": False, "error": error, "private": "https://app.example/private"})
        + "\n200"
    )
    with pytest.raises(RwError) as caught:
        api.call(ctx, "chat.postMessage", {"text": "https://app.example/private"}, write=True)
    assert caught.value.code == code
    assert "https://" not in str(caught.value)
    assert "https://app.example/private" not in json.dumps(ctx.calls[0][0])


def test_already_reacted_is_success():
    ctx = WebhookContext(json.dumps({"ok": False, "error": "already_reacted"}) + "\n200")
    assert api.call(ctx, "reactions.add", {}, write=True) == {"ok": True}


def test_real_sdk_compiles_credential_specific_tasks_and_key_contract():
    from runwhen_capability.plugin import compile_tree, load_dir

    compiled = compile_tree(load_dir(ROOT))
    thread = compiled["conversations"]["thread"]
    assert thread["replyable"] is True
    assert compiled["connectors"]["slack"]["definition"]["subjects"]["thread"]["key"] == [
        "team",
        "channel",
        "root_ts",
    ]
    assert thread["operations"]["open"] == [
        {"taskRef": "slack:conversation-thread/open", "credentialType": "slack/api", "inputs": {}}
    ]
    assert thread["operations"]["reply"][0]["taskRef"] == "slack:conversation-thread/post"
    assert (
        compiled["notifications"]["webhook"]["operations"]["send"][0]["credentialType"]
        == "slack/webhook"
    )
    assert "taskRefs" not in thread
    assert "byCredential" not in thread
    tasks = {task["skill"] + "/" + task["name"]: task for task in compiled["tasks"]}
    assert tasks["conversation-thread/open"]["credentials"] == [{"type": "slack/api"}]
    assert tasks["notification-webhook/send"]["credentials"] == [{"type": "slack/webhook"}]
    assert tasks["conversation-thread/open"]["role"] == "conversation"
    assert "keyFields" in tasks["conversation-thread/open"]["outputs"]
    for name in ("open", "post", "update"):
        started = tasks["conversation-thread/" + name]["inputs"]["operationStartedAt"]
        assert started["type"] == "datetime"
        assert started["required"] is True
        assert started["pattern"].endswith("Z$")
    notice = tasks["notify-channel/notify"]
    assert notice["idempotent"] is False
    assert set(notice["inputs"]) == {"channel", "text"}
    assert [permission["rule"] for permission in notice["permissions"]] == [{"scope": "chat:write"}]
    method = compiled["connectors"]["slack"]["definition"]["authMethods"]["incoming-webhook"]
    assert method["supports"] == []
    assert method["produces"] == "slack/webhook"
    # Explicit empty support excludes all event kinds for this send-only method.
    assert not any(item.startswith("events/") for item in method["supports"])


def admitted_event():
    return {
        "id": "11111111-1111-4111-8111-111111111111",
        "self": False,
        "subject": SUBJECT,
        "actor": {"id": "U1", "authority": "T1"},
        "payload": {**STATE, "ts": "100.000002", "thread_ts": "100.000001"},
    }


@pytest.mark.parametrize(
    "change",
    [
        {"id": None},
        {"id": "bad"},
        {"self": True},
        {"actor": {"id": "U1"}},
        {"actor": {"id": "U1", "authority": "T2"}},
        {"actor": {"id": "UBOT", "authority": "T1"}},
        {"subject": {"type": "thread", "key": "T1/C2/100.000001"}},
        {"payload": {**STATE, "ts": "100.000002", "thread_ts": "100.000003"}},
    ],
)
def test_event_only_working_status_rejects_unadmitted_source(vendor, change):
    vendor.history = [ROOT_MESSAGE]
    with pytest.raises(RwError):
        api.working(None, {**admitted_event(), **change})
    assert vendor.writes == 0


def test_event_only_working_status_replay_uses_stable_identity(vendor):
    vendor.history = [ROOT_MESSAGE]
    result = api.working(None, admitted_event())
    assert api.working(None, admitted_event()) == result
    assert vendor.writes == 1


def test_normalized_url_emoji_partial_delivery_resumes(vendor):
    vendor.normalize = True
    vendor.fail_at = 2
    message = {
        "text": "Report https://example.com 🎉",
        "summary": "Summary https://example.com 🎉",
        "kind": "final",
    }
    with pytest.raises(RwError):
        api.open_thread(None, {"channel": "C1"}, message, "run/normalized", START)
    result = api.open_thread(None, {"channel": "C1"}, message, "run/normalized", START)
    assert len(result["objects"]) == 2
    assert vendor.writes == 2
    assert ":tada:" in vendor.history[0]["text"]


def test_changed_full_payload_same_summary_is_rejected(vendor):
    message = {"text": "Original report", "summary": "Same summary", "kind": "final"}
    vendor.fail_at = 1
    with pytest.raises(RwError):
        api.open_thread(None, {"channel": "C1"}, message, "run/changed-full", START)
    with pytest.raises(RwError):
        api.open_thread(
            None,
            {"channel": "C1"},
            {**message, "text": "Changed report"},
            "run/changed-full",
            START,
        )
    assert vendor.writes == 1


def test_maximum_chunk_count_finishes_and_resumes_after_partial_write(vendor):
    vendor.fail_at = 50
    message = {"text": "x" * (64 * 3500), "summary": "Summary", "kind": "final"}
    with pytest.raises(RwError):
        api.open_thread(None, {"channel": "C1"}, message, "run/max-chunks", START)
    vendor.history.extend(
        {
            "ts": f"100.{500000 + i:06d}",
            "thread_ts": "100.000001",
            "user": "U1",
            "text": "Unrelated human reply",
        }
        for i in range(100)
    )
    result = api.open_thread(None, {"channel": "C1"}, message, "run/max-chunks", START)
    assert len(result["objects"]) == 65
    assert vendor.writes == 65
    assert (
        "".join(m["text"] for m in vendor.history[1:] if m.get("user") == "UBOT") == message["text"]
    )


def test_populated_channel_above_old_45_message_bound_can_send(vendor):
    vendor.history = [
        {"ts": f"99.{i:06d}", "user": "U1", "text": "Older channel message"} for i in range(46)
    ]
    result = api.open_thread(
        None, {"channel": "C1"}, {"text": "Fresh report"}, "run/populated", START
    )
    assert result["objects"]
    assert vendor.writes == 1
    assert sum(method == "conversations.history" for method, _ in vendor.calls) == 4


def test_root_history_above_bounded_capacity_refuses_before_writing(vendor):
    vendor.history = [
        {"ts": f"99.{i:06d}", "user": "U1", "text": "Older channel message"}
        for i in range(api.MAX_PAGES * 15 + 1)
    ]
    with pytest.raises(RwError, match="bound"):
        api.open_thread(
            None, {"channel": "C1"}, {"text": "Fresh report"}, "run/too-populated", START
        )
    assert vendor.writes == 0


def test_normalized_update_retry_uses_intended_payload_metadata(vendor):
    vendor.history = [
        ROOT_MESSAGE,
        {"ts": "100.000002", "thread_ts": "100.000001", "user": "UBOT", "text": "Working…"},
    ]
    message = {"text": "Final https://example.com 🎉", "kind": "final", "messageId": "100.000002"}
    api.update_thread(None, SUBJECT, STATE, message, "run/normalized-update", START)
    vendor.history[1]["text"] = "Final <https://example.com/> :tada:"
    count = len(vendor.calls)
    api.update_thread(None, SUBJECT, STATE, message, "run/normalized-update", START)
    assert not any(method == "chat.update" for method, _ in vendor.calls[count:])
    with pytest.raises(RwError):
        api.update_thread(
            None,
            SUBJECT,
            STATE,
            {**message, "text": "Different intended payload"},
            "run/normalized-update",
            START,
        )


def test_history_requests_full_metadata(vendor):
    api.open_thread(None, {"channel": "C1"}, {"text": "Report"}, "run/metadata", START)
    history_calls = [body for method, body in vendor.calls if method.startswith("conversations.")]
    assert all(body["include_all_metadata"] is True for body in history_calls)


def test_first_open_excludes_more_than_300_older_channel_messages(vendor):
    vendor.now = 1000
    vendor.history = [{"ts": f"{i}.000001", "user": "U1"} for i in range(1, 650)]
    result = api.open_thread(
        None, {"channel": "C1"}, {"text": "Fresh"}, "run/fresh", "1970-01-01T00:16:40Z"
    )
    assert result["keyFields"]["root_ts"] == "1000.000001"
    reads = [body for method, body in vendor.calls if method == "conversations.history"]
    assert reads == [
        {"channel": "C1", "limit": 15, "include_all_metadata": True, "oldest": "700.000000"}
    ]


def test_retry_uses_own_metadata_without_client_message_id(vendor):
    message = {"text": "Report"}
    first = api.open_thread(None, {"channel": "C1"}, message, "run/metadata-only", START)
    vendor.history[0].pop("client_msg_id")
    assert api.open_thread(None, {"channel": "C1"}, message, "run/metadata-only", START) == first
    assert vendor.writes == 1


def test_other_bot_operation_metadata_is_ignored(vendor):
    vendor.history = [
        {
            "ts": "99.000001",
            "user": "UOTHER",
            "metadata": api.delivery_metadata(api.operation("run/foreign", "root"), "different"),
        }
    ]
    result = api.open_thread(None, {"channel": "C1"}, {"text": "Report"}, "run/foreign", START)
    assert result["keyFields"]["root_ts"] == "100.000001"
    assert vendor.writes == 1


def test_early_page_match_succeeds_without_exhausting_large_history(vendor):
    message = {"text": "Report"}
    first = api.open_thread(None, {"channel": "C1"}, message, "run/early", START)
    vendor.history.extend({"ts": f"99.{i:06d}", "user": "U1"} for i in range(400))
    calls = len(vendor.calls)
    assert api.open_thread(None, {"channel": "C1"}, message, "run/early", START) == first
    assert sum(method == "conversations.history" for method, _ in vendor.calls[calls:]) == 1
    assert vendor.writes == 1


def test_long_old_thread_does_not_block_reply(vendor):
    vendor.now = 1000
    vendor.history = [ROOT_MESSAGE] + [
        {"ts": f"{i}.000002", "thread_ts": "100.000001", "user": "U1"} for i in range(101, 650)
    ]
    result = api.post_thread(
        None, SUBJECT, STATE, {"text": "Fresh reply"}, "run/long-thread", "1970-01-01T00:16:40Z"
    )
    assert result["objects"][0]["id"] == "C1:1000.000001"
    reads = [body for method, body in vendor.calls if method == "conversations.replies"]
    assert reads[0]["limit"] == 1 and "oldest" not in reads[0]
    assert reads[1]["oldest"] == "700.000000"


def test_timestamp_changes_do_not_change_payload_identity(vendor):
    message = {"text": "Report"}
    first = api.open_thread(None, {"channel": "C1"}, message, "run/time-not-content", START)
    assert (
        api.open_thread(
            None, {"channel": "C1"}, message, "run/time-not-content", "1970-01-01T00:01:41Z"
        )
        == first
    )
    assert vendor.writes == 1


@pytest.mark.parametrize(
    "started", [None, "bad", "2026-12-13T00:00:00+00:00", "2026-12-13T00:00:00"]
)
def test_invalid_operation_time_never_reads_or_writes(vendor, started):
    with pytest.raises(RwError):
        api.open_thread(None, {"channel": "C1"}, {"text": "Report"}, "run/time", started)
    assert vendor.calls == []


def notify_api():
    spec = importlib.util.spec_from_file_location(
        "slack_notify", ROOT / "skills/notify-channel/lib/slack_api.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_notify_is_one_post_call_with_no_history_or_operation_input():
    ctx = WebhookContext('{"ok":true,"channel":"C1","ts":"100.000001"}\n200')
    result = notify_api().notify(ctx, "C1", "Notice")
    assert result["objects"][0]["id"] == "C1:100.000001"
    assert len(ctx.calls) == 1
    argv, kwargs = ctx.calls[0]
    assert "https://slack.com/api/chat.postMessage" in argv
    assert json.loads(kwargs["env"]["SLACK_REQUEST"]) == {
        "channel": "C1",
        "text": "Notice",
        "unfurl_links": False,
        "unfurl_media": False,
    }


def test_notify_rejects_oversize_before_call():
    ctx = WebhookContext()
    with pytest.raises(RwError):
        notify_api().notify(ctx, "C1", "x" * 40001)
    assert ctx.calls == []


@pytest.mark.parametrize("stdout,rc", [("\n000", 28), ("error\n503", 0), ("invalid\n200", 0)])
def test_notify_ambiguous_outcome_needs_new_approval(stdout, rc):
    ctx = WebhookContext(stdout, rc)
    with pytest.raises(RwError, match="may have been posted; check the channel"):
        notify_api().notify(ctx, "C1", "Notice")
    assert len(ctx.calls) == 1


@pytest.mark.parametrize(
    "receipt",
    [
        {"ok": True, "channel": "C1"},
        {"ok": True, "channel": "C1", "ts": "bad"},
        {"ok": True, "ts": "100.000001"},
        {"ok": True, "channel": "C2", "ts": "100.000001"},
    ],
)
def test_notify_accepted_write_invalid_receipt_needs_new_approval(receipt):
    ctx = WebhookContext(json.dumps(receipt) + "\n200")
    with pytest.raises(RwError, match="may have been posted; check the channel") as caught:
        notify_api().notify(ctx, "C1", "Notice")
    assert caught.value.code == "internal"
    assert len(ctx.calls) == 1


@pytest.mark.parametrize(
    "error,code", [("invalid_arguments", "invalid_input"), ("missing_scope", "permission_denied")]
)
def test_notify_definite_refusal_preserves_error(error, code):
    ctx = WebhookContext(json.dumps({"ok": False, "error": error}) + "\n200")
    with pytest.raises(RwError) as caught:
        notify_api().notify(ctx, "C1", "Notice")
    assert caught.value.code == code
    assert "may have been posted" not in str(caught.value)
    assert len(ctx.calls) == 1


@pytest.mark.parametrize("operation", ["post", "update"])
def test_empty_state_reply_tolerates_optional_review_metadata(vendor, operation):
    vendor.history = [
        ROOT_MESSAGE,
        {"ts": "100.000002", "thread_ts": "100.000001", "user": "UBOT", "text": "Working"},
    ]
    message = {
        "text": "Final report",
        "kind": "final",
        "outcome": "success",
        "revision": "a" * 40,
        "author": {"id": "agent-1", "name": "Agent"},
    }
    if operation == "update":
        message["messageId"] = "100.000002"
    result = getattr(api, operation + "_thread")(None, SUBJECT, {}, message, "run/metadata", START)
    assert len(result["objects"]) == 1
    method = "chat.postMessage" if operation == "post" else "chat.update"
    calls = [body for name, body in vendor.calls if name == method]
    assert len(calls) == 1
    assert calls[0]["text"] == "Final report"


def test_open_returns_connector_subject_key_fields(vendor):
    result = api.open_thread(
        None, {"channel": "C1"}, {"text": "hello", "kind": "final"}, "key-fields", START
    )
    assert result["keyFields"] == {"team": "T1", "channel": "C1", "root_ts": "100.000001"}
