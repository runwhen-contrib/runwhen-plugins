"""Registry dependency definitions feed the real source-sync compiler."""

import copy
import json

import pytest
from conftest import make_source
from fixtures import make_plugin_tree
from plugin_tools.archive import FileEntry
from plugin_tools.compiler import SdkCompiler
from plugin_tools.prepare import Prepared, Rejected, prepare
from plugin_tools.sync import InputInvalid, SyncRequest, run_sync

SOURCE = {"id": "test", "url": "https://example.com/plugins"}


def dependency(version="1.0.0"):
    tree = make_plugin_tree("example-events", version, skills=())
    tree["connectors/example-events/connector.yaml"] = FileEntry(b"""apiVersion: runwhen.com/connector/v1
title: Example events
subjects:
  item:
    title: Item
    key: [id]
""")
    tree["events/changed/event.yaml"] = FileEntry(b"""apiVersion: runwhen.com/event/v1
connector: example-events
name: item.changed
title: Item changed
description: An example item changed.
subject: item
payloadSchema: ./schemas/item.json
sources:
  webhook:
    auth: {type: bearer, secret: generated}
    ref: id
    task: get-item
""")
    tree["events/changed/schemas/item.json"] = FileEntry(
        b'{"type":"object","properties":{"id":{"type":"string"}},"required":["id"]}'
    )
    tree["events/changed/tasks.yaml"] = FileEntry(b"""apiVersion: runwhen.com/tasks/v1
tasks:
  - name: get-item
    title: Get an item
    description: Get the changed item.
    script: scripts/get.py
    readOnly: true
    inputs: {ref: {type: string}}
    outputs:
      events: {kind: rw.events.v1}
""")
    tree["events/changed/scripts/get.py"] = FileEntry(b"def main(ctx, ref):\n    return {}\n")
    return SdkCompiler().compile(tree)


def agent(*, requires="^1", connector="example-events", event="item.changed"):
    tree = make_plugin_tree(
        "example-agent",
        "1.0.0",
        skills=(),
        connector=False,
        requires=f"requires: {{example-events: '{requires}'}}\n" if requires else "",
    )
    base = "templates/agents/investigator"
    tree[f"{base}/agent.md"] = FileEntry(
        b'---\ntitle: Investigate items\nconnections: ["{{params.source}}"]\n---\nInvestigate.\n'
    )
    tree[f"{base}/params.yaml"] = FileEntry(
        f"params:\n  - name: source\n    title: Source\n    type: connection\n    plugin: {connector}\n".encode()
    )
    tree[f"{base}/subscriptions.yaml"] = FileEntry(
        f'- event: "{{{{params.source}}}}/{event}"\n'.encode()
    )
    return tree


def test_sync_compiles_required_event_from_registry(repo, run_dir, spool):
    repo.publish("plugins/example-agent", agent(), "example-agent/v1.0.0")
    source = make_source(repo.url, run_dir)
    request = SyncRequest.parse(
        {"id": "test", "url": repo.url}, dependencies=[dependency()], allow_any_scheme=True
    )
    manifest = run_sync(request, source, spool, listed_at="2026-12-11T00:00:00Z")
    assert manifest["rejected"] == []
    (version,) = manifest["versions"]
    subscriptions = version["compiled"]["agents"]["investigator"]["files"]["subscriptions.yaml"]
    assert "item.changed" in subscriptions
    assert version["artifact"] == "archive1" and spool.stored


def test_highest_compatible_dependency_is_selected():
    from plugin_tools.dependencies import DependencyCatalog

    docs = [dependency(v) for v in ("1.0.0", "2.0.0", "1.4.0", "1.5.0-rc.1")]
    catalog = DependencyCatalog.parse(docs)
    selected = catalog.resolve({"example-events": "^1", "platform": ">=1"})
    assert selected["example-events"].version == "1.4.0" and "platform" not in selected
    prepared = prepare(agent(), dependencies=catalog)
    assert isinstance(prepared, Prepared)


@pytest.mark.parametrize("versions", [[], ["2.0.0"]])
def test_missing_or_incompatible_required_definition_is_rejected(versions):
    from plugin_tools.dependencies import DependencyCatalog

    prepared = prepare(
        agent(), dependencies=DependencyCatalog.parse([dependency(v) for v in versions])
    )
    assert isinstance(prepared, Rejected)
    assert "example-events" in prepared.detail and "^1" in prepared.detail


@pytest.mark.parametrize(
    "kwargs", [{"requires": None}, {"connector": "other"}, {"event": "item.missing"}]
)
def test_dependency_definitions_do_not_bypass_sdk_event_validation(kwargs):
    from plugin_tools.dependencies import DependencyCatalog

    prepared = prepare(agent(**kwargs), dependencies=DependencyCatalog.parse([dependency()]))
    assert isinstance(prepared, Rejected)
    assert "E_AGENT_TEMPLATE_TRIGGER" in prepared.detail
    assert "example" in prepared.detail


