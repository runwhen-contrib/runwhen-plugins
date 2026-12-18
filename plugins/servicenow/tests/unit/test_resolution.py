"""A terminal incident's event carries `resolution`: RunWhen's learning runs take a closed event's
reference answer only from the payload keys resolution, comments and worklog, never from
close_code or close_notes."""

import json
from pathlib import Path

import jsonschema
import pytest
from snow_ticket_ops import records

PLUGIN = Path(__file__).parents[2]
SCHEMA = json.loads(
    (PLUGIN / "events/servicenow-incident-updated/schemas/incident-event.v1.json").read_text()
)
INSTANCE = "https://demo.service-now.com"


def doc(**over):
    base = {
        "sys_id": "d1000000000000000000000000000001",
        "number": "INC0010001",
        "short_description": "Database connections exhausted on prod-db-01",
        "description": "Checkout reports 'too many connections' from prod-db-01.",
        "state": "Resolved",
        "priority": "2 - High",
        "category": "database",
        "assignment_group": "DB-Ops",
        "assigned_to": "Dana DBA",
        "caller": "Casey Customer",
        "cmdb_ci": None,
        "opened_at": "2026-11-30 16:44:27",
        "sys_created_on": "2026-11-30 16:44:27",
        "sys_updated_on": "2026-11-30 19:48:22",
        "sys_updated_by": "dba.dana",
        "sys_mod_count": 4,
        "close_code": "Solved (Permanently)",
        "close_notes": "Raised max_connections and recycled the leaking pool.",
        "journal": [],
    }
    base.update(over)
    return base


@pytest.fixture(autouse=True)
def no_instance_env(monkeypatch):
    monkeypatch.delenv("SNOW_INSTANCE_URL", raising=False)


def event(d, kind="closed"):
    return records.incident_event(d, kind, "rw-integration", instance=INSTANCE)


def test_a_resolved_incident_carries_its_state_close_code_and_close_notes():
    payload = event(doc())["payload"]
    assert payload["resolution"] == (
        "State: Resolved\n"
        "Close code: Solved (Permanently)\n"
        "Close notes: Raised max_connections and recycled the leaking pool."
    )
    jsonschema.validate(payload, SCHEMA)


@pytest.mark.parametrize(
    ("state", "code", "notes", "expected"),
    [
        ("Closed", "", "Rolled back the deploy.", "State: Closed\nClose notes: Rolled back the deploy."),
        ("Canceled", "Duplicate", "", "State: Canceled\nClose code: Duplicate"),
    ],
)
def test_a_terminal_incident_names_what_it_has(state, code, notes, expected):
    assert event(doc(state=state, close_code=code, close_notes=notes))["payload"]["resolution"] == expected


@pytest.mark.parametrize(
    "over",
    [
        {"state": "Resolved", "close_code": "", "close_notes": ""},
        {"state": "In Progress", "close_code": "", "close_notes": ""},
        # A note typed before the incident is resolved is not how it was closed.
        {"state": "In Progress", "close_code": "Solved (Permanently)", "close_notes": "draft"},
    ],
)
def test_no_resolution_without_a_terminal_state_and_something_to_say(over):
    payload = event(doc(**over), kind="updated")["payload"]
    assert "resolution" not in payload
    jsonschema.validate(payload, SCHEMA)


def test_long_close_notes_are_cut_in_the_resolution_but_not_in_close_notes():
    notes = "word " * 1000
    payload = event(doc(close_notes=notes))["payload"]
    assert len(payload["resolution"]) <= records.RESOLUTION_LIMIT
    assert payload["resolution"].endswith("…")
    assert payload["close_notes"] == notes
    jsonschema.validate(payload, SCHEMA)
    assert SCHEMA["properties"]["resolution"]["maxLength"] == records.RESOLUTION_LIMIT


def test_the_sla_warning_payload_keeps_its_extra_fields_and_gains_no_resolution():
    payload = records.incident_event(
        doc(state="New", close_code="", close_notes=""),
        "updated",
        "",
        "2026-11-30 19:48:22#000004",
        {"elapsed_pct": 80, "sla_name": "P2 resolution"},
        instance=INSTANCE,
    )["payload"]
    assert (payload["elapsed_pct"], payload["sla_name"]) == (80, "P2 resolution")
    assert "resolution" not in payload


def test_every_copy_of_records_and_the_payload_schema_is_the_same():
    copies = sorted(PLUGIN.glob("*/*/lib/snow_ticket_ops/records.py"))
    assert len(copies) == 5
    assert len({p.read_bytes() for p in copies}) == 1
    schemas = sorted(PLUGIN.glob("events/*/schemas/incident-event.v1.json"))
    assert len(schemas) == 3
    assert len({p.read_bytes() for p in schemas}) == 1
