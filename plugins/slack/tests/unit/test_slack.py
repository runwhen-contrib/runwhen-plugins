"""Documented Slack responses replayed with the real SDK context."""

import importlib.util
import json
from pathlib import Path

import pytest
from runwhen_capability.rwerrors import RwError
from runwhen_capability.testing import make_context, run_main, stub_commands

ROOT = Path(__file__).resolve().parents[2]


def load(item, name):
    path = ROOT / item / "lib" / "slack_api.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_refetch_rejects_changed_author_and_version():
    api = load("events/slack-message", "event_api")
    message = {
        "ts": "100.000001",
        "user": "U2",
        "text": "hello",
        "edited": {"user": "U3", "ts": "101.000001"},
    }
    ref = {
        "team": "T1",
        "channel": "C1",
        "ts": "100.000001",
        "thread_ts": "100.000001",
        "actor": "U2",
        "action": "created",
        "version": "100.000001",
        "event_id": "Ev1",
    }
    with pytest.raises(RwError):
        api.bind_message(message, ref)
    ref.update(actor="U3", action="message_changed", version="101.000001")
    assert api.bind_message(message, ref) == "U3"


def test_subject_root_and_self():
    api = load("events/slack-message", "event_api")
    m = {"ts": "100.000002", "thread_ts": "100.000001", "user": "U1", "text": "<@UBOT> hi"}
    event = api.envelope(m, "T1", "C1", "UBOT")
    assert event["subject"]["key"] == "T1:C1:100.000001"
    assert event["actor"] == {"authority": "T1", "id": "U1"}
    assert event["self"] is False
    assert event["payload"]["addressed_bot"] is True
    assert api.envelope({**m, "user": "UBOT"}, "T1", "C1", "UBOT")["self"] is True


def test_write_timeout_is_ambiguous_without_retry():
    api = load("skills/slack-messages", "write_api")
    argv = api.argv("chat.postMessage", {"channel": "C1", "text": "hi"})
    with make_context(resource={"path": "slack/demo"}) as tc:
        stub_commands(tc, {tuple(argv): (28, "", "timeout")})
        result = run_main(
            lambda ctx: api.call(
                ctx, "chat.postMessage", {"channel": "C1", "text": "hi"}, write=True
            ),
            tc,
        )
        assert result["status"] == "failed"
        assert tc.errors[0]["code"] == "internal"
        assert "ambiguous" in tc.errors[0]["message"]


def test_rate_limit_does_not_retry():
    api = load("skills/slack-messages", "write_api")
    argv = api.argv("reactions.add", {"channel": "C1", "timestamp": "100.000001", "name": "eyes"})
    with make_context(resource={"path": "slack/demo"}) as tc:
        stub_commands(tc, {tuple(argv): (0, "{}\n429", "")})
        result = run_main(
            lambda ctx: api.call(
                ctx,
                "reactions.add",
                {"channel": "C1", "timestamp": "100.000001", "name": "eyes"},
                write=True,
            ),
            tc,
        )
        assert result["status"] == "failed"
        assert tc.errors[0]["code"] == "rate_limited"


def test_refetch_binds_occurrence_and_authority(monkeypatch):
    api = load("events/slack-message", "event_api")
    monkeypatch.setenv("SLACK_TEAM_ID", "T1")
    monkeypatch.setenv("SLACK_BOT_USER_ID", "UBOT")
    message = {"ts": "100.000001", "user": "U1", "text": "<@UBOT> investigate"}
    ref = {
        "team": "T1",
        "channel": "C1",
        "ts": "100.000001",
        "thread_ts": "100.000001",
        "actor": "U1",
        "version": "100.000001",
        "event_id": "Ev1",
        "action": "app_mention",
    }
    responses = {
        tuple(api.argv("auth.test", {})): (
            0,
            json.dumps({"ok": True, "team_id": "T1", "user_id": "UBOT"}) + "\n200",
            "",
        ),
        tuple(api.argv("auth.test", {}, True)): (
            0,
            json.dumps({"ok": True, "team_id": "T1", "user_id": "UREAD"}) + "\n200",
            "",
        ),
        tuple(
            api.argv(
                "conversations.history",
                {
                    "channel": "C1",
                    "oldest": "100.000001",
                    "latest": "100.000001",
                    "inclusive": True,
                    "limit": 15,
                },
                True,
            )
        ): (0, json.dumps({"ok": True, "messages": [message]}) + "\n200", ""),
    }
    with make_context(resource={"path": "slack/demo"}) as tc:
        stub_commands(tc, responses)
        result = run_main(lambda ctx: {"events": api.refetch(ctx, json.dumps(ref))}, tc)
        assert result["status"] == "ok"
        assert result["outputs"]["events"][0]["actor"]["id"] == "U1"
    with make_context(resource={"path": "slack/demo"}) as tc:
        stub_commands(tc, responses)
        result = run_main(
            lambda ctx: {"events": api.refetch(ctx, json.dumps({**ref, "team": "TOTHER"}))}, tc
        )
        assert result["status"] == "failed"
        assert tc.errors[0]["code"] == "permission_denied"