def test_dependency_input_checks_the_real_compiled_schema():
    with pytest.raises(InputInvalid, match="compiled plugin"):
        SyncRequest.parse(
            SOURCE, dependencies=[{"plugin": {"name": "example-events", "version": "1.0.0"}}]
        )


@pytest.mark.parametrize("value", ["bad", {}, ["bad"]])
def test_dependency_input_rejects_non_document_lists(value):
    with pytest.raises(InputInvalid, match="dependencies"):
        SyncRequest.parse(SOURCE, dependencies=value)


def test_dependency_input_refuses_conflicting_versions_but_accepts_identical_docs():
    doc = dependency()
    SyncRequest.parse(SOURCE, dependencies=[doc, copy.deepcopy(doc)])
    conflict = copy.deepcopy(doc)
    conflict["plugin"]["description"] = "Different registered bytes"
    with pytest.raises(InputInvalid, match="conflicting.*example-events@1.0.0"):
        SyncRequest.parse(SOURCE, dependencies=[doc, conflict])


def test_dependency_input_bounds_count_and_utf8_bytes(monkeypatch):
    from plugin_tools import dependencies

    with pytest.raises(InputInvalid, match="256"):
        SyncRequest.parse(SOURCE, dependencies=[{}] * 257)
    doc = dependency()
    size = len(json.dumps([doc], ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    monkeypatch.setattr(dependencies, "MAX_DEPENDENCY_BYTES", size - 1)
    with pytest.raises(InputInvalid, match="bytes"):
        SyncRequest.parse(SOURCE, dependencies=[doc])
    monkeypatch.setattr(dependencies, "MAX_DEPENDENCY_BYTES", size)
    SyncRequest.parse(SOURCE, dependencies=[doc])


def test_unselected_old_schema_document_does_not_block_an_unrelated_plugin():
    from plugin_tools.dependencies import DependencyCatalog

    unrelated = dependency()
    unrelated.pop("connectors")
    unrelated["oldSchemaField"] = True
    catalog = DependencyCatalog.parse([unrelated])
    assert isinstance(prepare(make_plugin_tree("plain", "1.0.0"), dependencies=catalog), Prepared)


def test_selected_definition_must_pass_the_current_sdk_schema():
    from plugin_tools.dependencies import DependencyCatalog

    malformed = dependency()
    malformed["notACompiledField"] = True
    catalog = DependencyCatalog.parse([malformed])
    prepared = prepare(agent(), dependencies=catalog)
    assert isinstance(prepared, Rejected)
    assert "example-events@1.0.0" in prepared.detail and "compiled plugin" in prepared.detail


def test_prepare_without_a_registry_catalog_preserves_standalone_compilation():
    tree = make_plugin_tree("standalone", "1.0.0", requires="requires: {example-events: '^1'}\n")
    assert isinstance(prepare(tree), Prepared)


def test_explicit_empty_registry_catalog_requires_registered_definitions():
    from plugin_tools.dependencies import DependencyCatalog

    tree = make_plugin_tree("standalone", "1.0.0", requires="requires: {example-events: '^1'}\n")
    result = prepare(tree, dependencies=DependencyCatalog())
    assert isinstance(result, Rejected)
    assert "example-events" in result.detail and "sync its source first" in result.detail


@pytest.mark.parametrize("boundary", ["schema", "parser"])
def test_registry_uuid_source_id_passes_real_task_schema_and_parser(boundary):
    import jsonschema
    from conftest import PLUGIN
    from runwhen_capability.plugin import compile_tree, load_dir

    source = {
        "id": "11234567-1234-1234-1234-123456789abc",
        "url": "https://example.com/plugins",
        "path": "plugins/{name}",
        "plugin": None,
    }
    documents = [dependency()]
    if boundary == "schema":
        compiled = compile_tree(load_dir(PLUGIN))
        schema = next(task["inputSchema"] for task in compiled["tasks"] if task["name"] == "sync")
        jsonschema.validate({"source": source, "dependencies": documents}, schema)
    else:
        request = SyncRequest.parse(source, dependencies=documents)
        assert request.source.id == source["id"]
        assert request.source.path == "plugins/{name}" and request.source.plugin is None


@pytest.mark.parametrize("bad_id", ["", "-bad", "UPPER", "has/slash", "a" * 64])
def test_malformed_source_id_still_fails_schema_and_parser(bad_id):
    import jsonschema
    from conftest import PLUGIN
    from runwhen_capability.plugin import compile_tree, load_dir

    source = {**SOURCE, "id": bad_id}
    compiled = compile_tree(load_dir(PLUGIN))
    schema = next(task["inputSchema"] for task in compiled["tasks"] if task["name"] == "sync")
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({"source": source}, schema)
    with pytest.raises(InputInvalid, match="source.id"):
        SyncRequest.parse(source)


def test_numeric_source_id_does_not_broaden_plugin_names():
    with pytest.raises(InputInvalid, match="source.plugin"):
        SyncRequest.parse({**SOURCE, "id": "1234", "plugin": "1invalid"})
