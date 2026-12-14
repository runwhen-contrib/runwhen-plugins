import importlib.util
import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from runwhen_capability import RwError

ROOT = Path(__file__).resolve().parents[2] / "events/servicenow-work-note"
SPEC = importlib.util.spec_from_file_location("snow_journal", ROOT / "lib/snow_journal.py")
journal = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(journal)
TICKET = "a" * 32
USER = "b" * 32
NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


def row(n=1, text="@runwhen investigate", created="2026-12-07 11:59:30"):
    return {
        "sys_id": f"{n:032x}",
        "name": "incident",
        "element": "work_notes",
        "element_id": TICKET,
        "value": text,
        "sys_created_on": created,
        "sys_created_by": "engineer",
    }


def ticket(group="Operations"):
    return {
        "sys_id": TICKET,
        "number": "INC1001",
        "short_description": "Synthetic issue",
        "state": {"value": "2", "display_value": "In Progress"},
        "assignment_group": {"value": "c" * 32, "display_value": group},
        "priority": "2",
        "category": "software",
    }


class Ctx:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def now(self):
        return NOW

    def run(self, argv, **kwargs):
        self.calls.append(argv)
        rows, total, status = self.responses.pop(0)
        return SimpleNamespace(
            returncode=0,
            stderr="",
            stdout=(
                f"HTTP/1.1 {status} OK\r\nX-Total-Count: {total}\r\n\r\n"
                + json.dumps({"result": rows})
                + f"\n{status}"
            ),
        )


def cursor():
    return journal.encode_cursor({"watermark": "2026-12-07 11:59:00"})


def responses(rows, group="Operations", users=None):
    result = [(rows, len(rows), 200)]
    for _ in rows:
        result.extend(
            [
                ([ticket(group)], 1, 200),
                (
                    users if users is not None else [{"sys_id": USER, "user_name": "engineer"}],
                    len(users) if users is not None else 1,
                    200,
                ),
            ]
        )
    return result


def poll(ctx, saved=None, **kwargs):
    kwargs.setdefault("bot_user_id", USER)
    return journal.poll(ctx, saved or cursor(), instance="https://demo.service-now.com", **kwargs)


def test_journal_identity_and_failed_commit_retry_are_stable():
    # Simulate the caller retaining its old committed cursor after persistence
    # fails. This verifies plugin replay, not a database transaction rollback.
    committed_cursor = cursor()
    first = poll(Ctx(responses([row()])), committed_cursor)

    def commit(_events, _next_cursor):
        raise RuntimeError("simulated persistence failure before cursor commit")

    with pytest.raises(RuntimeError):
        commit(*first)
    assert committed_cursor == cursor()
    retry = poll(Ctx(responses([row()])), committed_cursor)
    assert first == retry
    event = first[0][0]
    assert event["version"] == "2026-12-07 11:59:30#" + "0" * 31 + "1"
    assert event["actor"] == {"authority": "demo.service-now.com", "id": USER}
    assert event["self"] is False
    assert event["kind"] == "created"
    assert event["subject"]["key"] == "demo.service-now.com/" + TICKET
    assert event["payload"]["keyFields"] == {"instance": "demo.service-now.com", "sys_id": TICKET}


def test_equal_timestamps_continue_bounded_pages():
    ctx = Ctx([([row(1), row(2)], 3, 200)] + responses([row(1), row(2)])[1:])
    events, saved = poll(ctx, page_size=2, max_pages=1)
    assert len(events) == 2
    state = json.loads(saved)
    assert state["scan"]["last"] == ["2026-12-07 11:59:30", f"{2:032x}"]
    ctx = Ctx([([row(3)], 1, 200)] + responses([row(3)])[1:])
    later, saved = poll(ctx, saved, page_size=2, max_pages=1)
    assert later[0]["payload"]["journal"]["sys_id"] == f"{3:032x}"
    assert json.loads(saved) == {"watermark": "2026-12-07 12:00:00"}


