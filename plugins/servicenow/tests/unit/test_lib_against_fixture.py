"""The skills' lib against the fixture instance, through the real curl command lines: the paths a
recorded scenario cannot show (the connection's own user from SNOW_USERNAME, time windows, paging)."""

import base64
import os
import shutil
import subprocess
import threading
from types import SimpleNamespace
from datetime import UTC, datetime, timedelta
from urllib.parse import unquote

import pytest
import server
from snow_base import check as base_check
from snow_ticket_ops import client, filtering, polls, reads, records, writes

USER, PASSWORD = "rw-integration", "pw"


def curl_is_new_enough():
    if not shutil.which("curl"):
        return False
    first = subprocess.run(
        ["curl", "--version"], capture_output=True, text=True, check=False
    ).stdout.split()[1]
    return tuple(int(p) for p in first.split(".")[:2]) >= (8, 3)


pytestmark = pytest.mark.skipif(not curl_is_new_enough(), reason="needs curl 8.3+ (--expand-url)")


class Ctx:
    """What a task's ctx offers these functions, with ctx.run running the real curl."""

    def __init__(self, base, now=None):
        self.settings = SimpleNamespace(instance=base)
        self.env = {
            "SNOW_INSTANCE_URL": base,
            "SNOW_AUTH": "Basic " + base64.b64encode(f"{USER}:{PASSWORD}".encode()).decode(),
        }
        self.reference = now or datetime.now(UTC).replace(microsecond=0)
        self.errors = []
        self.calls = []

    def now(self):
        return self.reference

    def error(self, code, message, **kwargs):
        self.errors.append((code, message))

    def run(self, argv, timeout=None, check=None):
        self.calls.append(argv)
        return subprocess.run(
            argv,
            env={**os.environ, **self.env},
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )


@pytest.fixture
def instance(monkeypatch):
    env = {"BASIC_USER": USER, "BASIC_PASSWORD": PASSWORD, "ADMIN_TOKEN": "adm"}
    store, app = server.build(env)
    handler = type("H", (server.Handler,), {"app": app})
    httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, args=(0.01,), daemon=True).start()
    monkeypatch.delenv("SNOW_USERNAME", raising=False)
    monkeypatch.delenv("SNOW_INSTANCE_URL", raising=False)
    ctx = Ctx(f"http://127.0.0.1:{httpd.server_port}")
    ctx.store = store
    yield ctx
    httpd.shutdown()
    httpd.server_close()


def ago(ctx, **delta):
    return records.stamp(ctx.now() - timedelta(**delta))


def numbers(events):
    return [e["subject"]["external_id"] for e in events]


def test_the_credential_never_appears_in_a_command_line(instance):
    reads.get_incident(instance, "INC0010001")
    for argv in instance.calls:
        joined = " ".join(argv)
        assert "Basic " not in joined and "127.0.0.1" not in joined
        assert "{{SNOW_AUTH:trim}}" in joined and "{{SNOW_INSTANCE_URL:trim}}" in joined


def test_get_incident_has_display_values_and_the_journal_newest_first(instance):
    incident = reads.get_incident(instance, "INC0010001")
    assert (incident["state"], incident["priority"]) == ("In Progress", "2 - High")
    assert incident["assignment_group"] == "DB-Ops"
    assert incident["cmdb_ci"]["name"] == "prod-db-01"
    assert [e["element"] for e in incident["journal"]] == ["work_notes", "comments"]
    assert reads.get_incident(instance, incident["sys_id"])["number"] == "INC0010001"


def test_get_incident_not_found(instance):
    with pytest.raises(client.RwError) as info:
        reads.get_incident(instance, "INC9999999")
    assert info.value.code == "not_found"


def test_poll_first_call_reads_nothing_and_returns_now(instance):
    events, cursor = polls.poll_assigned(instance, "", 5)
    assert (events, cursor, instance.calls) == ([], records.stamp(instance.now()), [])


