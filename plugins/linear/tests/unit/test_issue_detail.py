"""get-issue's description and comments, the list rows' snippet, and the copies of linear_base."""

import importlib
import importlib.util
import inspect
from pathlib import Path
import sys

import pytest
from runwhen_capability import RwError

ROOT = Path(__file__).resolve().parents[2]
COPIES = {
    "base": ROOT / "skills/linear-base/lib/linear_base",
    "issues": ROOT / "skills/linear-issues/lib/linear_base",
    "connector": ROOT / "connectors/linear/lib/linear_base",
    "event": ROOT / "events/linear-issue-changed/lib/linear_base",
}


def _load(name, package):
    spec = importlib.util.spec_from_file_location(
        name, package / "__init__.py", submodule_search_locations=[str(package)]
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


for _key, _package in COPIES.items():
    _load(f"linear_detail_{_key}", _package)
issues = importlib.import_module("linear_detail_base.issues")
fetch = importlib.import_module("linear_detail_base.fetch")
search = importlib.import_module("linear_detail_issues.search")
event_fetch = importlib.import_module("linear_detail_event.fetch")


def node(**over):
    return {
        "id": "i-100",
        "identifier": "ENG-100",
        "title": "Checkout 500s",
        "createdAt": "2026-11-01T09:00:00.000Z",
        "updatedAt": "2026-11-30T11:50:00.000Z",
        "state": {"name": "Done", "type": "completed"},
        "labels": {"nodes": []},
        **over,
    }


def comment(n, body="ok", user=None):
    return {
        "id": f"c-{n}",
        "body": body,
        "createdAt": f"2026-11-30T11:{n:02d}:00.000Z",
        "user": user if user is not None else {"id": "u-a", "name": "Ada", "email": None},
    }


def answer(monkeypatch, issue):
    seen = []

    def query(_ctx, text, variables=None):
        seen.append((text, variables))
        return {"issue": issue}

    monkeypatch.setattr(fetch, "query", query)
    return seen


def test_clip_keeps_short_text_and_reads_none_as_empty():
    assert issues.clip("a\nb", 10) == ("a\nb", False)
    assert issues.clip(None, 10) == ("", False)
    assert issues.clip("x" * 10, 10) == ("x" * 10, False)


def test_clip_cuts_at_a_line_or_word_in_the_final_fifth():
    text = "line one\n" + "word " * 30
    cut, truncated = issues.clip(text, 50)
    assert truncated and len(cut) <= 50
    assert text.startswith(cut) and cut.endswith("word")


def test_clip_cuts_hard_when_no_break_is_near_the_limit():
    cut, truncated = issues.clip("short " + "x" * 100, 50)
    assert truncated and cut == ("short " + "x" * 100)[:50]


def test_snippet_flattens_and_ends_with_an_ellipsis_when_cut():
    assert issues.snippet("## Window\n\n02:00  to\t04:00\n") == "## Window 02:00 to 04:00"
    assert issues.snippet(None) == ""
    text = "word " * 100
    cut = issues.snippet(text)
    assert len(cut) <= issues.SNIPPET_LIMIT and cut.endswith("word…")
    assert issues.snippet("x" * 400) == "x" * (issues.SNIPPET_LIMIT - 1) + "…"


def test_get_issue_reads_description_dates_and_latest_comments(monkeypatch):
    seen = answer(
        monkeypatch,
        node(
            description="## Change window\n\n02:00-04:00 UTC",
            completedAt="2026-11-27T04:10:00.000Z",
            canceledAt=None,
            comments={"nodes": [comment(9), comment(3), comment(5)], "pageInfo": {"hasNextPage": True}},
        ),
    )
    issue = fetch.get_issue(None, " ENG-100 ")
    assert seen[0][1] == {"id": "ENG-100"}
    assert "description completedAt canceledAt" in seen[0][0]
    assert "comments(first: 5, orderBy: createdAt)" in seen[0][0]
    assert issue["description"] == "## Change window\n\n02:00-04:00 UTC"
    assert issue["descriptionTruncated"] is False
    assert issue["completedAt"] == "2026-11-27T04:10:00.000Z" and issue["canceledAt"] is None
    assert [c["id"] for c in issue["comments"]] == ["c-3", "c-5", "c-9"]
    assert issue["comments"][0]["author"] == {"id": "u-a", "name": "Ada", "email": None}
    assert issue["moreComments"] is True


def test_get_issue_caps_description_and_comment_bodies(monkeypatch):
    long_body = "step " * 2000
    answer(
        monkeypatch,
        node(
            description="line\n" * 5000,
            comments={"nodes": [comment(1, long_body), {"id": "c-2", "body": None, "createdAt": None, "user": None}]},
        ),
    )
    issue = fetch.get_issue(None, "i-100")
    assert issue["descriptionTruncated"] is True
    assert len(issue["description"]) <= issues.DESCRIPTION_LIMIT
    by_id = {c["id"]: c for c in issue["comments"]}
    assert by_id["c-1"]["bodyTruncated"] is True
    assert len(by_id["c-1"]["body"]) <= issues.COMMENT_LIMIT
    assert by_id["c-2"] == {"id": "c-2", "author": None, "createdAt": None, "body": "", "bodyTruncated": False}
    assert issue["moreComments"] is False


def test_get_issue_without_description_or_comments(monkeypatch):
    answer(monkeypatch, node(description=None))
    issue = fetch.get_issue(None, "i-100")
    assert issue["description"] == "" and issue["descriptionTruncated"] is False
    assert issue["comments"] == [] and issue["moreComments"] is False


def test_get_issue_missing_is_not_found(monkeypatch):
    answer(monkeypatch, None)
    with pytest.raises(RwError):
        fetch.get_issue(None, "ENG-404")


def test_list_row_carries_snippet_and_dates():
    row = search.row(
        node(
            description="Flash rack-a DPUs.\n\nChecklist below.",
            completedAt="2026-11-27T04:10:00.000Z",
            canceledAt=None,
        )
    )
    assert row["descriptionSnippet"] == "Flash rack-a DPUs. Checklist below."
    assert row["createdAt"] == "2026-11-01T09:00:00.000Z"
    assert row["completedAt"] == "2026-11-27T04:10:00.000Z" and row["canceledAt"] is None
    assert "description completedAt canceledAt" in search.LIST_QUERY
    assert "description completedAt canceledAt" in search.SEARCH_QUERY


def test_event_reads_leave_the_description_out():
    """issue.changed payloads stay small: poll-issues emits up to 500 in one capped output."""
    for text in (
        event_fetch.POLL_QUERY,
        event_fetch.EVENT_QUERY,
        event_fetch.COMMENT_EVENT_QUERY,
        event_fetch.COMMENTS_QUERY,
        fetch.POLL_QUERY,
        fetch.EVENT_QUERY,
    ):
        assert "description" not in text and "canceledAt" not in text


@pytest.mark.parametrize("name", ["issues.py", "fetch.py", "graphql.py", "errors.py", "writes.py"])
def test_skill_and_connector_copies_match(name):
    base = (COPIES["base"] / name).read_bytes()
    assert (COPIES["issues"] / name).read_bytes() == base
    assert (COPIES["connector"] / name).read_bytes() == base


def test_event_copy_shares_the_detail_helpers():
    event_issues = importlib.import_module("linear_detail_event.issues")
    for name in ("clip", "snippet", "issue_detail_from_node"):
        assert inspect.getsource(getattr(event_issues, name)) == inspect.getsource(getattr(issues, name))
    for name in ("DETAIL_FIELDS", "COMMENTS_FIELDS", "DESCRIPTION_LIMIT", "COMMENT_LIMIT", "SNIPPET_LIMIT"):
        assert getattr(event_issues, name) == getattr(issues, name)
    assert event_fetch.GET_QUERY == fetch.GET_QUERY
