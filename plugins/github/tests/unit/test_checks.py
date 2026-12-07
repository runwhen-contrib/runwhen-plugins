"""CheckRun writes are App-owned, revision-fenced and monotonically terminal."""

from types import SimpleNamespace

import pytest
from runwhen_capability.rwerrors import RwError
from test_github import load

HEAD = "a" * 40


def context():
    return SimpleNamespace(settings=SimpleNamespace(max_check_pages=2))


def identity(monkeypatch):
    monkeypatch.setenv("GITHUB_INSTALLATION_ID", "5")
    monkeypatch.setenv("GITHUB_APP_ID", "3")


def event():
    return {
        "payload": {
            "event_type": "pull_request",
            "installation": "5",
            "repository": "example/demo",
            "number": "12",
            "head_sha": HEAD,
        }
    }


def status(phase="queued", outcome=""):
    return {
        "phase": phase,
        "outcome": outcome,
        "reason": "",
        "runId": 11,
        "episodeId": 22,
        "sequence": 1,
    }


def check(**kw):
    return {
        "id": 100,
        "app": {"id": 3},
        "head_sha": HEAD,
        "external_id": "runwhen:11:22",
        "status": "queued",
        "conclusion": None,
        **kw,
    }


def test_queued_status_does_exactly_one_write_after_reconciliation(monkeypatch):
    api = load("skills/github-comments", "check_api")
    identity(monkeypatch)
    writes = []

    def call(ctx, path, **kw):
        if kw.get("write"):
            writes.append((path, kw))
            return check()
        if "/check-runs?" in path:
            return {"total_count": 0, "check_runs": []}
        return {"number": 12, "state": "open", "head": {"sha": HEAD}, "base": {"sha": "b" * 40}}

    monkeypatch.setattr(api, "call", call)
    result = api.check_status(context(), event(), status())
    assert len(writes) == 1
    assert writes[0][1]["body"]["external_id"] == "runwhen:11:22"
    assert result["objects"][0]["kind"] == "github/check-run"


def test_late_queued_and_cancelled_never_rewind_completed_check(monkeypatch):
    api = load("skills/github-comments", "check_api")
    identity(monkeypatch)

    def call(ctx, path, **kw):
        assert not kw.get("write")
        return {"total_count": 1, "check_runs": [check(status="completed", conclusion="success")]}

    monkeypatch.setattr(api, "call", call)
    assert api.check_status(context(), event(), status())["objects"][0]["id"] == "5:100"
    assert (
        api.check_status(context(), event(), status("cancelled", "closed_by_source"))["objects"][0][
            "state"
        ]
        == "completed"
    )


def test_terminal_status_can_cancel_old_head_without_current_pr_fence(monkeypatch):
    api = load("skills/github-comments", "check_api")
    identity(monkeypatch)
    writes = []

    def call(ctx, path, **kw):
        assert "/pulls/" not in path
        if kw.get("write"):
            writes.append(kw["body"])
            return check(status="completed", conclusion="cancelled")
        return {"total_count": 1, "check_runs": [check()]}

    monkeypatch.setattr(api, "call", call)
    api.check_status(context(), event(), status("cancelled", "closed_by_source"))
    assert writes == [
        {
            "status": "completed",
            "conclusion": "cancelled",
            "output": {"title": "RunWhen PR Review", "summary": "RunWhen review cancelled."},
        }
    ]


@pytest.mark.parametrize("field,value", [("app", {"id": 4}), ("head_sha", "c" * 40)])
def test_update_check_rejects_foreign_app_or_head(monkeypatch, field, value):
    api = load("skills/github-comments", "check_api")
    identity(monkeypatch)
    monkeypatch.setattr(api, "call", lambda *a, **kw: check(**{field: value}))
    with pytest.raises(RwError):
        api.update_check(context(), "5:100", "example/demo", "12", HEAD, "completed", "success", "")


@pytest.mark.parametrize(
    "state,conclusion",
    [("queued", "success"), ("completed", ""), ("completed", "stale"), ("pending", "")],
)
def test_check_states_reject_invalid_transitions(monkeypatch, state, conclusion):
    api = load("skills/github-comments", "check_api")
    identity(monkeypatch)
    with pytest.raises(RwError):
        api.check_body(state, conclusion, "")


def test_duplicate_check_lookup_fails_without_another_post(monkeypatch):
    api = load("skills/github-comments", "duplicate_check_api")
    identity(monkeypatch)

    def call(ctx, path, **kw):
        assert not kw.get("write")
        return {"total_count": 2, "check_runs": [check(), check(id=101)]}

    monkeypatch.setattr(api, "call", call)
    with pytest.raises(RwError):
        api.check_status(context(), event(), status())
