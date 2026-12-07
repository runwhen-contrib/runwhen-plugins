"""Queued status comments stay on one PR/thread and refuse stale source snapshots."""

from types import SimpleNamespace

import pytest
from runwhen_capability.rwerrors import RwError
from test_github import load

HEAD, BASE = "a" * 40, "b" * 40


def setup(monkeypatch):
    monkeypatch.setenv("GITHUB_INSTALLATION_ID", "5")
    monkeypatch.setenv("GITHUB_BOT_USER_ID", "8")
    return load("skills/github-comments", "sticky_status_api")


def event(kind="issue"):
    return {
        "kind": "created",
        "payload": {
            "installation": "5",
            "repository": "example/demo",
            "number": "12",
            "comment_kind": kind,
            "comment_id": "99",
            "head_sha": HEAD,
            "base_sha": BASE,
        },
    }


def ctx():
    return SimpleNamespace(settings=SimpleNamespace(max_status_pages=2))


def status(episode=22):
    return {"runId": 11, "episodeId": episode, "sequence": episode - 21}


def pr(**kw):
    return {"number": 12, "state": "open", "head": {"sha": HEAD}, "base": {"sha": BASE}, **kw}


@pytest.mark.parametrize("kind", ["closed", "deleted"])
def test_final_source_event_never_posts_working(monkeypatch, kind):
    api = setup(monkeypatch)
    monkeypatch.setattr(api, "call", lambda *a, **kw: pytest.fail("No API call for final event"))
    assert api.working_status(ctx(), {**event(), "kind": kind}, status()) == {"objects": []}


@pytest.mark.parametrize(
    "current", [pr(state="closed"), pr(head={"sha": "c" * 40}), pr(base={"sha": "d" * 40})]
)
def test_delayed_approval_refuses_closed_or_changed_pr(monkeypatch, current):
    api = setup(monkeypatch)

    def call(context, path, **kw):
        assert not kw.get("write")
        return current

    monkeypatch.setattr(api, "call", call)
    assert api.working_status(ctx(), event(), status()) == {"objects": []}


def test_second_occurrence_updates_one_sticky_and_final_update_preserves_marker(monkeypatch):
    api = setup(monkeypatch)
    comments, writes = [], []

    def call(context, path, **kw):
        if path == "/repos/example/demo/pulls/12":
            return pr()
        if path.startswith("/repos/example/demo/issues/12/comments?"):
            return list(comments)
        if kw.get("write"):
            writes.append((kw["method"], path, kw["body"]["body"]))
            doc = {
                "id": 100,
                "user": {"id": 8},
                "issue_url": "https://api.github.com/repos/example/demo/issues/12",
                "body": kw["body"]["body"],
            }
            comments[:] = [doc]
            return doc
        return comments[0]

    monkeypatch.setattr(api, "call", call)
    api.working_status(ctx(), event(), status())
    marker = comments[0]["body"].split("\n\n")[-1]
    api.update(ctx(), "5:issue:example/demo:12:100", "Final findings")
    assert comments[0]["body"] == "Final findings\n\n" + marker
    api.working_status(ctx(), event(), status(23))
    assert [w[0] for w in writes] == ["POST", "PATCH", "PATCH"]
    assert len(comments) == 1


def test_working_status_refuses_missing_context_and_does_not_inject_marker_into_arbitrary_update(
    monkeypatch,
):
    api = setup(monkeypatch)
    with pytest.raises(RwError):
        api.working_status(ctx(), event())
    monkeypatch.setattr(
        api,
        "call",
        lambda *a, **kw: {
            "id": 100,
            "user": {"id": 8},
            "issue_url": "https://api.github.com/repos/example/demo/issues/12",
            "body": "ordinary comment",
        },
    )
    with pytest.raises(RwError):
        api.update(
            ctx(), "5:issue:example/demo:12:100", "Text\n\n<!-- runwhen-status:v1:5:11:issue:12 -->"
        )


def test_close_during_lookup_refuses_last_write(monkeypatch):
    api = setup(monkeypatch)
    reads = 0

    def call(context, path, **kw):
        nonlocal reads
        assert not kw.get("write")
        if path == "/repos/example/demo/pulls/12":
            reads += 1
            return pr() if reads == 1 else pr(state="closed")
        return []

    monkeypatch.setattr(api, "call", call)
    assert api.working_status(ctx(), event(), status()) == {"objects": []}
    assert reads == 2


def test_payload_closed_action_is_also_a_noop(monkeypatch):
    api = setup(monkeypatch)
    monkeypatch.setattr(api, "call", lambda *a, **kw: pytest.fail("No API call for final action"))
    ev = event()
    ev["payload"]["action"] = "closed"
    assert api.working_status(ctx(), ev, status()) == {"objects": []}


def test_final_review_update_preserves_its_root_marker_and_api_kind(monkeypatch):
    api = setup(monkeypatch)
    marker = "<!-- runwhen-status:v1:5:11:review:98 -->"
    own = {
        "id": 100,
        "user": {"id": 8},
        "in_reply_to_id": 98,
        "pull_request_url": "https://api.github.com/repos/example/demo/pulls/12",
        "body": "Working…\n\n" + marker,
    }
    written = []

    def call(context, path, **kw):
        assert path == "/repos/example/demo/pulls/comments/100"
        if kw.get("write"):
            written.append(kw["body"]["body"])
            return {**own, "body": written[-1]}
        return own

    monkeypatch.setattr(api, "call", call)
    api.update(ctx(), "5:review:example/demo:12:100", "Final inline reply")
    assert written == ["Final inline reply\n\n" + marker]
