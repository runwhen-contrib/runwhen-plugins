"""Conversation posts reconcile both vendor objects before retrying a partial write."""

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest
from runwhen_capability.rwerrors import RwError

ROOT = Path(__file__).resolve().parents[2]
HEAD = "a" * 40


def load(monkeypatch):
    monkeypatch.setenv("GITHUB_INSTALLATION_ID", "5")
    monkeypatch.setenv("GITHUB_BOT_USER_ID", "8")
    monkeypatch.setenv("GITHUB_APP_ID", "3")
    path = ROOT / "conversations/pull-request/lib/pr_conversation.py"
    monkeypatch.syspath_prepend(str(path.parent))
    spec = importlib.util.spec_from_file_location("pr_conversation", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def vendor(monkeypatch, api):
    comments, checks, writes = [], [], []

    def call(ctx, path, **kw):
        if path.endswith("/pulls/12"):
            return {
                "number": 12,
                "state": "open",
                "head": {"sha": HEAD},
                "base": {"repo": {"full_name": "example/demo"}},
            }
        if "comments?" in path:
            return comments, {}
        if "/commits/" in path:
            return {"check_runs": checks, "total_count": len(checks)}
        if kw.get("write"):
            writes.append((path, kw["method"], kw["body"]))
            if "comments" in path:
                doc = {"id": 100, "user": {"id": 8}, "body": kw["body"]["body"]}
                comments[:] = [doc]
            else:
                doc = {
                    **(checks[0] if checks else {}),
                    "id": 200,
                    "app": {"id": 3},
                    "head_sha": HEAD,
                    **kw["body"],
                }
                checks[:] = [doc]
            return doc
        pytest.fail(path)

    monkeypatch.setattr(api.github, "call", call)
    return comments, checks, writes


def test_open_then_post_and_update_reuse_sticky_and_check(monkeypatch):
    api = load(monkeypatch)
    comments, checks, writes = vendor(monkeypatch, api)
    ctx = SimpleNamespace(settings=SimpleNamespace(max_status_pages=2, max_check_pages=2))
    opened = api.open_conversation(
        ctx,
        {"owner": "example", "repo": "demo", "number": "12"},
        {"text": "Reviewing", "kind": "progress"},
        "open-1",
    )
    assert opened["subject"] == {"type": "pull-request", "key": "example/demo#12"}
    posted = api.publish(
        ctx, opened["subject"], opened["state"], {"text": "One finding", "kind": "final"}, "final-1"
    )
    assert len(comments) == len(checks) == 1
    assert [w[1] for w in writes] == ["POST", "POST", "PATCH", "PATCH"]
    assert "One finding" in comments[0]["body"]
    assert checks[0]["conclusion"] == "neutral"
    assert {v["kind"] for v in posted["objects"]} == {"github/comment", "github/check-run"}
    api.publish(
        ctx, opened["subject"], opened["state"], {"text": "One finding", "kind": "final"}, "final-1"
    )
    assert len(writes) == 4  # exact retry reconciles both objects


def test_partial_write_retry_recovers_without_duplicate_comment(monkeypatch):
    api = load(monkeypatch)
    comments, checks, writes = vendor(monkeypatch, api)
    original = api.github.call
    first = True

    def fail_check(ctx, path, **kw):
        nonlocal first
        if path.endswith("/check-runs") and kw.get("write") and first:
            first = False
            raise RwError("internal", "Ambiguous vendor outcome")
        return original(ctx, path, **kw)

    monkeypatch.setattr(api.github, "call", fail_check)
    ctx = SimpleNamespace(settings=SimpleNamespace(max_status_pages=2, max_check_pages=2))
    target = {"owner": "example", "repo": "demo", "number": "12"}
    message = {"text": "Reviewing", "kind": "progress"}
    with pytest.raises(RwError):
        api.open_conversation(ctx, target, message, "open-1")
    api.open_conversation(ctx, target, message, "open-1")
    assert len(comments) == len(checks) == 1
    assert sum("comments" in p and method == "POST" for p, method, _ in writes) == 1


def test_subject_and_installation_fences_before_vendor_io(monkeypatch):
    api = load(monkeypatch)
    monkeypatch.setattr(api.github, "call", lambda *a, **k: pytest.fail("No vendor calls"))
    state = {
        "installation": "4",
        "owner": "example",
        "repo": "demo",
        "number": "12",
        "headSha": HEAD,
    }
    with pytest.raises(RwError):
        api.publish(
            None,
            {"type": "pull-request", "key": "example/demo#12"},
            state,
            {"text": "x", "kind": "final"},
            "op",
        )


def test_closed_or_stale_pr_never_writes(monkeypatch):
    api = load(monkeypatch)
    comments, checks, writes = vendor(monkeypatch, api)
    original = api.github.call

    def closed(ctx, path, **kw):
        if path.endswith("/pulls/12"):
            return {
                "number": 12,
                "state": "closed",
                "head": {"sha": HEAD},
                "base": {"repo": {"full_name": "example/demo"}},
            }
        return original(ctx, path, **kw)

    monkeypatch.setattr(api.github, "call", closed)
    ctx = SimpleNamespace(settings=SimpleNamespace(max_status_pages=2, max_check_pages=2))
    with pytest.raises(RwError):
        api.open_conversation(
            ctx,
            {"owner": "example", "repo": "demo", "number": "12"},
            {"text": "Review", "kind": "progress"},
            "open-1",
        )
    assert not writes


def test_subject_key_refuses_mismatched_pr(monkeypatch):
    api = load(monkeypatch)
    monkeypatch.setattr(api.github, "call", lambda *a, **k: pytest.fail("No vendor calls"))
    state = {
        "installation": "5",
        "owner": "example",
        "repo": "demo",
        "number": "12",
        "headSha": HEAD,
    }
    with pytest.raises(RwError):
        api.publish(
            None,
            {"type": "pull-request", "key": "example/other#12"},
            state,
            {"text": "x", "kind": "final"},
            "op",
        )


def test_open_uses_vendor_canonical_repository_casing(monkeypatch):
    api = load(monkeypatch)
    comments, checks, writes = vendor(monkeypatch, api)
    original = api.github.call

    def canonical(ctx, path, **kw):
        if path.endswith("/pulls/12"):
            return {
                "number": 12,
                "state": "open",
                "head": {"sha": HEAD},
                "base": {"repo": {"full_name": "Example/Demo"}},
            }
        return original(ctx, path, **kw)

    monkeypatch.setattr(api.github, "call", canonical)
    ctx = SimpleNamespace(settings=SimpleNamespace(max_status_pages=2, max_check_pages=2))
    opened = api.open_conversation(
        ctx,
        {"owner": "example", "repo": "demo", "number": "12"},
        {"text": "Reviewing", "kind": "progress"},
        "open-1",
    )
    assert (opened["owner"], opened["repo"]) == ("Example", "Demo")
    assert opened["subject"]["key"] == "Example/Demo#12"
    assert opened["state"]["owner"] == "Example"
    assert all(path.startswith("/repos/Example/Demo/") for path, _, _ in writes)


def test_check_retry_ignores_vendor_owned_output_metadata(monkeypatch):
    api = load(monkeypatch)
    comments, checks, writes = vendor(monkeypatch, api)
    ctx = SimpleNamespace(settings=SimpleNamespace(max_status_pages=2, max_check_pages=2))
    opened = api.open_conversation(
        ctx,
        {"owner": "example", "repo": "demo", "number": "12"},
        {"text": "Reviewing", "kind": "progress"},
        "open-1",
    )
    checks[0]["output"].update(
        annotations_count=0,
        annotations_url="https://api.github.com/repos/example/demo/check-runs/200/annotations",
    )
    before = len(writes)
    api.publish(
        ctx, opened["subject"], opened["state"], {"text": "Reviewing", "kind": "progress"}, "open-1"
    )
    assert len(writes) == before


@pytest.mark.parametrize("inventory", ["comments", "checks"])
@pytest.mark.parametrize("change", ["closed", "new-head"])
def test_refetch_before_each_write_fences_changes_during_inventory(monkeypatch, inventory, change):
    api = load(monkeypatch)
    comments, checks, writes = vendor(monkeypatch, api)
    original = api.github.call
    changed = False

    def changing(ctx, path, **kw):
        nonlocal changed
        if path.endswith("/pulls/12") and changed:
            return {
                "number": 12,
                "state": "closed" if change == "closed" else "open",
                "head": {"sha": "c" * 40 if change == "new-head" else HEAD},
                "base": {"repo": {"full_name": "example/demo"}},
            }
        result = original(ctx, path, **kw)
        if (inventory == "comments" and "comments?" in path) or (
            inventory == "checks" and "/commits/" in path
        ):
            changed = True
        return result

    monkeypatch.setattr(api.github, "call", changing)
    ctx = SimpleNamespace(settings=SimpleNamespace(max_status_pages=2, max_check_pages=2))
    with pytest.raises(RwError):
        api.open_conversation(
            ctx,
            {"owner": "example", "repo": "demo", "number": "12"},
            {"text": "Reviewing", "kind": "progress"},
            "open-1",
        )
    assert len(writes) == (1 if inventory == "checks" else 0)
    assert not checks


def test_empty_state_uses_subject_and_current_head(monkeypatch):
    api = load(monkeypatch)
    comments, checks, writes = vendor(monkeypatch, api)
    ctx = SimpleNamespace(settings=SimpleNamespace(max_status_pages=2, max_check_pages=2))
    subject = {"type": "pull-request", "key": "example/demo#12"}
    posted = api.publish(ctx, subject, {}, {"text": "First reply", "kind": "final"}, "reply-1")
    assert posted["state"] == {
        "installation": "5",
        "owner": "example",
        "repo": "demo",
        "number": "12",
        "headSha": HEAD,
    }
    assert len(comments) == len(checks) == 1
    assert len(writes) == 2
    api.publish(ctx, subject, {}, {"text": "First reply", "kind": "final"}, "reply-1")
    assert len(writes) == 2


@pytest.mark.parametrize(
    "field,value", [("owner", "other"), ("repo", "other"), ("number", "13"), ("installation", "4")]
)
def test_partial_state_disagreement_refused_before_vendor_io(monkeypatch, field, value):
    api = load(monkeypatch)
    monkeypatch.setattr(api.github, "call", lambda *a, **k: pytest.fail("No vendor calls"))
    with pytest.raises(RwError):
        api.publish(
            None,
            {"type": "pull-request", "key": "example/demo#12"},
            {field: value},
            {"text": "Reply", "kind": "final"},
            "reply-1",
        )


def test_empty_state_refuses_repository_outside_connection(monkeypatch):
    api = load(monkeypatch)

    def denied(ctx, path, **kw):
        assert not kw.get("write")
        raise RwError("not_found", "GitHub object or installation unavailable")

    monkeypatch.setattr(api.github, "call", denied)
    with pytest.raises(RwError):
        api.publish(
            None,
            {"type": "pull-request", "key": "other/private#12"},
            {},
            {"text": "Reply", "kind": "final"},
            "reply-1",
        )


def test_empty_state_refuses_repository_redirect(monkeypatch):
    api = load(monkeypatch)
    vendor(monkeypatch, api)
    original = api.github.call

    def redirected(ctx, path, **kw):
        assert not kw.get("write")
        result = original(ctx, path, **kw)
        result["base"]["repo"]["full_name"] = "other/demo"
        return result

    monkeypatch.setattr(api.github, "call", redirected)
    with pytest.raises(RwError):
        api.publish(
            None,
            {"type": "pull-request", "key": "example/demo#12"},
            {},
            {"text": "Reply", "kind": "final"},
            "reply-1",
        )