def test_poll_assigned_orders_events_oldest_first_and_sets_kind(instance):
    events, cursor = polls.poll_assigned(instance, ago(instance, days=2), 5)
    assert numbers(events) == ["INC0010001", "INC0010002"]  # INC0010003 is 8 days stale
    assert {e["kind"] for e in events} == {"created"}
    assert cursor == events[-1]["payload"]["sys_updated_on"]
    # the boundary record is read again, with the same version, which the platform dedupes
    again, same = polls.poll_assigned(instance, cursor, 5)
    assert (numbers(again), same) == ([numbers(events)[-1]], cursor)
    assert again[0]["version"] == events[-1]["version"]


GROUP = "a1000000000000000000000000000001"


def bulk(ctx, at, count, start=0):
    """`count` incidents with a group, all updated at `at`, inserted newest sys_id first."""
    when = records.stamp(at)
    for n in reversed(range(start, start + count)):
        ctx.store.create(
            "incident",
            {
                "sys_id": f"f{n:031x}",
                "short_description": f"bulk {n}",
                "assignment_group": GROUP,
                "sys_created_on": when,
                "sys_updated_on": when,
            },
            "import",
        )


def occurrence(event):
    """What the platform dedupes on: the subject and its version."""
    return event["subject"]["key"], event["version"]


def drain(ctx, cursor, max_pages, runs=10):
    """Every envelope of successive polls from `cursor`, until a run returns nothing new."""
    seen, cursors = [], [cursor]
    for _ in range(runs):
        events, cursor = polls.poll_assigned(ctx, cursor, max_pages)
        cursors.append(cursor)
        fresh = [e for e in events if occurrence(e) not in {occurrence(s) for s in seen}]
        seen += events
        if not fresh:
            return seen, cursors
    raise AssertionError(f"still delivering after {runs} runs: {cursors}")


def test_more_than_max_pages_of_incidents_in_one_second_all_arrive_once(instance):
    # A bulk update or import: 110 incidents share one sys_updated_on and maxPages reads 100.
    cursor = records.stamp(instance.now())
    bulk(instance, instance.now() + timedelta(minutes=1), 110)
    events, cursors = drain(instance, cursor, 1)
    delivered = [occurrence(e) for e in events]
    assert len(delivered) == len(set(delivered)) == 110  # every incident, each version once
    assert [len(polls.poll_assigned(instance, c, 1)[0]) for c in cursors[:3]] == [100, 10, 0]
    assert "|" in cursors[1] and cursors[1].endswith(f"f{99:031x}")


def test_a_cut_read_inside_the_cursors_own_second_moves_on(instance):
    # 95 incidents already delivered in the cursor's second, 10 newer ones: a read of 100 holds
    # the newer second back and must not end at the cursor's second again.
    first = instance.now() + timedelta(minutes=1)
    bulk(instance, first, 95)
    bulk(instance, first + timedelta(seconds=1), 10, start=95)
    events, cursors = drain(instance, records.stamp(first), 1)
    assert {e["payload"]["short_description"] for e in events} == {f"bulk {n}" for n in range(105)}
    assert cursors[1] == f"{records.stamp(first)}|f{94:031x}"


def test_a_cut_read_holds_back_the_newest_second(instance):
    first = instance.now() + timedelta(minutes=1)
    bulk(instance, first, 50)
    bulk(instance, first + timedelta(seconds=1), 80, start=50)
    events, cursor = polls.poll_assigned(instance, records.stamp(instance.now()), 1)
    # the 50 incidents of the newer second that fit in the page are held back to the next run
    assert [e["payload"]["short_description"] for e in events] == [f"bulk {n}" for n in range(50)]
    assert cursor == f"{records.stamp(first)}|f{49:031x}"
    later, after = polls.poll_assigned(instance, cursor, 1)
    assert [e["payload"]["short_description"] for e in later] == [
        f"bulk {n}" for n in range(50, 130)
    ]
    assert after == records.stamp(first + timedelta(seconds=1))  # not cut: a plain time again


def test_a_plain_time_cursor_from_an_earlier_version_still_reads_from_that_second(instance):
    at = instance.now() + timedelta(minutes=1)
    bulk(instance, at, 3)
    events, cursor = polls.poll_assigned(instance, records.stamp(at), 5)
    assert (len(events), cursor) == (3, records.stamp(at))


