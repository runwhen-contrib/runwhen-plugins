"""Work-note correlation and retry reconciliation, with the real SDK error type."""

import hashlib
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from runwhen_capability import RwError

LIB = Path(__file__).parents[2] / "skills/snow-ticket-ops/lib/snow_ticket_ops"
spec = importlib.util.spec_from_file_location(
    "correlated_snow_ops", LIB / "__init__.py", submodule_search_locations=[str(LIB)]
)
package = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = package
spec.loader.exec_module(package)
from correlated_snow_ops import writes

INCIDENT = "d1000000000000000000000000000002"
JOURNAL = "e1000000000000000000000000000001"


def marked(text, operation="journal:reply"):
    op = hashlib.sha256(operation.encode()).hexdigest()
    digest = hashlib.sha256(text.encode()).hexdigest()
    return f"{text}\n\n[runwhen-work-note:{op}:{digest}]"


@pytest.fixture
def ctx(monkeypatch):
    monkeypatch.setenv("SNOW_USERNAME", "rw-integration")
    monkeypatch.delenv("SNOW_INSTANCE_URL", raising=False)
    context = SimpleNamespace(
        settings=SimpleNamespace(principal=""), errors=[], patches=[], reads=[]
    )
    context.error = lambda *args, **kwargs: context.errors.append(args)
    monkeypatch.setattr(writes, "sys_id_of", lambda ctx, id: INCIDENT)

    def patch(ctx, table, id, body):
        ctx.patches.append(body)
        return {"number": "INC0010002"}

    monkeypatch.setattr(writes.client, "patch", patch)
    return context


def row(text, id=JOURNAL):
    return {
        "sys_id": id,
        "value": text,
        "sys_created_by": "rw-integration",
        "element_id": INCIDENT,
        "element": "work_notes",
    }


def responses(monkeypatch, ctx, batches):
    batches = iter(batches)

    def rows(*args, **kwargs):
        ctx.reads.append((args, kwargs))
        return next(batches)

    monkeypatch.setattr(writes.client, "rows", rows)


def test_note_is_marked_and_returns_correlated_journal_object(ctx, monkeypatch):
    responses(monkeypatch, ctx, [[], [row(marked("checking"))]])
    result = writes.add_work_note(ctx, INCIDENT, "checking", "journal:reply")
    assert ctx.patches == [{"work_notes": marked("checking")}]
    assert result[0]["id"] == JOURNAL
    assert result[0]["kind"] == "servicenow/work_note"
    assert not ctx.errors


def test_replay_returns_same_object_without_another_append(ctx, monkeypatch):
    responses(monkeypatch, ctx, [[row(marked("checking"))]])
    result = writes.add_work_note(ctx, INCIDENT, "checking", "journal:reply")
    assert result[0]["id"] == JOURNAL
    assert not ctx.patches


def test_operation_collision_fails_before_append(ctx, monkeypatch):
    responses(monkeypatch, ctx, [[row(marked("different"))]])
    with pytest.raises(RwError) as exc:
        writes.add_work_note(ctx, INCIDENT, "checking", "journal:reply")
    assert exc.value.code == "invalid_input"
    assert not ctx.patches


def test_concurrent_human_note_is_not_reported_as_bot_object(ctx, monkeypatch):
    responses(
        monkeypatch,
        ctx,
        [[], [row("human note", "e2000000000000000000000000000001"), row(marked("checking"))]],
    )
    result = writes.add_work_note(ctx, INCIDENT, "checking", "journal:reply")
    assert result[0]["id"] == JOURNAL


@pytest.mark.parametrize(
    "batch",
    [[], [row(marked("checking")), row(marked("checking"), "e2000000000000000000000000000001")]],
)
def test_missing_or_ambiguous_readback_is_partial_and_never_reappends(ctx, monkeypatch, batch):
    responses(monkeypatch, ctx, [[], batch])
    assert writes.add_work_note(ctx, INCIDENT, "checking", "journal:reply") == []
    assert len(ctx.patches) == 1
    assert len(ctx.errors) == 1


def test_marker_counts_toward_service_now_text_limit(ctx):
    with pytest.raises(RwError) as exc:
        writes.add_work_note(ctx, INCIDENT, "x" * 65000, "journal:reply")
    assert exc.value.code == "invalid_input"
    assert not ctx.patches


@pytest.mark.parametrize("username", ["bad^ORactive=true", "bad\nuser", ""])
def test_missing_or_query_injecting_principal_is_refused(ctx, monkeypatch, username):
    monkeypatch.setenv("SNOW_USERNAME", username)
    with pytest.raises(RwError):
        writes.add_work_note(ctx, INCIDENT, "checking", "journal:reply")
    assert not ctx.patches


@pytest.mark.parametrize("id", ["INC1^ORactive=true", "../incident", "INC1\n"])
def test_invalid_incident_identifier_is_refused(ctx, id):
    with pytest.raises(RwError):
        writes.add_work_note(ctx, id, "checking", "journal:reply")
    assert not ctx.patches


def test_customer_comment_stays_unmarked(ctx, monkeypatch):
    responses(monkeypatch, ctx, [[{"sys_id": JOURNAL}]])
    writes.add_comment(ctx, INCIDENT, "customer update")
    assert ctx.patches == [{"comments": "customer update"}]
