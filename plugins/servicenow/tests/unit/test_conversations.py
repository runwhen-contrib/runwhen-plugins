"""Incident conversation boundaries use the real SDK and synthetic vendor responses."""

import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from runwhen_capability import RwError
from runwhen_capability.plugin.conversations import render_key

ROOT = Path(__file__).resolve().parents[2]
ID = "a" * 32


def load(kind):
    lib = ROOT / "conversations" / kind / "lib" / "snow_conversation"
    name = "conversation_" + kind.replace("-", "_")
    spec = importlib.util.spec_from_file_location(
        name, lib / "__init__.py", submodule_search_locations=[str(lib)]
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    "kind,subject", [("incident", "incident"), ("incident-comment", "incident-comment")]
)
def test_open_and_post_share_authority_and_key(kind, subject, monkeypatch):
    api = load(kind)
    monkeypatch.setenv("SNOW_INSTANCE_URL", "https://demo.service-now.com")
    notes = []
    monkeypatch.setattr(
        api,
        "append",
        lambda ctx, id, text, operation: (
            notes.append((id, text, operation))
            or [
                {
                    "kind": "servicenow/work_note",
                    "id": "b" * 32,
                    "title": "Synthetic note",
                    "action": "created",
                }
            ]
        ),
    )
    ctx = SimpleNamespace(settings=SimpleNamespace(instance=""))
    result = api.open_conversation(
        ctx, {"sys_id": ID}, {"text": "Investigating", "kind": "progress"}, "episode/one"
    )
    assert result["keyFields"]["instance"] == "demo.service-now.com"
    assert result["keyFields"]["sys_id"] == ID
    doc = yaml.safe_load((ROOT / "conversations" / kind / "conversation.yaml").read_text())
    key = render_key(doc["key"], result)
    assert key == "demo.service-now.com/" + ID
    posted = api.post_conversation(
        ctx,
        {"type": subject, "key": key},
        result["state"],
        {"text": "Done", "kind": "final"},
        "episode/two",
    )
    assert posted["state"]["sys_id"] == ID
    assert notes == [(ID, "Investigating", "episode/one"), (ID, "Done", "episode/two")]


@pytest.mark.parametrize("kind", ["incident", "incident-comment"])
@pytest.mark.parametrize(
    "metadata",
    [
        {},
        {"outcome": "success", "revision": "a" * 40, "author": {"id": "agent-1", "name": "Agent"}},
    ],
)
def test_post_from_event_subject_with_empty_state(kind, monkeypatch, metadata):
    api = load(kind)
    monkeypatch.setenv("SNOW_INSTANCE_URL", "https://demo.service-now.com")
    notes = []
    monkeypatch.setattr(api, "append", lambda ctx, id, text, operation: notes.append(id) or [])
    result = api.post_conversation(
        SimpleNamespace(settings=SimpleNamespace(instance="")),
        {"type": kind, "key": "demo.service-now.com/" + ID},
        {},
        {"text": "First reply", "kind": "final", **metadata},
        "episode/first-reply",
    )
    assert result["state"] == {"sys_id": ID}
    assert notes == [ID]


@pytest.mark.parametrize("kind", ["incident", "incident-comment"])
@pytest.mark.parametrize("bad", ["authority", "state", "type"])
def test_post_cannot_redirect_an_existing_conversation(kind, bad, monkeypatch):
    api = load(kind)
    monkeypatch.setenv("SNOW_INSTANCE_URL", "https://demo.service-now.com")
    monkeypatch.setattr(api, "append", lambda *args: pytest.fail("must refuse before vendor write"))
    ctx = SimpleNamespace(settings=SimpleNamespace(instance=""))
    subject = {"type": kind, "key": "demo.service-now.com/" + ID}
    state = {"sys_id": ID}
    if bad == "authority":
        subject["key"] = "other.service-now.com/" + ID
    if bad == "state":
        state["sys_id"] = "b" * 32
    if bad == "type":
        subject["type"] = "unrelated"
    with pytest.raises(RwError):
        api.post_conversation(ctx, subject, state, {"text": "Done", "kind": "final"}, "episode/two")


def test_customer_comment_does_not_bind_internal_work_note_replies():
    api = load("incident-comment")
    doc = yaml.safe_load((ROOT / "conversations/incident-comment/conversation.yaml").read_text())
    assert "replies" not in doc
    assert api.SUBJECT == "incident-comment"


