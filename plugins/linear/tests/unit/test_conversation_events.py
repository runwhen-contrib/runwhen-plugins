"""Normal conversation delivery has one turn per newly created comment."""

from datetime import datetime, timezone
from types import SimpleNamespace

from test_issue_events import fetch, node, reference, data, TIME, LATER


def comment(id, stamp, actor="u-other", **over):
    return {
        "id": id,
        "body": "Please investigate " + id,
        "createdAt": stamp,
        "updatedAt": stamp,
        "user": {"id": actor, "name": "Person"},
        **over,
    }


def test_webhook_comment_text_and_own_flag(monkeypatch):
    for actor, own in [("u-me", True), ("u-other", False)]:
        source = comment("c-1", LATER, actor)
        data(monkeypatch, node(comments=[source]))
        result = fetch.get_issue_event(
            None, reference(comment="c-1", actor=actor, action="create", version=LATER)
        )
        assert len(result) == 1 and result[0]["self"] is own
        assert result[0]["payload"]["message_id"] == "c-1"
        assert result[0]["payload"]["text"] == "Please investigate c-1"
        assert result[0]["payload"]["author"]["id"] == actor


def test_poll_two_comments_oldest_first_and_issue_callback_suppressed(monkeypatch):
    newer = comment("c-2", LATER)
    older = comment("c-1", "2026-11-30T11:53:00.000Z", "u-me")
    issue = node(comments=[newer])
    issue["updatedAt"] = LATER
    response = data(monkeypatch, issue)
    response.update(
        issues={"nodes": [issue]},
        comments={"nodes": [{**newer, "issue": issue}, {**older, "issue": issue}]},
    )
    ctx = SimpleNamespace(now=lambda: datetime(2026, 11, 30, 12, tzinfo=timezone.utc))
    events, cursor = fetch.poll_issues(ctx, "2026-11-30T11:00:00.000Z", 1)
    assert [e["payload"]["message_id"] for e in events] == ["c-1", "c-2"]
    assert [e["self"] for e in events] == [True, False]
    assert cursor == LATER
    # A separate Issue callback reflecting only that comment adds no turn.
    assert fetch.get_issue_event(None, reference(version=LATER)) == []


def test_new_comment_is_not_rejected_when_another_comment_arrived_later(monkeypatch):
    issue = node(comments=[comment("new", LATER)])
    response = data(monkeypatch, issue)
    response["comment"] = {**comment("old", TIME), "issue": {"id": issue["id"]}}
    assert (
        fetch.get_issue_event(None, reference(comment="old", action="create"))[0]["payload"][
            "message_id"
        ]
        == "old"
    )


def test_comment_edits_do_not_start_turns(monkeypatch):
    source = comment("c-1", TIME, updatedAt=LATER)
    data(monkeypatch, node(comments=[source]))
    assert (
        fetch.get_issue_event(None, reference(comment="c-1", action="update", version=LATER)) == []
    )


def test_truncated_edited_comments_advance_cursor_to_later_normal_comment(monkeypatch):
    issue = node()
    edited = [
        {**comment("edited-1", TIME, updatedAt=LATER), "issue": issue},
        {**comment("edited-2", "2026-11-30T11:53:00.000Z", updatedAt=LATER), "issue": issue},
    ]
    normal = {**comment("normal", LATER), "issue": issue}
    viewer = {"id": "u-me", "organization": {"id": "org-1"}}
    cursors = []

    def query(_ctx, text, variables):
        if text == fetch.POLL_QUERY:
            return {"viewer": viewer, "issues": {"nodes": []}}
        cursors.append(variables["cursor"])
        first = variables["cursor"] == "2026-11-30T11:00:00.000Z"
        return {
            "viewer": viewer,
            "comments": {
                "nodes": edited if first else [normal],
                "pageInfo": {"hasPreviousPage": first, "startCursor": "next" if first else None},
            },
        }

    monkeypatch.setattr(fetch, "query", query)
    ctx = SimpleNamespace(now=lambda: datetime(2026, 11, 30, 12, tzinfo=timezone.utc))
    events, cursor = fetch.poll_issues(ctx, "2026-11-30T11:00:00.000Z", 1)
    assert events == []
    assert cursor == edited[-1]["createdAt"]
    events, cursor = fetch.poll_issues(ctx, cursor, 1)
    assert [e["payload"]["message_id"] for e in events] == ["normal"]
    assert cursor == LATER
    assert cursors == ["2026-11-30T11:00:00.000Z", edited[-1]["createdAt"]]


def test_truncated_tied_comments_emit_loaded_occurrences_and_advance(monkeypatch):
    issue = node()
    response = data(monkeypatch, issue)
    response.update(
        issues={"nodes": []},
        comments={
            "nodes": [{**comment("loaded", TIME), "issue": issue}],
            "pageInfo": {"hasPreviousPage": True, "startCursor": "next"},
        },
    )
    ctx = SimpleNamespace(now=lambda: datetime(2026, 11, 30, 12, tzinfo=timezone.utc))
    events, cursor = fetch.poll_issues(ctx, "2026-11-30T11:00:00.000Z", 1)
    assert [e["payload"]["message_id"] for e in events] == ["loaded"]
    assert cursor == TIME


def test_newer_comment_does_not_hide_earlier_real_issue_edit(monkeypatch):
    newer = comment("reply", LATER)
    issue = node(comments=[newer])  # Issue and its real history entry are both at TIME.
    data(monkeypatch, issue)
    result = fetch.get_issue_event(None, reference())
    assert len(result) == 1
    assert result[0]["version"] == TIME
    assert "message_id" not in result[0]["payload"]
