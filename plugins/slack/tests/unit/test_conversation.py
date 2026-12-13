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
SUBJECT = {"type": "thread", "key": "T1/C1/100.000001"}
STATE = {"team": "T1", "channel": "C1", "root_ts": "100.000001"}
ROOT_MESSAGE = {"ts": "100.000001", "user": "U1", "text": "Question"}


class Vendor:
    def __init__(self):
        self.history = []
        self.calls = []
        self.fail_at = None
        self.writes = 0

    def __call__(self, ctx, method, body=None, reader=False, write=False):
        body = body or {}
        self.calls.append((method, dict(body)))
        if method == "auth.test":
            return {"ok": True, "team_id": "T1", "user_id": "UBOT"}
        if method.startswith("conversations."):
            messages = [
                m
                for m in self.history
                if m.get("thread_ts", m["ts"]) == body.get("ts", m.get("thread_ts", m["ts"]))
            ]
            return {"ok": True, "messages": messages}
        if method == "chat.postMessage":
            self.writes += 1
            ts = f"100.{self.writes:06d}"
            message = {**body, "ts": ts, "user": "UBOT"}
            self.history.append(message)
            if self.fail_at == self.writes:
                raise RwError("internal", "Slack write outcome ambiguous; reconcile before retry")
            return {"ok": True, "channel": body["channel"], "ts": ts}
        if method == "chat.update":
            for message in self.history:
                if message["ts"] == body["ts"]:
                    message["text"] = body["text"]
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
    result = api.open_thread(None, {"channel": "C1"}, message, "run/1")
    assert result["root_ts"] == "100.000001"
    assert result["state"] == STATE
    assert vendor.history[0]["text"] == "Provided summary"
    assert "".join(m["text"] for m in vendor.history[1:]) == message["text"]
    assert all(m["thread_ts"] == result["root_ts"] for m in vendor.history[1:])
    assert max(len(m["text"]) for m in vendor.history) <= 3500
    assert api.open_thread(None, {"channel": "C1"}, message, "run/1") == result
    assert vendor.writes == 4


def test_plaintext_without_summary_or_links_is_complete(vendor):
    message = {"text": "full report" * 500, "kind": "final"}
    result = api.open_thread(None, {"channel": "C1"}, message, "run/plain")
    assert "".join(m["text"] for m in vendor.history) == message["text"]
    assert len(result["objects"]) == 2


def test_partial_write_and_ambiguous_root_reconcile_on_retry(vendor):
    vendor.fail_at = 2
    message = {"text": "Full report", "summary": "Summary", "kind": "final"}
    with pytest.raises(RwError):
        api.open_thread(None, {"channel": "C1"}, message, "run/partial")
    result = api.open_thread(None, {"channel": "C1"}, message, "run/partial")
    assert len(result["objects"]) == 2
    assert vendor.writes == 2


@pytest.mark.parametrize("change", [{"team": "T2"}, {"channel": "C2"}, {"root_ts": "200.000001"}])
def test_source_state_mismatch_never_writes(vendor, change):
    with pytest.raises(RwError):
        api.post_thread(None, SUBJECT, {**STATE, **change}, {"text": "reply"}, "run/bad")
    assert vendor.writes == 0


def test_source_post_update_ack_are_scoped(vendor):
    vendor.history = [
        ROOT_MESSAGE,
        {"ts": "100.000002", "thread_ts": "100.000001", "user": "UBOT", "text": "Working…"},
    ]
    result = api.update_thread(
        None, SUBJECT, STATE, {"text": "Final report", "messageId": "100.000002"}, "run/update"
    )
    assert result["objects"][0]["id"] == "C1:100.000002"
    count = len(vendor.calls)
    api.update_thread(
        None, SUBJECT, STATE, {"text": "Final report", "messageId": "100.000002"}, "run/update"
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
        )
    with pytest.raises(RwError):
        api.ack(None, SUBJECT, STATE, "run/ack-wrong", "999.000001")


def test_authority_reader_mismatch_and_malformed_subject(monkeypatch):
    monkeypatch.setattr(
        api, "principal", lambda ctx, reader=False: ("T2" if reader else "T1", "UBOT")
    )
    with pytest.raises(RwError):
        api.post_thread(None, SUBJECT, {}, {"text": "reply"}, "run/reader")
    for key in ["T1:C1:100.000001", "T1/C1/bad", "T1/C1/100.000001/extra"]:
        with pytest.raises(RwError):
            api.post_thread(
                None, {"type": "thread", "key": key}, {}, {"text": "reply"}, "run/malformed"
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
        api.messages(None, "C1")


def test_changed_payload_same_operation_fails_closed(vendor):
    api.open_thread(None, {"channel": "C1"}, {"text": "first"}, "run/immutable")
    with pytest.raises(RwError):
        api.open_thread(None, {"channel": "C1"}, {"text": "changed"}, "run/immutable")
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
    assert api.open_webhook(ctx, {}, message, "run/webhook") == {"objects": []}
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
        api.open_webhook(ctx, {}, {"text": "report"}, "run/error")
    assert error.value.code == code
    assert len(ctx.calls) == 1


def test_webhook_and_api_reject_oversize_before_write(vendor):
    ctx = WebhookContext()
    with pytest.raises(RwError):
        api.open_webhook(ctx, {}, {"text": "x" * 40001}, "run/large")
    with pytest.raises(RwError):
        api.open_thread(None, {"channel": "C1"}, {"text": "x" * 224001}, "run/large")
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
        "messages",
        lambda *args: [
            ROOT_MESSAGE,
            {"ts": "100.000002", "thread_ts": "200.000001", "user": "UBOT"},
        ],
    )
    with pytest.raises(RwError):
        api.post_thread(None, SUBJECT, STATE, {"text": "reply"}, "run/cross-thread")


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
    assert thread["conversation"]["key"] == "{{team}}/{{channel}}/{{root_ts}}"
    assert thread["taskRefs"]["open"] == "slack:conversation-thread/open"
    assert thread["byCredential"]["slack/webhook"]["open"] == {
        "taskRef": "slack:conversation-thread/open-webhook",
        "inputs": {},
    }
    tasks = {task["skill"] + "/" + task["name"]: task for task in compiled["tasks"]}
    assert tasks["conversation-thread/open"]["credentials"] == [{"type": "slack/api"}]
    assert tasks["conversation-thread/open-webhook"]["credentials"] == [{"type": "slack/webhook"}]
    assert tasks["conversation-thread/open"]["role"] == "conversation"
    assert "root_ts" in tasks["conversation-thread/open"]["outputs"]
    method = compiled["connectors"]["slack"]["definition"]["authMethods"]["incoming-webhook"]
    assert method["supports"] == ["conversations/thread:post"]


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