def test_removed_agent_writes_are_not_available():
    tasks = yaml.safe_load((ROOT / "skills/snow-ticket-ops/tasks.yaml").read_text())
    names = {task["name"] for task in tasks["tasks"]}
    assert "add-work-note" not in names
    assert "add-comment" not in names
    assert "resolve-incident" in names


def test_customer_comment_never_claims_a_concurrent_note(monkeypatch):
    api = load("incident-comment")
    writes = api.writes
    errors = []
    ctx = SimpleNamespace(
        settings=SimpleNamespace(principal="automation"), error=lambda *args: errors.append(args)
    )
    monkeypatch.setattr(writes, "sys_id_of", lambda ctx, id: ID)
    monkeypatch.setattr(writes.client, "patch", lambda *args: {"number": "INC1001"})
    monkeypatch.setattr(
        writes.client,
        "rows",
        lambda *args, **kwargs: [
            {
                "sys_id": "b" * 32,
                "element_id": ID,
                "element": "comments",
                "value": "A concurrent different comment",
                "sys_created_by": "automation",
            }
        ],
    )
    assert writes.add_comment(ctx, ID, "Our intended reply") == []
    assert errors


@pytest.mark.parametrize("visible_new", [False, True])
def test_customer_comment_excludes_identical_preexisting_rows(monkeypatch, visible_new):
    api = load("incident-comment")
    writes = api.writes
    errors, patches = [], []
    ctx = SimpleNamespace(
        settings=SimpleNamespace(principal="automation"), error=lambda *args: errors.append(args)
    )
    old = {
        "sys_id": "b" * 32,
        "element_id": ID,
        "element": "comments",
        "value": "Our intended reply",
        "sys_created_by": "automation",
    }
    new = {**old, "sys_id": "c" * 32}
    batches = iter([[old], [new, old] if visible_new else [old]])
    monkeypatch.setattr(writes, "sys_id_of", lambda ctx, id: ID)
    monkeypatch.setattr(
        writes.client, "patch", lambda *args: patches.append(args) or {"number": "INC1001"}
    )
    monkeypatch.setattr(writes.client, "rows", lambda *args, **kwargs: next(batches))
    result = writes.add_comment(ctx, ID, "Our intended reply")
    assert len(patches) == 1
    if visible_new:
        assert len(result) == 1
        assert result[0]["id"] == new["sys_id"]
        assert not errors
    else:
        assert result == []
        assert errors


def test_customer_comment_refuses_incomplete_preflight_inventory(monkeypatch):
    api = load("incident-comment")
    writes = api.writes
    ctx = SimpleNamespace(settings=SimpleNamespace(principal="automation"))
    monkeypatch.setattr(writes, "sys_id_of", lambda ctx, id: ID)
    monkeypatch.setattr(
        writes.client,
        "patch",
        lambda *args: pytest.fail("incomplete preflight must refuse before append"),
    )
    monkeypatch.setattr(
        writes.client, "rows", lambda *args, **kwargs: [{"sys_id": f"{i:032x}"} for i in range(101)]
    )
    with pytest.raises(RwError):
        writes.add_comment(ctx, ID, "Our intended reply")


@pytest.mark.parametrize("kind", ["incident", "incident-comment"])
@pytest.mark.parametrize("operation", ["open", "post"])
def test_recorded_conversation_accepts_required_operation_start(kind, operation):
    import subprocess

    result = subprocess.run(
        [
            str(Path(sys.executable).with_name("rwtask")),
            "test",
            f"conversation-{kind}/{operation}",
            "--plugin-dir",
            str(ROOT),
        ],
        text=True,
        capture_output=True,
        check=False,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("kind", ["incident", "incident-comment"])
def test_real_sdk_compiles_operation_lists_from_task_credentials(kind):
    from runwhen_capability.plugin import compile_tree, load_dir

    conversation = compile_tree(load_dir(ROOT))["conversations"][kind]
    for operation in ("open", "post"):
        binding = conversation["operations"][operation]
        assert len(binding) == 1
        assert binding[0]["taskRef"] == "servicenow:conversation-" + kind + "/" + operation
        assert binding[0]["credentialType"] == "servicenow/api"
    assert conversation["operations"]["open"][0]["inputs"] == {"sys_id": "string"}