def test_sla_warnings_get_past_more_than_max_pages_in_one_second(instance):
    at = records.stamp(instance.now() + timedelta(minutes=1))
    incidents = [r["sys_id"] for r in instance.store.tables["incident"]]
    for n in range(110):
        instance.store.create(
            "task_sla",
            {
                "sys_id": f"e{n:031x}",
                "task": incidents[n % len(incidents)],
                "percentage": "80",
                "active": "true",
                "sys_created_on": at,
                "sys_updated_on": at,
            },
            "system",
        )
    cursor = records.stamp(instance.now())
    _, keyset = polls.poll_sla_warnings(instance, cursor, 1, 75)
    assert keyset == f"{at}|e{99:031x}"
    _, rest = polls.poll_sla_warnings(instance, keyset, 1, 75)
    assert rest == f"{at}|e{109:031x}"
    assert polls.poll_sla_warnings(instance, rest, 1, 75) == ([], rest)


@pytest.mark.parametrize("cursor", ["2026-12-01 09:30:00|nope", "2026-12-01 09:30:00|", "x|y"])
def test_a_malformed_keyset_cursor_is_invalid_input(instance, cursor):
    with pytest.raises(client.RwError) as info:
        polls.poll_assigned(instance, cursor, 5)
    assert info.value.code == "invalid_input"


def test_self_is_the_connections_own_user_from_the_environment(instance, monkeypatch):
    sys_id = "d1000000000000000000000000000002"
    client.patch(instance, "incident", sys_id, {"work_notes": "looking"})
    cursor = ago(instance, days=2)
    first = polls.poll_assigned(instance, cursor, 5)[0]
    assert [e["self"] for e in first] == [False, False]  # the user is unknown
    monkeypatch.setenv("SNOW_USERNAME", USER)
    second = polls.poll_assigned(instance, cursor, 5)[0]
    assert {e["subject"]["external_id"]: e["self"] for e in second} == {
        "INC0010001": False,
        "INC0010002": True,
    }
    monkeypatch.delenv("SNOW_USERNAME")  # a recorded run names the user by input instead
    third = polls.poll_assigned(instance, cursor, 5, USER)[0]
    assert [e["self"] for e in third] == [False, True]


def test_a_resolved_incident_is_closed_and_the_version_grows_with_every_change(instance):
    sys_id = "d1000000000000000000000000000001"
    before = reads.get_incident_event(instance, sys_id)[0]
    assert before["kind"] == "updated"
    client.patch(instance, "incident", sys_id, {"work_notes": "x"})
    after = reads.get_incident_event(instance, sys_id)[0]
    assert after["version"] > before["version"]
    assert after["version"].endswith("#000003")
    instance.store.update(
        "incident",
        instance.store.by_id("incident", sys_id),
        {"state": "6", "close_code": "Solved", "close_notes": "done"},
        "customer",
    )
    assert reads.get_incident_event(instance, sys_id)[0]["kind"] == "closed"
    events, _ = polls.poll_assigned(instance, ago(instance, days=2), 5)
    assert {e["subject"]["external_id"]: e["kind"] for e in events}["INC0010001"] == "closed"


def test_poll_assigned_skips_incidents_without_a_group(instance):
    instance.store.create("incident", {"short_description": "nobody's"}, "customer")
    events, _ = polls.poll_assigned(instance, ago(instance, days=2), 5)
    assert "nobody's" not in [e["subject"]["title"] for e in events]


def test_an_invalid_cursor_is_invalid_input(instance):
    with pytest.raises(client.RwError) as info:
        polls.poll_assigned(instance, "yesterday", 5)
    assert info.value.code == "invalid_input"


def test_poll_sla_warnings_use_the_threshold_and_report_the_percentage(instance):
    cursor = ago(instance, days=2)
    assert polls.poll_sla_warnings(instance, cursor, 5, 75)[0] == []
    instance.store.update(
        "task_sla", instance.store.tables["task_sla"][0], {"percentage": "76"}, "system"
    )
    events, next_cursor = polls.poll_sla_warnings(instance, cursor, 5, 75)
    assert numbers(events) == ["INC0010002"]
    assert (events[0]["kind"], events[0]["payload"]["elapsed_pct"]) == ("updated", 76)
    assert events[0]["payload"]["sla_name"] == "Resolution time P1"
    assert events[0]["match"]["assignment_group"] == "CB-L2"
    again, _ = polls.poll_sla_warnings(instance, next_cursor, 5, 75)
    assert [e["version"] for e in again] == [e["version"] for e in events]
    later = records.stamp(records.moment(next_cursor) + timedelta(seconds=1))
    assert polls.poll_sla_warnings(instance, later, 5, 75)[0] == []
    assert polls.poll_sla_warnings(instance, cursor, 5, 90)[0] == []


