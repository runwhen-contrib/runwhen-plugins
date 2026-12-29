"""ServiceNow answers that do not say what they seem to (client.py's docstring): a 200 that stored
nothing, a 5xx or a timeout after a write that may have landed, the three kinds of 403, a 429.
Shapes follow a real instance and rw-sut's mock (rw-sut docs/servicenow-desk.md)."""

import hashlib
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from runwhen_capability import RwError

LIB = Path(__file__).parents[2] / "skills/snow-ticket-ops/lib/snow_ticket_ops"
spec = importlib.util.spec_from_file_location(
    "ambiguous_snow_ops", LIB / "__init__.py", submodule_search_locations=[str(LIB)]
)
package = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = package
spec.loader.exec_module(package)
from ambiguous_snow_ops import client, writes

INCIDENT = "d1000000000000000000000000000002"
JOURNAL = "e1000000000000000000000000000001"
WHO = "rw-integration"


# ------------------------------------------------------------------ client: what each status means

def answered(status, body):
    """A ctx whose curl run prints `body` and `status` the way client.call's -w asks."""
    out = SimpleNamespace(returncode=0, stdout=json.dumps(body) + f"\n{status}", stderr="")
    return SimpleNamespace(run=lambda argv, timeout, check: out)


def error(message, detail):
    return {"error": {"message": message, "detail": detail}, "status": "failure"}


def test_a_data_policy_403_is_invalid_input():
    ctx = answered(403, error("Operation Failed", "Data Policy Exception: \n\tThe following fields "
                                                  "are mandatory: Resolution code, Resolution notes\n"))
    with pytest.raises(RwError) as e:
        client.call(ctx, "PATCH", f"table/incident/{INCIDENT}", body={"state": "6"})
    assert e.value.code == "invalid_input" and e.value.details["kind"] == "data_policy"
    assert "Resolution code" in e.value.message


def test_an_acl_403_says_which_kind():
    ctx = answered(403, error("Operation Failed", "ACL Exception Update Failed due to security constraints"))
    with pytest.raises(RwError) as e:
        client.call(ctx, "PATCH", f"table/incident/{INCIDENT}", body={"work_notes": "x"})
    assert e.value.code == "permission_denied" and e.value.details["kind"] == "acl_write"
    assert "Closed or Canceled" in e.value.hint
    ctx = answered(403, error("User Not Authorized", "Failed API level ACL Validation"))
    with pytest.raises(RwError) as e:
        client.call(ctx, "GET", "table/sys_audit")
    assert e.value.code == "permission_denied" and e.value.details["kind"] == "acl_read"


def test_a_429_is_not_retried_and_says_to_wait():
    calls = []
    out = SimpleNamespace(returncode=0, stdout=json.dumps(error("Rate limit exceeded", "...")) + "\n429",
                          stderr="")
    ctx = SimpleNamespace(run=lambda argv, timeout, check: calls.append(argv) or out)
    with pytest.raises(RwError) as e:
        client.call(ctx, "GET", "table/incident")
    assert e.value.code == "rate_limited" and "Retry-After" in e.value.hint and len(calls) == 1


@pytest.mark.parametrize("method, landed", [("PATCH", True), ("GET", False)])
def test_a_5xx_or_a_timeout_marks_a_write_as_possibly_landed(method, landed):
    out = SimpleNamespace(returncode=0, stdout="<html>busy</html>\n503", stderr="")
    with pytest.raises(RwError) as e:
        client.call(SimpleNamespace(run=lambda argv, timeout, check: out), method, "table/incident/x", body={})
    assert e.value.code == "unreachable" and client.ambiguous(e.value) is landed

    def slow(argv, timeout, check):
        raise subprocess.TimeoutExpired(argv, timeout)

    with pytest.raises(RwError) as e:
        client.call(SimpleNamespace(run=slow), method, "table/incident/x", body={})
    assert e.value.code == "timeout" and client.ambiguous(e.value) is landed


# ------------------------------------------------------------------ writes: read back before reporting

def marked(text, operation):
    op = hashlib.sha256(operation.encode()).hexdigest()
    return f"{text}\n\n[runwhen-work-note:{op}:{hashlib.sha256(text.encode()).hexdigest()}]"


def note_row(text):
    return {"sys_id": JOURNAL, "value": text, "sys_created_by": WHO, "element_id": INCIDENT,
            "element": "work_notes"}


