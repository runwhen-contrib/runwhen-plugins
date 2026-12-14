"""Occurrence-bound Linear events, using the real SDK error contract."""

import importlib.util
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest
from jsonschema import validate
from runwhen_capability import RwError

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "events/linear-issue-changed/lib/linear_base"
SPEC = importlib.util.spec_from_file_location(
    "linear_event_tests", PACKAGE / "__init__.py", submodule_search_locations=[str(PACKAGE)]
)
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)
fetch = importlib.import_module("linear_event_tests.fetch")

TIME = "2026-11-30T11:50:00.000Z"
LATER = "2026-11-30T11:55:00.000Z"


def node(state="started", comments=None):
    return {
        "id": "i-100",
        "identifier": "ENG-100",
        "title": "Checkout 500s",
        "updatedAt": TIME,
        "createdAt": "2026-11-01T09:00:00.000Z",
        "state": {"name": "Anything", "type": state},
        "team": {"key": "ENG"},
        "labels": {"nodes": []},
        "creator": {"id": "u-other"},
        "history": {"nodes": [{"createdAt": TIME, "actor": {"id": "u-other"}}]},
        "comments": {"nodes": comments or []},
    }


def reference(**over):
    return json.dumps(
        {
            "organization": "org-1",
            "id": "i-100",
            "actor": "u-other",
            "action": "update",
            "version": TIME,
            **over,
        }
    )


def data(monkeypatch, issue):
    response = {"viewer": {"id": "u-me", "organization": {"id": "org-1"}}, "issue": issue}
    comments = ((issue or {}).get("comments") or {}).get("nodes") or []
    if comments:
        response["comment"] = {**comments[0], "issue": {"id": (issue or {}).get("id")}}
    monkeypatch.setattr(fetch, "query", lambda *_: response)
    return response


@pytest.mark.parametrize("state", ["completed", "canceled"])
def test_terminal_state_types_close_independent_of_state_name(monkeypatch, state):
    data(monkeypatch, node(state))
    result = fetch.get_issue_event(None, reference())[0]
    assert result["kind"] == "closed"
    assert result["actor"] == {"authority": "org-1", "id": "u-other"}


def test_signed_delete_does_not_refetch_missing_issue(monkeypatch):
    data(monkeypatch, None)
    result = fetch.get_issue_event(
        None, reference(action="remove", actor="u-me", version="deleted:" + LATER)
    )[0]
    assert result["kind"] == "deleted" and result["self"] is True
    assert result["subject"]["key"] == "i-100"
    assert result["actor"] == {"authority": "org-1", "id": "u-me"}
    assert result["payload"]["id"] == "i-100"


@pytest.mark.parametrize("actor,self_event", [("u-me", True), ("u-other", False)])
def test_comment_occurrence_uses_signed_actor_and_comment_revision(monkeypatch, actor, self_event):
    data(
        monkeypatch, node(comments=[{"id": "comment-1", "updatedAt": LATER, "user": {"id": actor}}])
    )
    result = fetch.get_issue_event(
        None, reference(actor=actor, comment="comment-1", version=LATER)
    )[0]
    assert result["kind"] == "updated" and result["self"] is self_event
    assert result["version"] == LATER
    assert result["payload"]["message_id"] == "comment-1"
    assert result["actor"] == {"authority": "org-1", "id": actor}


@pytest.mark.parametrize("over", [{"version": LATER}, {"organization": "org-other"}])
def test_refetch_rejects_source_revision_or_organization_mismatch(monkeypatch, over):
    data(monkeypatch, node())
    with pytest.raises(RwError):
        fetch.get_issue_event(None, reference(**over))


@pytest.mark.parametrize("ref", ["i-100", "{}", '{"id":true}', reference(actor={"id": "bad"})])
def test_rejects_unstructured_or_malformed_reference(monkeypatch, ref):
    data(monkeypatch, node())
    with pytest.raises(RwError):
        fetch.get_issue_event(None, ref)