def test_scheduled_changes_report_a_change_once_it_enters_the_two_hour_window(instance):
    # CHG0030001 starts in an hour: it entered the window if the last poll was more than an hour ago
    assert numbers(polls.poll_scheduled_changes(instance, ago(instance, hours=3), 5)[0]) == [
        "CHG0030001"
    ]
    events, cursor = polls.poll_scheduled_changes(instance, ago(instance, minutes=15), 5)
    assert events == []
    assert cursor == records.stamp(instance.now())
    change = instance.store.tables["change_request"][0]
    instance.store.update("change_request", change, {"short_description": "Moved"}, "dba.dana")
    events, _ = polls.poll_scheduled_changes(instance, ago(instance, minutes=15), 5)
    assert [(e["kind"], e["subject"]["type"]) for e in events] == [("updated", "change")]


def test_work_notes_report_the_journal_entry_this_user_created(instance, monkeypatch):
    monkeypatch.setenv("SNOW_USERNAME", USER)
    objects = writes.add_work_note(instance, "INC0010002", "first")
    objects += writes.add_work_note(instance, "INC0010002", "second")
    rows = instance.store.tables["sys_journal_field"]
    notes = [r for r in rows if r["element_id"] == "d1000000000000000000000000000002"]
    assert [o["id"] for o in objects] == [n["sys_id"] for n in notes]
    assert [o["kind"] for o in objects] == ["servicenow/work_note"] * 2
    assert all(o["action"] == "created" for o in objects)
    assert "sys_created_by=rw-integration" in unquote(" ".join(instance.calls[-1]))  # by the user


def test_a_comment_goes_to_the_comments_element(instance):
    objects = writes.add_comment(instance, "INC0010001", "we are on it")
    assert objects[0]["kind"] == "servicenow/comment"
    row = instance.store.by_id("sys_journal_field", objects[0]["id"])
    assert (row["element"], row["value"]) == ("comments", "we are on it")


def test_an_object_carries_the_record_url_when_the_instance_is_known(instance, monkeypatch):
    monkeypatch.setenv("SNOW_USERNAME", USER)
    monkeypatch.setenv("SNOW_INSTANCE_URL", "https://acme.service-now.com/")
    url = writes.add_work_note(instance, "INC0010002", "x")[0]["url"]
    assert url == "https://acme.service-now.com/incident.do?sys_id=d1000000000000000000000000000002"


def test_resolve_incident_closes_it_and_reports_the_object(instance):
    objects = writes.resolve_incident(instance, "INC0010002", "Solved (Permanently)", "rolled back")
    assert objects[0]["action"] == "closed" and objects[0]["kind"] == "servicenow/incident"
    assert objects[0]["state"] == "Resolved"
    row = instance.store.by_id("incident", objects[0]["id"])
    assert (row["state"], row["close_code"], row["active"]) == (
        "6",
        "Solved (Permanently)",
        "false",
    )


@pytest.mark.parametrize(
    "call",
    [
        lambda c: writes.add_work_note(c, "INC0010002", "  "),
        lambda c: writes.add_comment(c, "INC0010002", ""),
        lambda c: writes.resolve_incident(c, "INC0010002", "", "notes"),
        lambda c: writes.resolve_incident(c, "INC0010002", "code", ""),
    ],
)
def test_empty_text_is_invalid_input_and_nothing_is_written(instance, call):
    with pytest.raises(client.RwError) as info:
        call(instance)
    assert info.value.code == "invalid_input"
    assert instance.calls == []


def test_list_assignment_groups_is_sorted_and_only_active(instance):
    instance.store._insert("sys_user_group", {"name": "Retired", "active": "false"})
    instance.store._insert("sys_user_group", {"name": "alpha", "active": "true"})
    assert reads.list_assignment_groups(instance, 5) == ["alpha", "CB-L2", "DB-Ops"]


