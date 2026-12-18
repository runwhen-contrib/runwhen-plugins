"""GitHub documented API responses exercised with the real task SDK."""

import importlib.util
import json
from pathlib import Path

import pytest
from runwhen_capability.rwerrors import RwError
from runwhen_capability.testing import make_context, run_main, stub_commands

ROOT = Path(__file__).resolve().parents[2]
VERSION = "2026-12-07T12:00:00Z"


def load(item="events/github-activity", name="github_event"):
    path = ROOT / item / "lib" / "github_api.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def reference(kind="issue", action="created", actor="42"):
    return {
        "guid": "12345678-1234-1234-1234-123456789012",
        "repository": "example/demo",
        "repository_id": "7",
        "number": "12",
        "comment_id": "99",
        "installation": "5",
        "comment_kind": kind,
        "actor": actor,
        "action": action,
        "version": VERSION,
    }


def comment(**kw):
    return dict(
        id=99,
        node_id="NODE99",
        body="@review-bot[bot] review this",
        user={"id": 42},
        created_at=VERSION,
        updated_at=VERSION,
        issue_url="https://api.github.com/repos/example/demo/issues/12",
        pull_request_url="https://api.github.com/repos/example/demo/pulls/12",
        **kw,
    )


@pytest.mark.parametrize("kind", ["issue", "review"])
def test_binds_exact_comment_version_actor_subject(kind):
    api = load()
    result = api.bind_comment(
        comment(),
        reference(kind),
        kind,
        {"body": comment()["body"], "updatedAt": VERSION},
        original_body=comment()["body"],
    )
    assert result == "42"
    with pytest.raises(RwError):
        api.bind_comment(
            {**comment(), "updated_at": "2026-12-07T12:01:00Z"},
            reference(kind),
            kind,
            original_body=comment()["body"],
        )
    with pytest.raises(RwError):
        api.bind_comment(
            {**comment(), "user": {"id": 43}},
            reference(kind),
            kind,
            {"body": comment()["body"], "updatedAt": VERSION},
            original_body=comment()["body"],
        )


def test_edited_comment_binds_editor_not_author():
    api = load()
    ref = reference(action="edited", actor="43")
    edited = {
        "editor": {"databaseId": 43},
        "lastEditedAt": VERSION,
        "updatedAt": VERSION,
        "body": comment()["body"],
    }
    assert (
        api.bind_comment(comment(), ref, "issue", edited, original_body=comment()["body"]) == "43"
    )
    with pytest.raises(RwError):
        api.bind_comment(
            comment(),
            ref,
            "issue",
            {**edited, "editor": {"databaseId": 42}},
            original_body=comment()["body"],
        )
    with pytest.raises(RwError):
        api.bind_comment(
            comment(),
            ref,
            "issue",
            {**edited, "body": "concurrently changed"},
            original_body=comment()["body"],
        )
    with pytest.raises(RwError):
        api.bind_comment(comment(), ref, "issue", original_body=comment()["body"])


def test_event_kind_self_and_distinct_comment_kinds():
    api = load()
    ref = reference()
    issue = api.envelope(comment(), ref, "issue", "42", "8", "review-bot[bot]")
    review = api.envelope(comment(), reference("review"), "review", "42", "8", "review-bot[bot]")
    assert issue["version"] == VERSION + ":issue:99:" + ref["guid"]
    assert review["version"] != issue["version"]
    assert issue["subject"] == {"type": "pull-request", "key": "example/demo/12"}
    assert issue["actor"] == {"authority": "5", "id": "42"}
    assert issue["payload"]["addressed_bot"] is True
    assert issue["kind"] == "created"
    assert (
        api.envelope(comment(), reference(action="edited"), "issue", "42", "8", "review-bot[bot]")[
            "kind"
        ]
        == "updated"
    )
    own = api.envelope({**comment(), "user": {"id": 8}}, ref, "issue", "8", "8", "review-bot[bot]")
    assert own["self"] is True and own["payload"]["text"] == ""


def test_mention_uses_whole_login():
    api = load()
    ref = reference()
    assert not api.envelope(
        {**comment(), "body": "@review-bot[bot]-other hi"},
        ref,
        "issue",
        "42",
        "8",
        "review-bot[bot]",
    )["payload"]["addressed_bot"]


@pytest.mark.parametrize(
    "bad", ["../bad", "owner/repo?token=x", "owner/repo/extra", "https://evil/repo"]
)
def test_repository_rejects_path_and_url_injection(bad):
    with pytest.raises(RwError):
        load().repository(bad)


def test_refetch_rechecks_repo_id_and_excludes_issue(monkeypatch):
    api = load()
    monkeypatch.setenv("GITHUB_INSTALLATION_ID", "5")
    monkeypatch.setenv("GITHUB_BOT_USER_ID", "8")
    monkeypatch.setenv("GITHUB_BOT_LOGIN", "review-bot[bot]")
    responses = {
        "/repos/example/demo": {"id": 7, "full_name": "example/demo"},
        "/repos/example/demo/issues/comments/99": comment(),
        "/repos/example/demo/issues/12": {"number": 12},
        "/repos/example/demo/pulls/12": {
            "number": 12,
            "head": {"sha": "a" * 40},
            "base": {"sha": "b" * 40},
        },
        "/graphql": {"data": {"node": {"body": comment()["body"], "updatedAt": VERSION}}},
    }
    monkeypatch.setattr(api, "call", lambda ctx, path, **kw: responses[path])
    assert api.refetch(None, json.dumps(reference()), "issue", comment()) == []
    responses["/repos/example/demo/issues/12"] = {"number": 12, "pull_request": {"url": "present"}}
    assert api.refetch(None, json.dumps(reference()), "issue", comment())[0]["actor"]["id"] == "42"
    responses["/repos/example/demo"]["id"] = 9
    with pytest.raises(RwError):
        api.refetch(None, json.dumps(reference()), "issue", comment())


