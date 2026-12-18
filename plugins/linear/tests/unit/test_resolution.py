"""A closed issue's event carries `resolution`: RunWhen's learning runs take a closed event's
reference answer only from the payload keys resolution, comments and worklog."""

import importlib
import importlib.util
import json
import sys
from pathlib import Path

import jsonschema
import pytest
from runwhen_capability import RwError

ROOT = Path(__file__).resolve().parents[2]
EVENT = ROOT / "events/linear-issue-changed"
PACKAGE = EVENT / "lib/linear_base"
SPEC = importlib.util.spec_from_file_location(
    "linear_resolution_tests", PACKAGE / "__init__.py", submodule_search_locations=[str(PACKAGE)]
)
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)
fetch = importlib.import_module("linear_resolution_tests.fetch")
issues = importlib.import_module("linear_resolution_tests.issues")
SCHEMA = json.loads((EVENT / "schemas/issue-event.v1.json").read_text())

DONE = {"name": "Done", "type": "completed"}
ME = "u-me"


def comment(body, at, user="u-ada"):
    return {"body": body, "createdAt": at, "user": {"id": user} if user else None}


# --- the text -----------------------------------------------------------------------------------


def test_the_newest_comment_a_person_wrote_follows_the_state_name():
    comments = [
        comment("RunWhen: closing, the errors stopped.", "2026-11-30T11:55:00.000Z", ME),
        comment("Linked to PR #4812", "2026-11-30T11:54:00.000Z", None),
        comment("  Rolled back to 4.2.1; root cause was the TLS pool.  ", "2026-11-30T11:48:00.000Z"),
        comment("Seeing 500s since 11:02.", "2026-11-30T11:10:00.000Z", "u-bo"),
    ]
    assert issues.resolution(DONE, comments, ME) == (
        "State: Done\nComment: Rolled back to 4.2.1; root cause was the TLS pool."
    )


@pytest.mark.parametrize(
    "comments",
    [
        [],
        None,
        [comment("RunWhen: done.", "2026-11-30T11:55:00.000Z", ME)],
        [comment("   ", "2026-11-30T11:55:00.000Z")],
        [comment("Synced", "2026-11-30T11:55:00.000Z", None)],
    ],
)
def test_without_a_persons_comment_it_is_the_state_name_alone(comments):
    assert issues.resolution({"name": "Won't Do", "type": "canceled"}, comments, ME) == "State: Won't Do"


def test_the_state_type_stands_in_for_a_missing_name():
    assert issues.resolution({"type": "canceled"}, [], ME) == "State: canceled"


def test_a_long_comment_is_cut_at_a_word_and_marked():
    text = issues.resolution(DONE, [comment("rollback " * 500, "2026-11-30T11:48:00.000Z")], ME)
    body = text.split("\nComment: ", 1)[1]
    assert body.endswith("rollback…")
    assert len(body) <= issues.RESOLUTION_COMMENT_LIMIT + 1


# --- which events carry it ----------------------------------------------------------------------


NAMES = {"completed": "Done", "canceled": "Canceled", "started": "In Progress"}


def node(id, state_type="completed", updated="2026-11-30T11:50:00.000Z"):
    return {
        "id": id,
        "identifier": "ENG-" + id[2:],
        "title": "Issue " + id,
        "createdAt": "2026-11-01T09:00:00.000Z",
        "updatedAt": updated,
        "state": {"name": NAMES[state_type], "type": state_type},
        "team": {"key": "ENG"},
        "labels": {"nodes": []},
    }


def envelope_of(n):
    return issues.envelope(issues.issue_from_node(n), "u-ada", ME, organization="org-1")


class FakeQuery:
    def __init__(self, answer=None, error=None):
        self.calls, self.answer, self.error = [], answer, error

    def __call__(self, ctx, text, variables=None):
        self.calls.append((text, variables))
        if self.error:
            raise self.error
        return self.answer(variables["ids"])


def answer_with(comment_for):
    return lambda ids: {
        "issues": {"nodes": [{"id": i, "comments": {"nodes": comment_for(i)}} for i in ids]}
    }


