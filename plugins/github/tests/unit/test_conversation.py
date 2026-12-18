"""PR report lifecycle, ownership and retry behavior; no vendor network access."""

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from runwhen_capability.rwerrors import RwError

ROOT = Path(__file__).resolve().parents[2]
HEAD = "a" * 40
NEXT = "b" * 40
SUBJECT = {"type": "pull-request", "key": "example/demo/12"}


def load(monkeypatch):
    for key, value in {
        "GITHUB_INSTALLATION_ID": "5",
        "GITHUB_BOT_USER_ID": "8",
        "GITHUB_APP_ID": "3",
    }.items():
        monkeypatch.setenv(key, value)
    path = ROOT / "conversations/pull-request/lib/pr_conversation.py"
    monkeypatch.syspath_prepend(str(path.parent))
    spec = importlib.util.spec_from_file_location("pr_conversation", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Vendor:
    """Synthetic GitHub responses recorded through the real ctx.run API."""

    def __init__(self):
        self.settings = SimpleNamespace(max_status_pages=2, max_check_pages=2)
        self.head, self.state, self.locked = HEAD, "open", False
        self.repo = "example/demo"
        self.comments, self.checks, self.reviews, self.inline = [], [], [], []
        self.calls, self.writes = [], []
        self.fail_after = None
        self.moved_on_inventory = False

    def run(self, argv, **kwargs):
        method = argv[argv.index("-X") + 1]
        url = next(a for a in argv if a.startswith("https://api.github.com/"))
        body = json.loads(argv[argv.index("--data") + 1]) if "--data" in argv else None
        path = urlsplit(url).path
        if method == "GET":
            if path.endswith("/pulls/12"):
                doc = {
                    "number": 12,
                    "state": self.state,
                    "locked": self.locked,
                    "head": {"sha": self.head},
                    "base": {"repo": {"full_name": self.repo}},
                }
            elif "/commits/" in path:
                revision = path.split("/commits/")[1].split("/")[0]
                check_name = parse_qs(urlsplit(url).query).get("check_name", [None])[0]
                values = [
                    c
                    for c in self.checks
                    if c["head_sha"] == revision and (check_name is None or c["name"] == check_name)
                ]
                doc = {"check_runs": values, "total_count": len(values)}
            elif path.endswith("/issues/12/comments"):
                doc = self.comments
                if self.moved_on_inventory:
                    self.head = NEXT
            elif path.endswith("/pulls/12/reviews"):
                doc = self.reviews
            elif "/reviews/" in path and path.endswith("/comments"):
                rid = int(path.split("/reviews/")[1].split("/")[0])
                doc = [c for c in self.inline if c.get("pull_request_review_id") == rid]
            elif path.endswith("/pulls/12/comments"):
                doc = self.inline
            elif "/pulls/comments/" in path:
                cid = int(path.rsplit("/", 1)[1])
                doc = next(c for c in self.inline if c["id"] == cid)
            else:
                raise AssertionError((method, path, body))
        elif "check-runs" in path:
            if method == "POST":
                doc = {"id": 200 + len(self.checks), "app": {"id": 3}, **body}
                self.checks.append(doc)
            else:
                doc = next(c for c in self.checks if str(c["id"]) == path.rsplit("/", 1)[1])
                doc.update(body)
        elif path.endswith("/reviews"):
            doc = {
                "id": 300 + len(self.reviews),
                "user": {"id": 8},
                "commit_id": body["commit_id"],
                "body": body["body"],
            }
            self.reviews.append(doc)
            for c in body["comments"]:
                self.inline.append(
                    {
                        **c,
                        "id": 400 + len(self.inline),
                        "user": {"id": 8},
                        "pull_request_review_id": doc["id"],
                        "pull_request_url": "https://api.github.com/repos/example/demo/pulls/12",
                    }
                )
        elif path.endswith("/replies"):
            root = int(path.split("/comments/")[1].split("/")[0])
            doc = {
                "id": 400 + len(self.inline),
                "user": {"id": 8},
                "in_reply_to_id": root,
                "body": body["body"],
                "pull_request_url": "https://api.github.com/repos/example/demo/pulls/12",
            }
            self.inline.append(doc)
        elif "comments" in path:
            if method == "POST":
                doc = {"id": 100 + len(self.comments), "user": {"id": 8}, **body}
                self.comments.append(doc)
            else:
                doc = next(c for c in self.comments if str(c["id"]) == path.rsplit("/", 1)[1])
                doc.update(body)
        else:
            raise AssertionError((method, path, body))
        response = SimpleNamespace(
            returncode=0, stdout=json.dumps(doc, separators=(",", ":")) + "\n200", stderr=""
        )
        self.calls.append({"argv": argv, "rc": 0, "stdout": response.stdout, "stderr": ""})
        if method != "GET":
            self.writes.append((method, path, body))
            if self.fail_after == len(self.writes):
                raise OSError("Ambiguous write")
        return response


def message(text="Review", kind="final", revision=HEAD, **extras):
    return {"text": text, "kind": kind, **({"revision": revision} if revision else {}), **extras}


def test_second_commit_reuses_author_comment_and_gets_own_check(monkeypatch):
    api, vendor = load(monkeypatch), Vendor()
    first = api.publish(vendor, SUBJECT, {}, message("First", outcome="success"), "first")
    vendor.head = NEXT
    api.publish(vendor, SUBJECT, first["state"], message("Second", revision=NEXT), "second")
    assert len(vendor.comments) == 1
    assert len(vendor.checks) == 2
    assert "Second" in vendor.comments[0]["body"]
    assert {c["head_sha"] for c in vendor.checks} == {HEAD, NEXT}
    assert vendor.checks[0]["name"] == "RunWhen review"
    assert first["state"] == {
        "installation": "5",
        "owner": "example",
        "repo": "demo",
        "number": "12",
    }


def test_late_old_final_settles_own_check_and_keeps_newer_comment(monkeypatch):
    api, vendor = load(monkeypatch), Vendor()
    api.publish(vendor, SUBJECT, {}, message("Old queued", "progress"), "old-progress")
    vendor.head = NEXT
    api.publish(vendor, SUBJECT, {}, message("New report", revision=NEXT), "new-final")
    latest = vendor.comments[0]["body"]
    api.publish(vendor, SUBJECT, {}, message("Old superseded", outcome="neutral"), "old-final")
    assert vendor.comments[0]["body"] == latest
    assert vendor.checks[0]["conclusion"] == "neutral"
    assert vendor.checks[0]["status"] == "completed"


@pytest.mark.parametrize("outcome", ["success", "neutral", "cancelled"])
def test_final_conclusions_and_closed_pr(monkeypatch, outcome):
    api, vendor = load(monkeypatch), Vendor()
    vendor.state = "closed"
    api.publish(vendor, SUBJECT, {}, message(outcome=outcome), "final")
    assert vendor.checks[0]["conclusion"] == outcome
    assert len(vendor.comments) == 1


def test_no_revision_ignores_cached_head_and_only_posts_sticky(monkeypatch):
    api, vendor = load(monkeypatch), Vendor()
    api.publish(vendor, SUBJECT, {"headSha": NEXT}, message(revision=None), "final")
    assert len(vendor.comments) == 1
    assert not vendor.checks


def test_two_agents_have_distinct_comments_and_checks(monkeypatch):
    api, vendor = load(monkeypatch), Vendor()
    for name in ["Security", "Quality"]:
        api.publish(vendor, SUBJECT, {}, message(author={"id": name, "name": name}), name)
    assert len(vendor.comments) == len(vendor.checks) == 2
    assert {c["name"] for c in vendor.checks} == {
        "RunWhen review (Security)",
        "RunWhen review (Quality)",
    }


def test_queued_title_and_summary_link(monkeypatch):
    api, vendor = load(monkeypatch), Vendor()
    api.publish(
        vendor, SUBJECT, {}, message("Waiting", "progress", summary="Queued\nDetails"), "queued"
    )
    check = vendor.checks[0]
    assert check["status"] == "in_progress"
    assert check["output"]["title"] == "Queued"
    assert check["details_url"].endswith("#issuecomment-100")


@pytest.mark.parametrize("step", [1, 2])
def test_retry_after_each_ambiguous_write_posts_nothing_twice(monkeypatch, step):
    api, vendor = load(monkeypatch), Vendor()
    vendor.fail_after = step
    with pytest.raises(RwError):
        api.publish(vendor, SUBJECT, {}, message(), "final")
    vendor.fail_after = None
    api.publish(vendor, SUBJECT, {}, message(), "final")
    assert len(vendor.comments) == len(vendor.checks) == 1
    assert len(vendor.writes) == 2


def test_locked_pr_reports_through_check(monkeypatch):
    api, vendor = load(monkeypatch), Vendor()
    vendor.locked = True
    api.publish(vendor, SUBJECT, {}, message("Full finding text"), "locked")
    assert not vendor.comments
    assert "Full finding text" in vendor.checks[0]["output"]["text"]


def test_overlong_comment_discards_static_checks_before_findings(monkeypatch):
    api, vendor = load(monkeypatch), Vendor()
    text = (
        "Important finding\n<details><summary>Static checks</summary>"
        + "x" * 70000
        + "</details>\nOther finding"
    )
    api.publish(
        vendor, SUBJECT, {}, message(text, links={"continue": "https://example.org/run/1"}), "long"
    )
    body = vendor.comments[0]["body"]
    assert len(body) <= 65536
    assert "Important finding" in body and "Other finding" in body
    assert "Static checks" not in body
    assert "https://example.org/run/1" in body


def test_move_during_inventory_does_not_overwrite_sticky(monkeypatch):
    api, vendor = load(monkeypatch), Vendor()
    vendor.moved_on_inventory = True
    api.publish(vendor, SUBJECT, {}, message(), "late")
    assert not vendor.comments
    assert vendor.checks[0]["head_sha"] == HEAD


@pytest.mark.parametrize(
    "field,value", [("owner", "other"), ("repo", "other"), ("number", "13"), ("installation", "4")]
)
def test_partial_state_disagreement_refused_before_vendor_io(monkeypatch, field, value):
    api, vendor = load(monkeypatch), Vendor()
    with pytest.raises(RwError, match="another PR or installation"):
        api.publish(vendor, SUBJECT, {field: value}, message(), "wrong")
    assert not vendor.calls


def test_empty_state_connection_authorizes_repository_read(monkeypatch):
    api, vendor = load(monkeypatch), Vendor()
    monkeypatch.setattr(
        vendor, "run", lambda *a, **kw: SimpleNamespace(returncode=0, stdout="{}\n404", stderr="")
    )
    with pytest.raises(RwError):
        api.publish(vendor, SUBJECT, {}, message(), "outside")
    assert not vendor.writes


def review_api(monkeypatch):
    load(monkeypatch)
    import pr_review_delivery

    return pr_review_delivery


FINDINGS = [{"id": "finding-1", "path": "app.py", "line": 4, "body": "Handle the missing value"}]


@pytest.mark.parametrize("fail", [False, True])
def test_inline_review_retry_maps_comment_ids(monkeypatch, fail):
    api, vendor = review_api(monkeypatch), Vendor()
    if fail:
        vendor.fail_after = 1
        with pytest.raises(RwError):
            api.publish_review(vendor, SUBJECT, HEAD, "One finding", FINDINGS, "review")
    vendor.fail_after = None
    result = api.publish_review(vendor, SUBJECT, HEAD, "One finding", FINDINGS, "review")
    api.publish_review(vendor, SUBJECT, HEAD, "One finding", FINDINGS, "review")
    assert len(vendor.reviews) == len(vendor.inline) == 1
    assert result["findings"] == [
        {"id": "finding-1", "commentId": "400", "objectId": "5:review:example/demo:12:400"}
    ]


def test_clean_pass_posts_one_short_review(monkeypatch):
    api, vendor = review_api(monkeypatch), Vendor()
    api.publish_review(vendor, SUBJECT, HEAD, "No findings.", [], "clean")
    api.publish_review(vendor, SUBJECT, HEAD, "No findings.", [], "clean")
    assert len(vendor.reviews) == 1
    assert vendor.reviews[0]["body"].startswith("No findings.")
    assert not vendor.inline


@pytest.mark.parametrize("fail", [False, True])
def test_reply_retry_only_posts_once(monkeypatch, fail):
    api, vendor = review_api(monkeypatch), Vendor()
    api.publish_review(vendor, SUBJECT, HEAD, "One finding", FINDINGS, "review")
    replies = [{"commentId": "400", "text": "Resolved in the new commit."}]
    if fail:
        vendor.fail_after = 2
        with pytest.raises(RwError):
            api.reply_threads(vendor, SUBJECT, replies, "reply")
    vendor.fail_after = None
    result = api.reply_threads(vendor, SUBJECT, replies, "reply")
    api.reply_threads(vendor, SUBJECT, replies, "reply")
    assert len(vendor.inline) == 2
    assert result["objects"][0]["id"].endswith(":401")


@pytest.mark.parametrize("change", ["foreign-bot", "foreign-pr", "ordinary-comment"])
def test_reply_refuses_foreign_threads(monkeypatch, change):
    api, vendor = review_api(monkeypatch), Vendor()
    api.publish_review(vendor, SUBJECT, HEAD, "Finding", FINDINGS, "review")
    target = vendor.inline[0]
    if change == "foreign-bot":
        target["user"]["id"] = 9
    elif change == "foreign-pr":
        target["pull_request_url"] = "https://api.github.com/repos/example/demo/pulls/13"
    else:
        target["body"] = "Ordinary bot comment"
    before = len(vendor.writes)
    with pytest.raises(RwError):
        api.reply_threads(vendor, SUBJECT, [{"commentId": "400", "text": "Resolved"}], "reply")
    assert len(vendor.writes) == before


def test_failed_inline_review_does_not_prevent_full_neutral_final(monkeypatch):
    inline, vendor = review_api(monkeypatch), Vendor()
    conversation = load(monkeypatch)
    vendor.state = "closed"
    with pytest.raises(RwError):
        inline.publish_review(vendor, SUBJECT, HEAD, "One finding", FINDINGS, "inline")
    conversation.publish(
        vendor, SUBJECT, {}, message("Handle the missing value", outcome="neutral"), "final"
    )
    assert "Handle the missing value" in vendor.comments[0]["body"]
    assert vendor.checks[0]["conclusion"] == "neutral"


def test_progress_retry_does_not_regress_final_report_or_check(monkeypatch):
    api, vendor = load(monkeypatch), Vendor()
    api.publish(vendor, SUBJECT, {}, message("Queued", "progress"), "progress")
    api.publish(vendor, SUBJECT, {}, message("Finished", outcome="success"), "final")
    writes = len(vendor.writes)
    api.publish(vendor, SUBJECT, {}, message("Queued", "progress"), "progress")
    assert len(vendor.writes) == writes
    assert vendor.checks[0]["conclusion"] == "success"
    assert "Finished" in vendor.comments[0]["body"]


@pytest.mark.parametrize("author", [{"id": "agent"}, {"id": "agent", "name": "Renamed"}])
def test_author_display_name_changes_keep_one_check(monkeypatch, author):
    api, vendor = load(monkeypatch), Vendor()
    api.publish(
        vendor,
        SUBJECT,
        {},
        message("Working", "progress", author={"id": "agent", "name": "Original"}),
        "progress",
    )
    api.publish(vendor, SUBJECT, {}, message("Done", author=author), "final")
    assert len(vendor.checks) == len(vendor.comments) == 1
    assert vendor.checks[0]["status"] == "completed"


def test_blank_first_summary_line_has_nonempty_check_title(monkeypatch):
    api, vendor = load(monkeypatch), Vendor()
    api.publish(vendor, SUBJECT, {}, message(summary="\nDetails"), "final")
    assert vendor.checks[0]["output"]["title"] == "RunWhen review"


def test_inline_marker_identity_uses_distinct_tuples(monkeypatch):
    api, vendor = review_api(monkeypatch), Vendor()
    first = api.publish_review(
        vendor, SUBJECT, HEAD, "One finding", FINDINGS, "two", {"id": "agent:one"}
    )
    second = api.publish_review(
        vendor, SUBJECT, HEAD, "Another agent finding", FINDINGS, "one:two", {"id": "agent"}
    )
    assert len(vendor.reviews) == len(vendor.inline) == 2
    assert first["reviewId"] != second["reviewId"]
    assert first["findings"][0]["commentId"] != second["findings"][0]["commentId"]


def test_subject_key_uses_connector_ordered_fields(monkeypatch):
    api = load(monkeypatch)
    assert api.subject_identity({"type": "pull-request", "key": "example/demo/12"}, {})[:2] == (
        "example/demo",
        "12",
    )


def test_review_reply_refetches_authority_and_reconciles(monkeypatch):
    load(monkeypatch)
    monkeypatch.syspath_prepend(str(ROOT / "conversations/pull-request/lib"))
    import pr_reply

    calls = []
    posted = {
        "id": 100,
        "in_reply_to_id": 99,
        "user": {"id": 8},
        "html_url": "https://github.com/example/demo/pull/12#discussion_r100",
    }

    def call(ctx, path, **kwargs):
        calls.append((path, kwargs))
        if path.endswith("/pulls/comments/99"):
            return {
                "id": 99,
                "pull_request_url": "https://api.github.com/repos/example/demo/pulls/12",
            }
        return posted

    monkeypatch.setattr(pr_reply.github, "call", call)
    monkeypatch.setattr(pr_reply, "inventory", lambda *args: [])
    result = pr_reply.reply_conversation(
        None,
        {"type": "pull-request", "key": "example/demo/12"},
        {},
        {"kind": "final", "text": "Answer"},
        "reply/one",
        "99",
    )
    assert calls[-1][0] == "/repos/example/demo/pulls/12/comments/99/replies"
    assert result["objects"][0]["id"]


@pytest.mark.parametrize("code", ["permission_denied", "rate_limited", "internal"])
def test_review_reply_never_falls_back_after_unconfirmed_error(monkeypatch, code):
    load(monkeypatch)
    import pr_reply

    calls = []

    def call(ctx, path, **kwargs):
        calls.append(path)
        raise RwError(code, "Unable to refetch")

    monkeypatch.setattr(pr_reply.github, "call", call)
    with pytest.raises(RwError) as caught:
        pr_reply.reply_conversation(
            None, SUBJECT, {}, {"kind": "final", "text": "Answer"}, "reply/error", "99"
        )
    assert caught.value.code == code
    assert calls == ["/repos/example/demo/pulls/comments/99"]


def test_issue_reply_fallback_requires_confirmed_parent_pull_request(monkeypatch):
    load(monkeypatch)
    import pr_reply

    def call(ctx, path, **kwargs):
        if "/pulls/comments/" in path:
            raise RwError("not_found", "Not a review comment")
        return {"issue_url": "https://api.github.com/repos/example/demo/issues/13"}

    monkeypatch.setattr(pr_reply.github, "call", call)
    monkeypatch.setattr(
        pr_reply, "publish", lambda *args: pytest.fail("must refuse wrong PR before write")
    )
    with pytest.raises(RwError, match="another pull request"):
        pr_reply.reply_conversation(
            None, SUBJECT, {}, {"kind": "final", "text": "Answer"}, "reply/wrong-pr", "99"
        )


def test_issue_comment_reply_uses_report_after_confirming_parent(monkeypatch):
    load(monkeypatch)
    import pr_reply

    def call(ctx, path, **kwargs):
        if "/pulls/comments/" in path:
            raise RwError("not_found", "Not a review comment")
        return {"issue_url": "https://api.github.com/repos/example/demo/issues/12"}

    monkeypatch.setattr(pr_reply.github, "call", call)
    expected = {"objects": [{"id": "verified-pr-report"}]}
    monkeypatch.setattr(pr_reply, "publish", lambda *args: expected)
    assert (
        pr_reply.reply_conversation(
            None, SUBJECT, {}, {"kind": "final", "text": "Answer"}, "reply/issue", "99"
        )
        == expected
    )