def test_write_timeout_is_ambiguous_and_does_not_retry():
    api = load("skills/github-comments", "github_write")
    argv = api.argv("/repos/example/demo/issues/12/comments", method="POST", body={"body": "hi"})
    with make_context(resource={"path": "github/demo"}) as tc:
        stub_commands(tc, {tuple(argv): (28, "", "timeout")})
        result = run_main(
            lambda ctx: api.call(
                ctx,
                "/repos/example/demo/issues/12/comments",
                method="POST",
                body={"body": "hi"},
                write=True,
            ),
            tc,
        )
        assert result["status"] == "failed"
        assert "ambiguous" in tc.errors[0]["message"]


def test_write_updates_only_own_same_kind_ledger_object(monkeypatch):
    api = load("skills/github-comments", "github_write")
    monkeypatch.setenv("GITHUB_BOT_USER_ID", "8")
    monkeypatch.setenv("GITHUB_INSTALLATION_ID", "5")
    monkeypatch.setattr(api, "call", lambda *args, **kw: {**comment(), "user": {"id": 42}})
    with pytest.raises(RwError):
        api.update(None, "5:issue:example/demo:12:99", "replacement")


def test_auth_rejects_identity_mismatch_and_does_not_output_private_key(tmp_path):
    path = ROOT / "connectors/github/auth/app.py"
    spec = importlib.util.spec_from_file_location("github_auth", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    (tmp_path / "privateKey").write_text("not a PEM key")
    with pytest.raises(ValueError):
        module.inputs(
            {
                "RW_AUTH_REF_DIR": str(tmp_path),
                "RW_AUTH_INPUT_APP_ID": "3",
                "RW_AUTH_INPUT_INSTALLATION_ID": "5",
                "RW_AUTH_INPUT_EVENT_IDENTITY": '{"authority":"6","botUserId":"8"}',
            }
        )


def test_read_pr_binds_requested_head_and_bounds_patch(monkeypatch):
    api = load("skills/github-comments", "github_read")
    docs = {
        "/repos/example/demo/pulls/12": {
            "number": 12,
            "title": "review",
            "body": "details",
            "head": {"sha": "a" * 40},
            "base": {"sha": "b" * 40},
            "changed_files": 1,
        },
        "/repos/example/demo/pulls/12/files?per_page=100&page=1": [
            {
                "filename": "app.py",
                "status": "modified",
                "additions": 1,
                "deletions": 0,
                "patch": "x" * 25,
            }
        ],
    }
    monkeypatch.setattr(api, "call", lambda ctx, path, **kw: docs[path])

    class Settings:
        max_files = 100
        max_patch_characters = 10

    class Context:
        settings = Settings()

    out = api.read_pr(Context(), "example/demo", "12", "a" * 40)["pullRequest"]
    assert out["headSha"] == "a" * 40
    assert out["files"][0]["patch"] == "x" * 10
    assert out["complete"] is False
    with pytest.raises(RwError):
        api.read_pr(Context(), "example/demo", "12", "c" * 40)


def test_working_status_preserves_review_thread_kind(monkeypatch):
    from types import SimpleNamespace

    api = load("skills/github-comments", "status_api")
    monkeypatch.setenv("GITHUB_INSTALLATION_ID", "5")
    monkeypatch.setenv("GITHUB_BOT_USER_ID", "8")
    written = []

    def call(ctx, path, **kw):
        if kw.get("write"):
            written.append(path)
            return {"id": 100}
        if path.endswith("/pulls/12"):
            return {
                "number": 12,
                "state": "open",
                "head": {"sha": "a" * 40},
                "base": {"sha": "b" * 40},
            }
        if path.endswith("/pulls/comments/99"):
            return {
                "id": 99,
                "in_reply_to_id": 98,
                "pull_request_url": "https://api.github.com/repos/example/demo/pulls/12",
            }
        return []

    monkeypatch.setattr(api, "call", call)
    context = SimpleNamespace(settings=SimpleNamespace(max_status_pages=2))
    source = {
        "payload": {
            "installation": "5",
            "repository": "example/demo",
            "number": "12",
            "comment_kind": "review",
            "comment_id": "99",
            "head_sha": "a" * 40,
            "base_sha": "b" * 40,
        }
    }
    api.working_status(context, source, {"runId": 11, "episodeId": 22, "sequence": 1})
    assert written == ["/repos/example/demo/pulls/12/comments/98/replies"]
    with pytest.raises(RwError):
        api.working_status(
            context,
            {"payload": {"installation": "6"}},
            {"runId": 11, "episodeId": 22, "sequence": 1},
        )


def test_only_verified_bot_login_addresses_bot():
    api = load()
    for text, expected in [
        ("@review-bot please review", False),
        ("@review-bot[bot] please review", True),
        ("@review-bot-other please review", False),
    ]:
        result = api.envelope(
            {**comment(), "body": text}, reference(), "issue", "42", "8", "review-bot[bot]"
        )
        assert result["payload"]["addressed_bot"] is expected