def test_acl_empty_positive_count_fails_closed():
    with pytest.raises(RwError) as exc:
        poll(Ctx([([], 3, 200)]), page_size=2, max_pages=1)
    assert exc.value.code == "permission_denied"


def test_acl_short_nonempty_page_does_not_complete_scan():
    events, saved = poll(
        Ctx([([row(1)], 2, 200)] + responses([row(1)])[1:]), page_size=2, max_pages=1
    )
    assert len(events) == 1
    assert json.loads(saved)["scan"]["last"] == ["2026-12-07 11:59:30", f"{1:032x}"]


@pytest.mark.parametrize(
    "users",
    [
        [],
        [{"sys_id": USER, "user_name": "engineer"}] * 2,
        [{"sys_id": USER, "user_name": "someone-else"}],
    ],
)
def test_actor_resolution_fails_closed(users):
    with pytest.raises(RwError):
        poll(Ctx(responses([row()], users=users)))


def test_acl_denial_and_missing_count_fail_closed():
    with pytest.raises(RwError):
        poll(Ctx([([], 0, 403)]))

    class NoCount(Ctx):
        def run(self, argv, **kwargs):
            return SimpleNamespace(
                returncode=0, stderr="", stdout='HTTP/1.1 200 OK\r\n\r\n{"result": []}\n200'
            )

    with pytest.raises(RwError):
        poll(NoCount([]))


def test_overlap_boundary_and_late_visibility():
    ctx = Ctx(responses([row(created="2026-12-07 11:57:00")]))
    events, _ = poll(ctx)
    assert len(events) == 1
    assert (
        "sys_created_on%3E%3D2026-12-07+11%3A57%3A00"
        in ctx.calls[0][ctx.calls[0].index("--expand-url") + 1]
    )


def test_late_visibility_after_successful_empty_scan():
    _, committed = poll(Ctx([([], 0, 200)]))
    assert json.loads(committed) == {"watermark": "2026-12-07 12:00:00"}
    later = Ctx(responses([row(9, created="2026-12-07 11:59:45")]))
    later.now = lambda: datetime(2026, 12, 7, 12, 1, tzinfo=UTC)
    events, next_cursor = poll(later, committed)
    assert len(events) == 1
    assert events[0]["version"] == "2026-12-07 11:59:45#00000000000000000000000000000009"
    retry = Ctx(responses([row(9, created="2026-12-07 11:59:45")]))
    retry.now = later.now
    assert poll(retry, committed) == (events, next_cursor)


@pytest.mark.parametrize(
    "instance", ["https://demo.service-now.com:bad", "https://[bad", "http://demo.service-now.com"]
)
def test_invalid_instance_url_is_structured_error(instance):
    with pytest.raises(RwError):
        journal.poll(Ctx([]), cursor(), instance=instance)


def test_current_assignment_group_is_joined():
    first, _ = poll(Ctx(responses([row()], group="Old group")))
    later, _ = poll(Ctx(responses([row()], group="New group")))
    assert first[0]["version"] == later[0]["version"]
    assert later[0]["match"]["assignment_group"] == "New group"


def test_bot_and_human_same_principal_stay_distinct():
    import hashlib

    text = "Investigated"
    marked = (
        text
        + "\n\n[runwhen-work-note:"
        + "d" * 64
        + ":"
        + hashlib.sha256(text.encode()).hexdigest()
        + "]"
    )
    events, _ = poll(Ctx(responses([row(1, marked), row(2, "human follow-up")])), bot_user_id=USER)
    assert [event["self"] for event in events] == [True, False]
    assert events[0]["payload"]["journal"]["value"] == ""
    assert events[1]["payload"]["journal"]["value"] == "human follow-up"


@pytest.mark.parametrize("bad", ["{}", '{"watermark":"2026-12-07 11:59:00^ORactive=true"}'])
def test_invalid_cursor_rejected(bad):
    with pytest.raises(RwError):
        poll(Ctx([]), bad)


def test_visible_comments_and_out_of_order_pages_fail_closed():
    comment = row()
    comment["element"] = "comments"
    for notes in ([comment], [row(2), row(1)]):
        with pytest.raises(RwError):
            poll(Ctx(responses(notes)))


