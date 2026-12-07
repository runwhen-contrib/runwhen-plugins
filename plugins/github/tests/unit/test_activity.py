from test_github import load


def test_review_filter_preserves_push_draft_and_base_gates():
    api = load()
    payload = {
        "event_type": "pull_request",
        "action": "opened",
        "draft": False,
        "base_ref": "main",
        "title": "feature",
        "body": "details",
    }
    assert (
        api.review_filter({"payload": payload}, True, True, False, ["main"], "", "")["decision"]
        == "accept"
    )
    assert (
        api.review_filter(
            {"payload": {**payload, "draft": True}}, True, True, False, ["main"], "", ""
        )["decision"]
        == "skip"
    )
    assert (
        api.review_filter(
            {"payload": {**payload, "action": "synchronize"}}, True, False, False, ["main"], "", ""
        )["decision"]
        == "skip"
    )
    assert (
        api.review_filter({"payload": payload}, True, True, False, ["release"], "", "")["decision"]
        == "skip"
    )
    assert (
        api.review_filter({"payload": payload}, False, True, False, [], "", "")["decision"]
        == "skip"
    )


def test_review_filter_accepts_addressed_comments_but_skips_chatter():
    api = load()
    payload = {"event_type": "issue_comment", "addressed_bot": True}
    assert (
        api.review_filter({"payload": payload}, False, False, False, [], "", "")["decision"]
        == "accept"
    )
    assert (
        api.review_filter(
            {"payload": {**payload, "addressed_bot": False}}, True, True, False, [], "", ""
        )["decision"]
        == "skip"
    )


def test_description_keyword_substitutes_only_for_auto_review():
    api = load()
    p = {
        "event_type": "pull_request",
        "action": "opened",
        "draft": False,
        "base_ref": "release/v1",
        "title": "feature",
        "body": "Please REVIEW this",
    }
    assert (
        api.review_filter({"payload": p}, False, True, False, ["release/*"], "", "review")[
            "decision"
        ]
        == "accept"
    )
    assert (
        api.review_filter({"payload": {**p, "draft": True}}, False, True, False, [], "", "review")[
            "decision"
        ]
        == "skip"
    )
    assert (
        api.review_filter({"payload": p}, False, True, False, [], "", "review", ["FEATURE"])[
            "decision"
        ]
        == "skip"
    )
    assert (
        api.review_filter(
            {"payload": {**p, "action": "ready_for_review", "draft": True}},
            True,
            True,
            False,
            [],
            "",
            "",
        )["decision"]
        == "accept"
    )


def test_pr_delivery_is_fenced_against_current_head_and_state(monkeypatch):
    import json
    from types import SimpleNamespace

    import pytest
    from runwhen_capability.rwerrors import RwError

    api = load()
    monkeypatch.setenv("GITHUB_INSTALLATION_ID", "5")
    stamp = "2026-12-07T12:00:00Z"
    pr = {
        "number": 12,
        "updated_at": stamp,
        "state": "open",
        "head": {"sha": "a" * 40},
        "base": {},
        "user": {"id": 42},
        "merged": False,
    }
    ref = {
        "guid": "12345678-1234-1234-1234-123456789012",
        "installation": "5",
        "event_type": "pull_request",
        "action": "opened",
        "repository_id": "7",
        "number": "12",
        "actor": "42",
        "version": stamp + ":opened:" + "a" * 40,
    }
    body = {
        "installation": {"id": 5},
        "repository": {"id": 7, "full_name": "example/demo"},
        "pull_request": pr,
        "sender": {"id": 42},
        "action": "opened",
    }
    monkeypatch.setattr(
        api, "_delivery", lambda ctx, value: {"event": "pull_request", "request": {"payload": body}}
    )
    current = dict(pr)
    monkeypatch.setattr(api, "call", lambda ctx, path: current)
    assert api.activity(SimpleNamespace(), json.dumps(ref))[0]["version"] == "opened:" + "a" * 40
    current = {**pr, "head": {"sha": "b" * 40}}
    with pytest.raises(RwError):
        api.activity(SimpleNamespace(), json.dumps(ref))
    current = {**pr, "state": "closed"}
    with pytest.raises(RwError):
        api.activity(SimpleNamespace(), json.dumps(ref))


def test_stale_installation_suspend_and_unsuspend_are_rejected(monkeypatch):
    import json

    import pytest
    from runwhen_capability.rwerrors import RwError

    api = load()
    monkeypatch.setenv("GITHUB_INSTALLATION_ID", "5")
    guid = "12345678-1234-1234-1234-123456789012"

    def delivery(action):
        return {
            "event": "installation",
            "request": {
                "payload": {"action": action, "installation": {"id": 5}, "sender": {"id": 42}}
            },
        }

    ref = {
        "guid": guid,
        "version": guid,
        "installation": "5",
        "actor": "42",
        "event_type": "installation",
        "action": "suspend",
    }
    monkeypatch.setattr(api, "_delivery", lambda ctx, value: delivery(ref["action"]))
    monkeypatch.setattr(api, "call", lambda *a, **kw: {"id": 5, "suspended_at": None})
    with pytest.raises(RwError):
        api.activity(None, json.dumps(ref))
    ref["action"] = "unsuspend"
    monkeypatch.setattr(
        api, "call", lambda *a, **kw: {"id": 5, "suspended_at": "2026-12-07T00:00:00Z"}
    )
    with pytest.raises(RwError):
        api.activity(None, json.dumps(ref))
