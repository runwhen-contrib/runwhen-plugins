"""Regression tests for occurrence-body binding and complete PR snapshot fencing."""

import json
from types import SimpleNamespace

import pytest
from runwhen_capability.rwerrors import RwError
from test_github import VERSION, comment, load, reference


@pytest.mark.parametrize("kind", ["issue", "review"])
@pytest.mark.parametrize("action", ["created", "edited"])
def test_same_second_comment_replacement_never_substitutes_recorded_body(monkeypatch, kind, action):
    api = load()
    monkeypatch.setenv("GITHUB_INSTALLATION_ID", "5")
    monkeypatch.setenv("GITHUB_BOT_USER_ID", "8")
    monkeypatch.setenv("GITHUB_BOT_LOGIN", "review-bot[bot]")
    original = {**comment(), "body": "@review-bot[bot] original occurrence"}
    current = {**original, "body": "@review-bot[bot] another occurrence in the same second"}
    ref = {
        **reference(kind, action),
        "guid": "12345678-1234-1234-1234-123456789012",
        "event_type": "issue_comment" if kind == "issue" else "pull_request_review_comment",
    }
    payload = {
        "action": action,
        "installation": {"id": 5},
        "repository": {"id": 7, "full_name": "example/demo"},
        "sender": {"id": 42},
        "comment": original,
        "issue" if kind == "issue" else "pull_request": {
            "number": 12,
            "pull_request": {"url": "present"},
        },
    }
    monkeypatch.setattr(
        api,
        "_delivery",
        lambda ctx, value: {"event": ref["event_type"], "request": {"payload": payload}},
    )
    segment = "issues" if kind == "issue" else "pulls"
    docs = {
        "/repos/example/demo": {"id": 7, "full_name": "example/demo"},
        "/repos/example/demo/" + segment + "/comments/99": current,
        "/repos/example/demo/issues/12": {"pull_request": {}},
        "/graphql": {
            "data": {
                "node": {
                    "body": current["body"],
                    "updatedAt": VERSION,
                    "lastEditedAt": VERSION if action == "edited" else None,
                    "editor": {"databaseId": 42} if action == "edited" else None,
                }
            }
        },
    }
    monkeypatch.setattr(api, "call", lambda ctx, path, **kw: docs[path])
    with pytest.raises(RwError):
        api.activity(None, json.dumps(ref))


@pytest.mark.parametrize("kind", ["issue", "review"])
def test_created_comment_rejects_later_editor_even_if_body_and_second_unchanged(monkeypatch, kind):
    api = load()
    with pytest.raises(RwError):
        api.bind_comment(
            comment(),
            reference(kind),
            kind,
            {
                "body": comment()["body"],
                "updatedAt": VERSION,
                "lastEditedAt": VERSION,
                "editor": {"databaseId": 43},
            },
            original_body=comment()["body"],
        )


def test_pr_read_rejects_base_moving_with_unchanged_head(monkeypatch):
    api = load("skills/github-comments", "read_snapshot")
    count = 0
    initial = {
        "number": 12,
        "head": {"sha": "a" * 40},
        "base": {"sha": "b" * 40},
        "changed_files": 0,
    }

    def call(ctx, path, **kw):
        nonlocal count
        if "/files?" in path:
            return []
        count += 1
        return initial if count == 1 else {**initial, "base": {"sha": "c" * 40}}

    monkeypatch.setattr(api, "call", call)
    ctx = SimpleNamespace(settings=SimpleNamespace(max_files=100, max_patch_characters=1000))
    with pytest.raises(RwError):
        api.read_pr(ctx, "example/demo", "12", "a" * 40)


def test_pr_read_rejects_initial_expected_base_and_final_file_count_change(monkeypatch):
    api = load("skills/github-comments", "read_snapshot_count")
    initial = {
        "number": 12,
        "head": {"sha": "a" * 40},
        "base": {"sha": "b" * 40},
        "changed_files": 0,
    }
    calls = 0

    def call(ctx, path, **kw):
        nonlocal calls
        if "/files?" in path:
            return []
        calls += 1
        return initial if calls == 1 else {**initial, "changed_files": 1}

    monkeypatch.setattr(api, "call", call)
    ctx = SimpleNamespace(settings=SimpleNamespace(max_files=100, max_patch_characters=1000))
    with pytest.raises(RwError):
        api.read_pr(ctx, "example/demo", "12", "a" * 40, "c" * 40)
    calls = 0
    with pytest.raises(RwError):
        api.read_pr(ctx, "example/demo", "12", "a" * 40, "b" * 40)


def test_comment_occurrence_guid_preserves_same_second_edits_and_duplicate_delivery():
    api = load()
    versions = []
    for index, action in [(1, "created"), (2, "edited"), (3, "edited")]:
        ref = {
            **reference("issue", action),
            "guid": "12345678-1234-1234-1234-12345678901" + str(index),
        }
        versions.append(
            api.envelope(comment(), ref, "issue", "42", "8", "review-bot[bot]")["version"]
        )
        assert (
            api.envelope(comment(), ref, "issue", "42", "8", "review-bot[bot]")["version"]
            == versions[-1]
        )
    assert len(set(versions)) == 3