def test_actor_query_injection_fails_before_directory_lookup():
    note = row()
    note["sys_created_by"] = "engineer^ORactive=true"
    ctx = Ctx(responses([note]))
    with pytest.raises(RwError):
        poll(ctx)
    assert len(ctx.calls) == 2


def test_invalid_marker_and_other_actor_do_not_count_as_self():
    bad = "human\n\n[runwhen-work-note:" + "d" * 64 + ":" + "e" * 64 + "]"
    events, _ = poll(Ctx(responses([row(1, bad)])), bot_user_id=USER)
    assert events[0]["self"] is False


def test_future_watermark_fails_closed():
    with pytest.raises(RwError):
        poll(Ctx([]), journal.encode_cursor({"watermark": "2026-12-07 12:01:00"}))


def test_missing_bot_identity_fails_closed_even_on_bootstrap():
    with pytest.raises(RwError):
        journal.poll(Ctx([]), "", instance="https://demo.service-now.com")


def test_missing_ticket_context_fails_closed():
    hidden = ticket()
    del hidden["assignment_group"]
    ctx = Ctx(
        [
            ([row()], 1, 200),
            ([hidden], 1, 200),
            ([{"sys_id": USER, "user_name": "engineer"}], 1, 200),
        ]
    )
    with pytest.raises(RwError):
        poll(ctx)


def test_keyset_survives_deleted_rows_during_long_backlog():
    old = journal.encode_cursor({"watermark": "2026-12-07 10:00:00"})
    a, b = row(1, created="2026-12-07 10:00:00"), row(2, created="2026-12-07 10:01:00")
    ctx = Ctx([([a, b], 4, 200)] + responses([a, b])[1:])
    _, saved = poll(ctx, old, page_size=2, max_pages=1)
    c, d = row(3, created="2026-12-07 10:02:00"), row(4, created="2026-12-07 10:03:00")
    ctx = Ctx([([c, d], 2, 200)] + responses([c, d])[1:])
    events, _ = poll(ctx, saved, page_size=2, max_pages=1)
    assert [event["payload"]["journal"]["sys_id"] for event in events] == [f"{3:032x}", f"{4:032x}"]
    from urllib.parse import parse_qs, urlsplit

    params = parse_qs(urlsplit(ctx.calls[0][ctx.calls[0].index("--expand-url") + 1]).query)
    assert params["sysparm_offset"] == ["0"]
    branches = params["sysparm_query"][0].split("^NQ")
    assert len(branches) == 2
    for branch in branches:
        assert "name=incident^element=work_notes^sys_created_on>=2026-12-07 09:58:00" in branch
        assert "sys_created_on<=2026-12-07 12:00:00" in branch
    assert "sys_created_on>2026-12-07 10:01:00" in branches[0]
    assert "sys_created_on=2026-12-07 10:01:00^sys_id>" + f"{2:032x}" in branches[1]


@pytest.mark.parametrize(
    ("rc", "stderr", "code"),
    [
        (2, "variable expansion secret", "permission_denied"),
        (28, "secret", "timeout"),
        (127, "secret", "dependency"),
        (7, "secret", "unreachable"),
    ],
)
def test_curl_failure_classification(rc, stderr, code):
    class Failed(Ctx):
        def run(self, argv, **kwargs):
            return SimpleNamespace(returncode=rc, stderr=stderr, stdout="")

    with pytest.raises(RwError) as exc:
        poll(Failed([]))
    assert exc.value.code == code
    assert "secret" not in str(exc.value)


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (400, "invalid_input"),
        (405, "invalid_input"),
        (422, "invalid_input"),
        (404, "not_found"),
        (401, "permission_denied"),
        (403, "permission_denied"),
        (429, "rate_limited"),
        (500, "unreachable"),
    ],
)
def test_http_failure_classification(status, code):
    with pytest.raises(RwError) as exc:
        poll(Ctx([([], 0, status)]))
    assert exc.value.code == code