def event_for(instance, number):
    row = records.incident_row(instance, number)
    return reads.get_incident_event(instance, value_of(row))[0]


def value_of(row):
    return records.value(row, "sys_id")


def test_the_default_filter_skips_old_and_critical_and_accepts_the_rest_with_context(instance):
    stale = filtering.default_filter(
        instance, event_for(instance, "INC0010003"), 7, ["1 - Critical"]
    )
    assert stale["decision"] == "skip" and "9 days" in stale["reason"]
    critical = filtering.default_filter(
        instance, event_for(instance, "INC0010002"), 7, ["1 - Critical"]
    )
    assert critical["decision"] == "skip" and "1 - Critical" in critical["reason"]
    accepted = filtering.default_filter(
        instance, event_for(instance, "INC0010001"), 7, ["1 - Critical"]
    )
    assert accepted["decision"] == "accept"
    assert accepted["context"]["ci"] == "prod-db-01"
    assert [c["number"] for c in accepted["context"]["recent_changes"]] == ["CHG0030001"]
    loose = filtering.default_filter(instance, event_for(instance, "INC0010003"), 30, [])
    assert loose["decision"] == "accept"


def test_recent_changes_are_capped_at_five_and_newest_first(instance):
    ci = "c1000000000000000000000000000001"
    for n in range(7):
        instance.store.create(
            "change_request",
            {
                "short_description": f"c{n}",
                "cmdb_ci": ci,
                "sys_created_on": ago(instance, hours=n + 1),
            },
            "dba.dana",
        )
    event = event_for(instance, "INC0010001")
    changes = filtering.default_filter(instance, event, 7, [])["context"]["recent_changes"]
    assert len(changes) == 5
    assert [c["short_description"] for c in changes] == ["c0", "c1", "c2", "c3", "c4"]


def test_the_filter_wants_an_event_envelope(instance):
    with pytest.raises(client.RwError) as info:
        filtering.default_filter(instance, {"subject": {}}, 7, [])
    assert info.value.code == "invalid_input"


def test_check_reports_denied_on_403_and_fails_on_401(instance):
    rules = [{"table": "incident", "access": "read"}, {"table": "incident", "access": "write"}]
    result = base_check.check(instance, rules, USER)
    assert [r["verdict"] for r in result["access"]["rules"]] == ["granted", "unverified"]
    assert result["principal"]["user_name"] == USER
    instance.env["SNOW_AUTH"] = "Basic " + base64.b64encode(b"x:y").decode()
    with pytest.raises(client.RwError) as info:
        base_check.check(instance, rules, USER)
    assert info.value.code == "permission_denied"


def test_a_missing_credential_is_permission_denied(instance):
    del instance.env["SNOW_AUTH"]
    with pytest.raises(client.RwError) as info:
        reads.get_incident(instance, "INC0010001")
    assert (info.value.code, "SNOW_AUTH" in str(info.value)) == ("permission_denied", True)


def test_paging_continues_until_a_short_page(instance):
    for n in range(120):
        instance.store.create(
            "incident",
            {
                "short_description": f"bulk {n}",
                "assignment_group": "a1000000000000000000000000000001",
            },
            "customer",
        )
    events, _ = polls.poll_assigned(instance, ago(instance, days=2), 5)
    assert len(events) == 122
    # one page of 100 is a cut run: the incidents sharing the newest update time are held back
    events, _ = polls.poll_assigned(instance, ago(instance, days=2), 1)
    assert 0 < len(events) <= 100


def test_every_item_carries_the_same_client():
    """D162: each item carries its own lib copy; the copies must not drift."""
    from pathlib import Path

    plugin = Path(__file__).parents[2]
    ours = (plugin / "skills/snow-ticket-ops/lib/snow_ticket_ops/client.py").read_text()
    copies = sorted(plugin.glob("events/*/lib/snow_ticket_ops/client.py"))
    assert copies
    for copy in copies:
        assert copy.read_text() == ours, copy
    base = plugin / "connectors/servicenow/lib/snow_base/client.py"
    assert base.read_text() == ours