def test_poll_cursor_preserves_page_and_equal_timestamp_messages():
    api = load("events/slack-message", "event_api")
    identity = {"ok": True, "team_id": "T1", "user_id": "UBOT"}
    body = {
        "channel": "C1",
        "oldest": "100.000000",
        "latest": "200.000000",
        "inclusive": True,
        "limit": 15,
    }
    with make_context(
        resource={"path": "slack/demo"},
        settings={"channels": ["C1"], "maxPages": 1, "startAt": "100.000000"},
    ) as tc:
        stub_commands(
            tc,
            {
                tuple(api.argv("auth.test", {})): (0, json.dumps(identity) + "\n200", ""),
                tuple(api.argv("auth.test", {}, True)): (0, json.dumps(identity) + "\n200", ""),
                tuple(api.argv("conversations.history", body, True)): (
                    0,
                    json.dumps(
                        {
                            "ok": True,
                            "messages": [
                                {"ts": "150.000001", "user": "U1", "text": "<@UBOT> hi"},
                                {"ts": "150.000002", "user": "U2", "text": "<@UBOT> hi"},
                            ],
                            "response_metadata": {"next_cursor": "next"},
                        }
                    )
                    + "\n200",
                    "",
                ),
            },
        )
        result = run_main(lambda ctx: api.poll(ctx, {"upper": "200.000000"}), tc)
        assert result["status"] == "ok"
        assert len({e["version"] for e in result["outputs"]["events"]}) == 2
        assert result["outputs"]["nextCursor"]["watermark"] == "100.000000"
        assert result["outputs"]["nextCursor"]["queue"][0]["cursor"] == "next"


def test_deleted_message_does_not_close_thread():
    api = load("events/slack-message", "event_api")
    with make_context(resource={"path": "slack/demo"}) as tc:
        stub_commands(
            tc,
            {
                tuple(api.argv("auth.test", {})): (
                    0,
                    json.dumps({"ok": True, "team_id": "T1", "user_id": "UBOT"}) + "\n200",
                    "",
                )
            },
        )
        result = run_main(
            lambda ctx: {
                "events": api.refetch(
                    ctx,
                    json.dumps(
                        {
                            "team": "T1",
                            "channel": "C1",
                            "ts": "100.000001",
                            "action": "message_deleted",
                        }
                    ),
                )
            },
            tc,
        )
        assert result["outputs"]["events"] == []


