"""Issue-bound, retry-safe conversation writes using the real SDK error type."""

import importlib.util
import sys
from pathlib import Path
from uuid import UUID

import pytest
from runwhen_capability import RwError

PACKAGE = Path(__file__).resolve().parents[2] / "conversations/issue/lib/linear_conversation"
SPEC = importlib.util.spec_from_file_location(
    "linear_conversation_tests", PACKAGE / "__init__.py", submodule_search_locations=[str(PACKAGE)]
)
conversation = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = conversation
SPEC.loader.exec_module(conversation)

ISSUE = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
OTHER = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
ORG = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
USER = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"
MESSAGE = {
    "kind": "final",
    "text": "Full report",
    "summary": "A short summary",
    "links": {"continue": "https://example.com/session?continue=1"},
}


def vendor(monkeypatch, existing=None, failure=None):
    calls = []

    def query(ctx, operation, variables):
        calls.append((operation, variables))
        if operation == conversation.BINDING:
            return {"viewer": {"id": USER, "organization": {"id": ORG}}, "issue": {"id": ISSUE}}
        if operation == conversation.COMMENT:
            return {"comment": existing}
        if failure:
            raise RwError(failure, "Write access is required")
        item = variables["input"]
        return {
            "commentCreate": {
                "success": True,
                "comment": {
                    "id": item["id"],
                    "body": item["body"],
                    "issue": {"id": item["issueId"]},
                    "user": {"id": USER},
                },
            }
        }

    monkeypatch.setattr(conversation, "query", query)
    return calls


def post(state=None, operation="run/episode/1"):
    return conversation.post_conversation(
        None, {"type": "issue", "key": ISSUE}, state or {}, MESSAGE, operation
    )


def test_empty_state_posts_to_subject_and_reports_comment(monkeypatch):
    calls = vendor(monkeypatch)
    result = post()
    assert result["keyFields"] == {"id": ISSUE}
    assert result["state"] == {"issue_id": ISSUE, "organization_id": ORG}
    assert result["objects"][0]["kind"] == "linear/comment"
    assert calls[-1][1]["input"]["issueId"] == ISSUE
    assert calls[-1][1]["input"]["body"] == (
        "A short summary\n\n[Continue in RunWhen](https://example.com/session?continue=1)"
    )


def test_operation_uuid_is_stable_scoped_and_version_four():
    id = conversation.comment_id(ORG, ISSUE, "operation")
    assert UUID(id).version == 4
    assert id == conversation.comment_id(ORG, ISSUE, "operation")
    assert id != conversation.comment_id(ORG, OTHER, "operation")
    assert id != conversation.comment_id(OTHER, ISSUE, "operation")


def test_retry_reconciles_without_mutation(monkeypatch):
    id = conversation.comment_id(ORG, ISSUE, "run/episode/1")
    calls = vendor(
        monkeypatch,
        {
            "id": id,
            "body": conversation.body(MESSAGE),
            "issue": {"id": ISSUE},
            "user": {"id": USER},
        },
    )
    assert post()["objects"][0]["id"] == id
    assert len(calls) == 2


@pytest.mark.parametrize(
    "change", [{"id": OTHER}, {"issue": {"id": OTHER}}, {"user": {"id": OTHER}}]
)
def test_conflicting_operation_refuses_write(monkeypatch, change):
    existing = {
        "id": conversation.comment_id(ORG, ISSUE, "run/episode/1"),
        "body": conversation.body(MESSAGE),
        "issue": {"id": ISSUE},
        "user": {"id": USER},
    }
    calls = vendor(monkeypatch, existing | change)
    with pytest.raises(RwError, match="conflicting"):
        post()
    assert len(calls) == 2


def test_state_cannot_redirect_to_other_issue(monkeypatch):
    calls = vendor(monkeypatch)
    with pytest.raises(RwError, match="saved state"):
        post({"issue_id": OTHER})
    assert calls == []


def test_state_cannot_cross_organization(monkeypatch):
    calls = vendor(monkeypatch)
    with pytest.raises(RwError, match="connection"):
        post({"organization_id": OTHER})
    assert len(calls) == 1


def test_missing_write_permission_is_classified(monkeypatch):
    vendor(monkeypatch, failure="permission_denied")
    with pytest.raises(RwError) as err:
        post()
    assert err.value.code == "permission_denied"


def test_open_posts_summary_and_continue_link(monkeypatch):
    calls = vendor(monkeypatch)
    conversation.open_conversation(None, {"issue_id": ISSUE}, MESSAGE, "open")
    assert calls[-1][1]["input"]["body"] == conversation.body(MESSAGE)


def test_message_without_summary_or_link_preserves_text():
    assert conversation.body({"kind": "final", "text": "Full report"}) == "Full report"


def test_long_message_is_shortened_and_keeps_continue_link(monkeypatch):
    calls = vendor(monkeypatch)
    message = {"kind": "final", "text": "x" * 10001, "links": MESSAGE["links"]}
    conversation.open_conversation(None, {"issue_id": ISSUE}, message, "open")
    text = calls[-1][1]["input"]["body"]
    assert len(text) <= conversation.MAX_TEXT
    assert text.endswith("[Continue in RunWhen](https://example.com/session?continue=1)")


def test_retry_accepts_reformatted_markdown(monkeypatch):
    id = conversation.comment_id(ORG, ISSUE, "run/episode/1")
    calls = vendor(
        monkeypatch,
        {"id": id, "body": "Reformatted markdown", "issue": {"id": ISSUE}, "user": {"id": USER}},
    )
    assert post()["objects"][0]["id"] == id
    assert len(calls) == 2


def test_reply_binds_parent_to_same_issue_and_creates_nested_comment(monkeypatch):
    calls = []
    parent = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"

    def query(ctx, operation, variables):
        calls.append((operation, variables))
        if operation == conversation.BINDING:
            return {"viewer": {"id": USER, "organization": {"id": ORG}}, "issue": {"id": ISSUE}}
        if operation == conversation.COMMENT:
            if variables["id"] == parent:
                return {"comment": {"id": parent, "issue": {"id": ISSUE}}}
            return {"comment": None}
        item = variables["input"]
        return {
            "commentCreate": {
                "success": True,
                "comment": {"id": item["id"], "issue": {"id": ISSUE}, "user": {"id": USER}},
            }
        }

    monkeypatch.setattr(conversation, "query", query)
    conversation.reply_conversation(
        None, {"type": "issue", "key": ISSUE}, {}, MESSAGE, "reply/one", parent
    )
    assert calls[-1][1]["input"]["parentId"] == parent


def test_reply_refuses_parent_from_another_issue(monkeypatch):
    monkeypatch.setattr(
        conversation, "query", lambda *args: {"comment": {"id": USER, "issue": {"id": OTHER}}}
    )
    with pytest.raises(RwError, match="issue"):
        conversation.reply_conversation(
            None, {"type": "issue", "key": ISSUE}, {}, MESSAGE, "reply/bad", USER
        )