def test_only_closed_events_carry_it_and_one_query_reads_them(monkeypatch):
    fake = FakeQuery(answer_with(lambda i: [comment(f"Fixed {i}", "2026-11-30T11:40:00.000Z")]))
    monkeypatch.setattr(fetch, "query", fake)
    events = [envelope_of(node("i-1")), envelope_of(node("i-2", "started")), envelope_of(node("i-3", "canceled"))]
    out = fetch._add_resolutions(None, events, ME)
    assert out is events
    assert [e["kind"] for e in events] == ["closed", "updated", "closed"]
    assert events[0]["payload"]["resolution"] == "State: Done\nComment: Fixed i-1"
    assert "resolution" not in events[1]["payload"]
    assert events[2]["payload"]["resolution"] == "State: Canceled\nComment: Fixed i-3"
    assert len(fake.calls) == 1
    text, variables = fake.calls[0]
    assert text == fetch.RESOLUTION_QUERY and variables == {"ids": ["i-1", "i-3"]}
    for event in events:
        jsonschema.validate(event["payload"], SCHEMA)


def test_no_closed_event_means_no_query(monkeypatch):
    fake = FakeQuery(answer_with(lambda i: []))
    monkeypatch.setattr(fetch, "query", fake)
    fetch._add_resolutions(None, [envelope_of(node("i-1", "started"))], ME)
    assert fake.calls == []


def test_a_failed_read_leaves_the_state_name_and_never_fails_the_run(monkeypatch):
    """The platform drops a poll or refetch whose status is not ok, so this read neither raises nor
    calls ctx.error (ctx is None here: any use of it would fail)."""
    monkeypatch.setattr(fetch, "query", FakeQuery(error=RwError("rate_limited", "slow down")))
    events = [envelope_of(node("i-1"))]
    fetch._add_resolutions(None, events, ME)
    assert events[0]["payload"]["resolution"] == "State: Done"


def test_a_run_of_500_closed_issues_adds_a_bounded_amount(monkeypatch):
    """poll-issues returns up to 500 envelopes in one output, which the SDK caps at 256 KiB: only
    the first RESOLUTION_ISSUES closed issues get a comment, each cut to RESOLUTION_COMMENT_LIMIT."""
    fake = FakeQuery(answer_with(lambda i: [comment("x " * 5000, "2026-11-30T11:40:00.000Z")]))
    monkeypatch.setattr(fetch, "query", fake)
    events = [envelope_of(node(f"i-{n}")) for n in range(500)]
    before = len(json.dumps([e["payload"] for e in events]))
    fetch._add_resolutions(None, events, ME)
    after = len(json.dumps([e["payload"] for e in events], ensure_ascii=False))
    assert len(fake.calls) == 1 and len(fake.calls[0][1]["ids"]) == issues.RESOLUTION_ISSUES
    with_comment = [e for e in events if "\nComment: " in e["payload"]["resolution"]]
    assert len(with_comment) == issues.RESOLUTION_ISSUES
    assert events[-1]["payload"]["resolution"] == "State: Done"
    assert after - before < 70 * 1024


def test_the_refetch_of_a_closed_issue_carries_it(monkeypatch):
    issue = node("i-100")
    issue.update(creator={"id": "u-ada"}, history={"nodes": []}, comments={"nodes": []})
    viewer = {"viewer": {"id": ME, "organization": {"id": "org-1"}}}

    def answer(ctx, text, variables=None):
        if text == fetch.RESOLUTION_QUERY:
            return answer_with(lambda i: [comment("Rolled back.", "2026-11-30T11:48:00.000Z")])(variables["ids"])
        return {**viewer, "issue": issue}

    monkeypatch.setattr(fetch, "query", answer)
    ref = json.dumps(
        {"organization": "org-1", "id": "i-100", "actor": "u-ada", "action": "update", "version": issue["updatedAt"]}
    )
    [event] = fetch.get_issue_event(None, ref)
    assert event["kind"] == "closed"
    assert event["payload"]["resolution"] == "State: Done\nComment: Rolled back."


def test_the_query_reads_bodies_of_the_closed_issues_only():
    q = fetch.RESOLUTION_QUERY
    assert "filter: {id: {in: $ids}}" in q and f"first: {issues.RESOLUTION_ISSUES}" in q
    assert f"comments(first: {issues.RESOLUTION_SCAN}, orderBy: createdAt)" in q
    assert "description" not in q