LOST = RwError("unreachable", "ServiceNow answered HTTP 503", details={"status": 503, "write_may_have_landed": True})


@pytest.fixture
def ctx(monkeypatch):
    monkeypatch.setenv("SNOW_USERNAME", WHO)
    monkeypatch.delenv("SNOW_INSTANCE_URL", raising=False)
    context = SimpleNamespace(settings=SimpleNamespace(principal=""), errors=[], patches=[])
    context.error = lambda *args, **kwargs: context.errors.append(args)
    monkeypatch.setattr(writes, "sys_id_of", lambda ctx, id: INCIDENT)
    return context


def patching(monkeypatch, ctx, answer):
    def patch(c, table, id, body):
        ctx.patches.append(body)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(writes.client, "patch", patch)


def reading(monkeypatch, *batches):
    batches = iter(batches)
    monkeypatch.setattr(writes.client, "rows", lambda *a, **k: next(batches))


def test_a_lost_answer_whose_note_landed_reports_the_note(ctx, monkeypatch):
    patching(monkeypatch, ctx, LOST)
    reading(monkeypatch, [], [note_row(marked("checking", "op-1"))])   # the preflight, then the readback
    [obj] = writes.add_work_note(ctx, INCIDENT, "checking", "op-1")
    assert obj["id"] == JOURNAL and "lost" in obj["title"] and len(ctx.patches) == 1


def test_a_lost_answer_whose_note_did_not_land_says_retrying_is_safe(ctx, monkeypatch):
    patching(monkeypatch, ctx, LOST)
    reading(monkeypatch, [], [])
    with pytest.raises(RwError) as e:
        writes.add_work_note(ctx, INCIDENT, "checking", "op-1")
    assert e.value.code == "unreachable" and "did not land" in e.value.message


def test_a_200_that_stored_no_note_is_a_permission_problem(ctx, monkeypatch):
    # what an instance answers when a field ACL drops work_notes: the record, untouched by this user
    patching(monkeypatch, ctx, {"number": {"value": "INC0010002"}, "sys_updated_by": {"value": "dana.dba"}})
    reading(monkeypatch, [])
    assert writes.add_work_note(ctx, INCIDENT, "checking", "") == []
    assert ctx.errors[0][0] == "permission_denied" and "work_notes" in ctx.errors[0][1]


def test_resolve_checks_the_state_in_the_answer(ctx, monkeypatch):
    # 200 with the incident still In Progress: field ACLs dropped state and the close fields
    patching(monkeypatch, ctx, {"number": {"value": "INC0010002"},
                                "state": {"value": "2", "display_value": "In Progress"}})
    assert writes.resolve_incident(ctx, INCIDENT, "Solved (Permanently)", "done") == []
    assert ctx.errors[0][0] == "permission_denied" and "still In Progress" in ctx.errors[0][1]


def test_resolve_after_a_lost_answer_reads_the_incident(ctx, monkeypatch):
    patching(monkeypatch, ctx, LOST)
    reading(monkeypatch, [{"sys_id": INCIDENT, "number": {"value": "INC0010002"},
                           "state": {"value": "6", "display_value": "Resolved"}}])
    [obj] = writes.resolve_incident(ctx, INCIDENT, "Solved (Permanently)", "done")
    assert obj["action"] == "closed" and obj["state"] == "Resolved"
    patching(monkeypatch, ctx, LOST)
    reading(monkeypatch, [{"sys_id": INCIDENT, "state": {"value": "2"}}])
    with pytest.raises(RwError) as e:
        writes.resolve_incident(ctx, INCIDENT, "Solved (Permanently)", "done")
    assert "not resolved" in e.value.message


def test_a_comment_after_a_lost_answer_is_found_by_its_text(ctx, monkeypatch):
    patching(monkeypatch, ctx, LOST)
    reading(monkeypatch, [{"sys_id": JOURNAL, "value": "Hello"}])
    [obj] = writes.add_comment(ctx, INCIDENT, "Hello")
    assert obj["id"] == JOURNAL
    patching(monkeypatch, ctx, {"number": {"value": "INC0010002"}})
    reading(monkeypatch, [{"sys_id": JOURNAL, "value": "an older one"}])
    assert writes.add_comment(ctx, INCIDENT, "Hello") == []                # a 200 that stored nothing