def test_poll_and_webhook_share_effective_comment_revision_and_actor(monkeypatch):
    issue = node(comments=[{"id": "comment-1", "updatedAt": LATER, "user": {"id": "u-me"}}])
    response = data(monkeypatch, issue)
    response["issues"] = {"nodes": [issue], "pageInfo": {}}
    ctx = SimpleNamespace(now=lambda: None)
    polled, cursor = fetch.poll_issues(ctx, "2026-11-30T11:00:00.000Z", 1)
    fetched = fetch.get_issue_event(
        None, reference(actor="u-me", comment="comment-1", version=LATER)
    )
    assert polled[0]["self"] is True
    assert polled[0]["version"] == fetched[0]["version"] == LATER
    assert polled[0]["actor"] == fetched[0]["actor"] == {"authority": "org-1", "id": "u-me"}
    assert polled[0]["payload"]["message_id"] == fetched[0]["payload"]["message_id"] == "comment-1"
    assert cursor == TIME  # API filtering advances on the issue revision, not comment activity.


def test_updated_older_comment_is_fetched_by_signed_id(monkeypatch):
    older = {
        "id": "old-comment",
        "createdAt": "2026-11-01T00:00:00Z",
        "updatedAt": LATER,
        "user": {"id": "u-me"},
        "issue": {"id": "i-100"},
    }
    newer = {
        "id": "new-comment",
        "createdAt": TIME,
        "updatedAt": "2026-11-30T11:52:00.000Z",
        "user": {"id": "u-other"},
    }
    issue = node(comments=[newer])
    response = data(monkeypatch, issue)
    response["comment"] = older
    seen = []

    def query(_ctx, text, variables):
        seen.append((text, variables))
        if "comments(first: 1, orderBy: updatedAt)" in text:
            issue["comments"]["nodes"] = [older]
        return response

    monkeypatch.setattr(fetch, "query", query)
    result = fetch.get_issue_event(
        None, reference(comment="old-comment", actor="u-me", version=LATER)
    )[0]
    assert result["self"] is True and result["version"] == LATER
    assert result["payload"]["message_id"] == "old-comment"
    assert seen[0][1] == {"id": "i-100", "comment": "old-comment"}
    assert "comment(id: $comment) { id updatedAt user { id } issue { id } }" in seen[0][0]
    assert "comments(first: 1, orderBy: updatedAt)" in fetch.POLL_QUERY


@pytest.mark.parametrize(
    "over", [{"issue": {"id": "other-issue"}}, {"updatedAt": TIME}, {"id": "different-comment"}]
)
def test_signed_comment_refetch_rejects_different_comment_subject_or_revision(monkeypatch, over):
    response = data(
        monkeypatch,
        node(comments=[{"id": "comment-1", "updatedAt": LATER, "user": {"id": "u-me"}}]),
    )
    response["comment"].update(over)
    with pytest.raises(RwError):
        fetch.get_issue_event(None, reference(comment="comment-1", actor="u-me", version=LATER))


def test_issue_occurrence_has_no_message_identity(monkeypatch):
    data(monkeypatch, node())
    result = fetch.get_issue_event(None, reference())[0]
    assert "message_id" not in result["payload"]


def test_poll_newer_issue_edit_has_no_stale_comment_identity(monkeypatch):
    issue = node(comments=[{"id": "old-comment", "updatedAt": TIME, "user": {"id": "u-me"}}])
    issue["updatedAt"] = LATER
    issue["history"]["nodes"][0]["createdAt"] = LATER
    response = data(monkeypatch, issue)
    response["issues"] = {"nodes": [issue], "pageInfo": {}}
    polled, _ = fetch.poll_issues(SimpleNamespace(now=lambda: None), TIME, 1)
    assert "message_id" not in polled[0]["payload"]


@pytest.mark.parametrize("message_id", [None, "comment-1"])
def test_payload_schema_allows_optional_message_identity(message_id):
    schema = json.loads((PACKAGE.parents[1] / "schemas/issue-event.v1.json").read_text())
    payload = {"id": "i-100", "identifier": "ENG-100", "updatedAt": TIME}
    if message_id:
        payload["message_id"] = message_id
    validate(payload, schema)
