"""The plugin's own shape: what CI's validate does not say, and what the registry used to enforce."""

import re

import pytest
import yaml
from conftest import PLUGIN
from plugin_tools import TOOLS_VERSION
from plugin_tools.archive import FileEntry
from plugin_tools.manifest import InvalidPlugin, check_layout_paths

SKILL = PLUGIN / "skills" / "plugin-tools"


def test_tools_version_is_the_plugin_version():
    doc = yaml.safe_load((PLUGIN / "plugin.yaml").read_text())
    assert TOOLS_VERSION == f"plugin-tools@{doc['version']}" and doc["name"] == "plugin-tools"
    assert doc["version"] == "2.3.0"


def test_every_task_runs_on_universal_and_declares_no_write_permission():
    doc = yaml.safe_load((SKILL / "tasks.yaml").read_text())
    assert doc["runtime"] == "universal@1"
    assert [t["name"] for t in doc["tasks"]] == ["sync", "validate-upload"]
    for task in doc["tasks"]:
        assert "runtime" not in task or task["runtime"] == "universal@1"
        assert task["readOnly"] is True
        assert (
            not task.get("permissions") and not task.get("effects") and not task.get("destructive")
        )


def test_git_write_is_not_wired_to_any_task():
    for script in (SKILL / "scripts").glob("*.py"):
        assert "git_write" not in script.read_text()
    # and nothing but its own tests imports it
    users = [
        p.name
        for p in (SKILL / "lib").rglob("*.py")
        if "git_write" in p.read_text() and p.name != "git_write.py"
    ]
    assert users == []


def test_connector_defines_the_two_credential_types_and_the_connection_is_the_root():
    integ = yaml.safe_load((PLUGIN / "connectors" / "git" / "connector.yaml").read_text())
    assert set(integ["credentialTypes"]) == {"git/https-token", "git/github-app"}
    assert integ["credentialTypes"]["git/https-token"]["materialize"]["env"] == [
        "GIT_USERNAME",
        "GIT_TOKEN",
        "GIT_AUTH_METHOD",
    ]
    # D160: the connection is the root, so the plugin declares no discovered types.
    assert not (PLUGIN / "discovery").exists()


def test_the_token_is_never_in_a_task_declaration_or_a_url():
    for path in (SKILL / "tasks.yaml", PLUGIN / "connectors" / "git" / "connector.yaml"):
        assert not re.search(r"https://[^\s/]*:[^\s/]*@", path.read_text())


def test_artifact_slots_are_declared_for_both_tasks():
    doc = yaml.safe_load((SKILL / "tasks.yaml").read_text())
    want = {f"archive{i}" for i in range(1, 21)}
    for task in doc["tasks"]:
        slots = {k for k, v in task["outputs"].items() if "artifact" in v}
        assert slots == want
        assert all(
            task["outputs"][k]["artifact"]["contentType"] == "application/x-tar" for k in want
        )
    sync = doc["tasks"][0]
    assert sync["credentials"] == "git/https-token"
    assert "NOT RUNNABLE YET" in doc["tasks"][1]["description"]


@pytest.mark.parametrize(
    "path",
    [
        "connectors/demo/connector.yaml",
        "connectors/demo/auth/token.py",
        "discovery/demo/discovery.yaml",
        "discovery/demo/types.yaml",
        "events/demo/event.yaml",
        "events/demo/scripts/refetch.py",
        "templates/agents/demo/agent.md",
    ],
)
def test_draft_layout_accepts_current_flat_plugin_kinds(path):
    check_layout_paths({path: FileEntry(b"fixture")})


@pytest.mark.parametrize(
    "path",
    [
        ".github/workflows/unsafe.yml",
        "connectors/demo/.github/unsafe.yml",
        "events/demo/arbitrary.py",
        "discovery/demo/private-credentials.json",
    ],
)
def test_draft_layout_still_rejects_undeclared_and_ci_files(path):
    with pytest.raises(InvalidPlugin, match="E_PATH_NOT_ALLOWED"):
        check_layout_paths({path: FileEntry(b"fixture")})


def test_public_method_reuses_the_token_credential_type_without_a_secret():
    connector = yaml.safe_load((PLUGIN / "connectors" / "git" / "connector.yaml").read_text())
    public = connector["authMethods"]["public"]
    assert public["accepts"] == ["none"]
    assert public["produces"] == "git/https-token"
    assert public["script"] == "auth/public.py"
    assert "none" not in connector["authMethods"]["token"]["accepts"]