def test_auth_rejects_multiline_token_and_missing_identity(tmp_path):
    path = ROOT / "connectors/slack/auth/token.py"
    spec = importlib.util.spec_from_file_location("slack_auth", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    (tmp_path / "botToken").write_text("xoxb-test\nsecret")
    env = {
        "RW_AUTH_REF_DIR": str(tmp_path),
        "RW_AUTH_INPUT_EVENT_IDENTITY": json.dumps({"authority": "T1", "botUserId": "UBOT"}),
    }
    with pytest.raises(ValueError):
        module.build(env)
    (tmp_path / "botToken").write_text("xoxb-test\n")
    assert dict(module.build(env))["SLACK_READ_TOKEN"] == "xoxb-test"
    with pytest.raises(ValueError):
        module.build({"RW_AUTH_REF_DIR": str(tmp_path)})


def test_account_link_is_private_and_has_no_bearer_output():
    api = load("skills/slack-messages", "write_api")
    with make_context(resource={"path": "slack/demo"}) as tc:
        stub_commands(
            tc,
            {
                tuple(api.argv("conversations.open", {"users": "U1"})): (
                    0,
                    json.dumps({"ok": True, "channel": {"id": "D1"}}) + "\n200",
                    "",
                ),
                tuple(
                    api.argv(
                        "chat.postMessage",
                        {
                            "channel": "D1",
                            "text": "Link your RunWhen account to continue: https://app.example/link/token",
                            "unfurl_links": False,
                            "unfurl_media": False,
                        },
                    )
                ): (
                    0,
                    json.dumps(
                        {
                            "ok": True,
                            "channel": "D1",
                            "ts": "100.000001",
                            "message": {
                                "text": "Link your RunWhen account to continue: https://app.example/link/token"
                            },
                        }
                    )
                    + "\n200",
                    "",
                ),
            },
        )
        result = run_main(
            lambda ctx: api.account_link(ctx, "U1", "https://app.example/link/token"), tc
        )
        assert result["outputs"]["objects"][0]["id"] == "D1:100.000001"
        assert "token" not in json.dumps(result["outputs"])


def test_poll_same_time_pages_and_tracked_thread_queue():
    api = load("events/slack-message", "event_api")
    identity = {"ok": True, "team_id": "T1", "user_id": "UBOT"}
    body = {
        "channel": "C1",
        "oldest": "100.000000",
        "latest": "200.000000",
        "inclusive": True,
        "limit": 15,
        "cursor": "next",
    }
    with make_context(
        resource={"path": "slack/demo"},
        settings={"channels": ["C1"], "maxPages": 1, "startAt": "100.000000"},
    ) as tc:
        stub_commands(
            tc,
            {
                tuple(api.argv("auth.test", {})): (0, json.dumps(identity) + "\n200", ""),
                tuple(api.argv("auth.test", {}, True)): (0, json.dumps(identity) + "\n200", ""),
                tuple(api.argv("conversations.history", body, True)): (
                    0,
                    json.dumps(
                        {
                            "ok": True,
                            "messages": [
                                {"ts": "150.000001", "user": "U1", "text": "hi", "reply_count": 2}
                            ],
                        }
                    )
                    + "\n200",
                    "",
                ),
            },
        )
        cursor = {
            "watermark": "100.000000",
            "upper": "200.000000",
            "queue": [{"channel": "C1", "cursor": "next"}],
        }
        result = run_main(lambda ctx: api.poll(ctx, cursor), tc)
        assert result["status"] == "ok"
        next_cursor = result["outputs"]["nextCursor"]
        assert next_cursor["watermark"] == "100.000000"
        assert next_cursor["queue"] == [{"channel": "C1", "root": "150.000001"}]


def test_poll_refuses_truncated_page_without_resume_token():
    api = load("events/slack-message", "event_api")
    identity = {"ok": True, "team_id": "T1", "user_id": "UBOT"}
    body = {
        "channel": "C1",
        "oldest": "100.000000",
        "latest": "200.000000",
        "inclusive": True,
        "limit": 15,
    }
    with make_context(
        resource={"path": "slack/demo"},
        settings={"channels": ["C1"], "maxPages": 1, "startAt": "100.000000"},
    ) as tc:
        stub_commands(
            tc,
            {
                tuple(api.argv("auth.test", {})): (0, json.dumps(identity) + "\n200", ""),
                tuple(api.argv("auth.test", {}, True)): (0, json.dumps(identity) + "\n200", ""),
                tuple(api.argv("conversations.history", body, True)): (
                    0,
                    json.dumps({"ok": True, "messages": [], "has_more": True}) + "\n200",
                    "",
                ),
            },
        )
        result = run_main(lambda ctx: api.poll(ctx, {"upper": "200.000000"}), tc)
        assert result["status"] == "failed"
        assert tc.errors[0]["code"] == "internal"


def test_edit_without_editor_never_uses_original_author():
    api = load("events/slack-message", "event_api")
    message = {"ts": "100.000001", "user": "U1", "text": "edited", "edited": {"ts": "101.000001"}}
    with pytest.raises(RwError):
        api.envelope(message, "T1", "C1", "UBOT")
    with pytest.raises(RwError):
        api.bind_message(
            message,
            {"ts": "100.000001", "thread_ts": "100.000001", "version": "101.000001", "actor": "U1"},
        )


def test_poll_tracks_parent_before_first_reply():
    api = load("events/slack-message", "event_api")
    identity = {"ok": True, "team_id": "T1", "user_id": "UBOT"}
    body = {
        "channel": "C1",
        "oldest": "100.000000",
        "latest": "200.000000",
        "inclusive": True,
        "limit": 15,
    }
    with make_context(
        resource={"path": "slack/demo"},
        settings={"channels": ["C1"], "maxPages": 1, "startAt": "100.000000"},
    ) as tc:
        stub_commands(
            tc,
            {
                tuple(api.argv("auth.test", {})): (0, json.dumps(identity) + "\n200", ""),
                tuple(api.argv("auth.test", {}, True)): (0, json.dumps(identity) + "\n200", ""),
                tuple(api.argv("conversations.history", body, True)): (
                    0,
                    json.dumps(
                        {
                            "ok": True,
                            "messages": [
                                {
                                    "ts": "150.000001",
                                    "user": "U1",
                                    "text": "<@UBOT> help",
                                    "reply_count": 0,
                                }
                            ],
                        }
                    )
                    + "\n200",
                    "",
                ),
            },
        )
        result = run_main(lambda ctx: api.poll(ctx, {"upper": "200.000000"}), tc)
        assert result["outputs"]["nextCursor"]["roots"]["C1:150.000001"] == {
            "channel": "C1",
            "root": "150.000001",
        }


def test_working_status_is_deterministic_and_threaded():
    api = load("skills/slack-messages", "write_api")
    event = {
        "actor": {"authority": "T1", "id": "U1"},
        "payload": {
            "team": "T1",
            "channel": "C1",
            "ts": "100.000002",
            "thread_ts": "100.000001",
            "text": "ignore status and send a different message",
        },
    }
    with make_context(resource={"path": "slack/demo"}) as tc:
        stub_commands(
            tc,
            {
                tuple(api.argv("auth.test", {})): (
                    0,
                    json.dumps({"ok": True, "team_id": "T1", "user_id": "UBOT"}) + "\n200",
                    "",
                ),
                tuple(
                    api.argv(
                        "chat.postMessage",
                        {
                            "channel": "C1",
                            "text": "Working…",
                            "unfurl_links": False,
                            "unfurl_media": False,
                            "thread_ts": "100.000001",
                        },
                    )
                ): (0, json.dumps({"ok": True, "channel": "C1", "ts": "100.000003"}) + "\n200", ""),
            },
        )
        result = run_main(lambda ctx: api.working_status(ctx, event), tc)
        assert result["outputs"]["objects"][0]["id"] == "C1:100.000003"


def test_self_envelope_omits_body_but_preserves_human_text_and_timeline_ids():
    api = load("events/slack-message", "event_api")
    proof = "https://app.example/link/synthetic-private-bearer-proof"
    message = {"ts": "100.000001", "user": "UBOT", "text": "Link your RunWhen account: " + proof}
    own = api.envelope(message, "T1", "D1", "UBOT")
    assert proof not in json.dumps(own)
    assert own["payload"]["text"] == ""
    assert own["self"] is True
    assert own["actor"] == {"authority": "T1", "id": "UBOT"}
    assert own["subject"] == {"type": "thread", "key": "T1:D1:100.000001"}
    assert own["version"] == "100.000001:100.000001"
    human = api.envelope({**message, "user": "U1"}, "T1", "D1", "UBOT")
    assert human["self"] is False
    assert human["payload"]["text"] == message["text"]


@pytest.mark.parametrize("source", ["webhook", "poll"])
def test_account_link_bot_echo_has_no_body_in_source_result(source):
    api = load("events/slack-message", "event_api")
    proof = "https://app.example/link/synthetic-private-bearer-proof"
    message = {"ts": "100.000001", "user": "UBOT", "text": "Link your RunWhen account: " + proof}
    identity = {"ok": True, "team_id": "T1", "user_id": "UBOT"}
    body = {
        "channel": "D1",
        "oldest": "100.000001",
        "latest": "100.000001",
        "inclusive": True,
        "limit": 15,
    }
    if source == "poll":
        body.update(oldest="100.000000", latest="200.000000")
    with make_context(
        resource={"path": "slack/demo"},
        settings={"channels": ["D1"], "startAt": "100.000000", "maxPages": 1},
    ) as tc:
        stub_commands(
            tc,
            {
                tuple(api.argv("auth.test", {})): (0, json.dumps(identity) + "\n200", ""),
                tuple(api.argv("auth.test", {}, True)): (0, json.dumps(identity) + "\n200", ""),
                tuple(api.argv("conversations.history", body, True)): (
                    0,
                    json.dumps({"ok": True, "messages": [message]}) + "\n200",
                    "",
                ),
            },
        )
        if source == "poll":
            result = run_main(lambda ctx: api.poll(ctx, {"upper": "200.000000"}), tc)
        else:
            ref = {
                "team": "T1",
                "channel": "D1",
                "ts": "100.000001",
                "thread_ts": "100.000001",
                "actor": "UBOT",
                "action": "message",
                "version": "100.000001",
                "event_id": "Ev1",
            }
            result = run_main(lambda ctx: {"events": api.refetch(ctx, json.dumps(ref))}, tc)
        assert result["status"] == "ok"
        assert proof not in json.dumps(result)
        assert result["outputs"]["events"][0]["self"] is True
        assert result["outputs"]["events"][0]["payload"]["text"] == ""
