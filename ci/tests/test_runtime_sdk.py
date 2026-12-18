"""Runtime SDK identity must distinguish unreleased commits sharing a package version."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DIR = ROOT / "runtimes" / "universal"
SDK_REF = "e6b03bd29966e7213b3dc43129864ef7db5518e5"


def test_runtime_installs_the_credential_free_sdk_at_an_immutable_commit():
    dockerfile = (DIR / "Dockerfile").read_text()
    assert f"ARG SDK_REF={SDK_REF}" in dockerfile
    assert re.search(r"pip install[^\n]*--force-reinstall[^\n]*--no-deps", dockerfile)
    assert "git+https://github.com/runwhen-contrib/runwhen-capability@${SDK_REF}" in dockerfile
    assert dockerfile.index("apt-get install") < dockerfile.index("git+https://")
    assert "direct_url.json" in dockerfile
    assert "commit_id" in dockerfile


def test_runtime_smoke_checks_sdk_provenance_and_dependency_apis():
    smoke = (DIR / "smoke.sh").read_text()
    assert SDK_REF in smoke
    assert "direct_url.json" in smoke
    assert "commit_id" in smoke
    assert "validate_entries" in smoke
    assert "compile_entries" in smoke
    assert "dependencies" in smoke


def test_runtime_smoke_checks_credential_free_auth_plans():
    smoke = (DIR / "smoke.sh").read_text()
    assert '"reference": {"kind": "none"}' in smoke
    assert 'validate("auth-plan", {**plan, "reference": {}})' in smoke


def test_runtime_smoke_executes_a_conversation_lease_with_current_abi():
    smoke = (DIR / "smoke.sh").read_text()
    assert '"dir": "conversations/thread"' in smoke
    assert '"root_ts": {"jsonSchema"' in smoke
    assert '"operationStartedAt": started_at' in smoke
    assert '"summary": "Synthetic summary"' in smoke
    assert '"links": {"continue": "https://example.com/conversation"}' in smoke
    assert "run_lease(lease, scope_dir=" in smoke
    assert 'assert result["outputs"] == {"root_ts": started_at, "state": message}' in smoke


def test_runtime_smoke_executes_review_metadata_abi_and_child_runner():
    pytest.importorskip("runwhen_capability", reason="metadata-only runtime job has no SDK")
    smoke = (DIR / "smoke.sh").read_text()
    block = (
        smoke.split("# The conversation ABI must work", 1)[1]
        .split("python3 - <<'PY'\n", 1)[1]
        .split("\nPY", 1)[0]
    )
    exec(compile(block, str(DIR / "smoke.sh"), "exec"), {"__name__": "__main__"})  # noqa: S102 -- execute only the repository-owned smoke block


def test_runtime_smoke_executes_large_python_inputs_without_truncation():
    pytest.importorskip("runwhen_capability", reason="metadata-only runtime job has no SDK")
    smoke = (DIR / "smoke.sh").read_text()
    block = (
        smoke.split("# Large Python task inputs must use the file transport.", 1)[1]
        .split("python3 - <<'PY'\n", 1)[1]
        .split("\nPY", 1)[0]
    )
    exec(compile(block, str(DIR / "smoke.sh"), "exec"), {"__name__": "__main__"})  # noqa: S102 -- execute only the repository-owned smoke block
