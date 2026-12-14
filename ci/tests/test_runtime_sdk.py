"""Runtime SDK identity must distinguish unreleased commits sharing a package version."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DIR = ROOT / "runtimes" / "universal"
SDK_REF = "d24902cfd070c37fbf33b41790f3f6abc229132e"


def test_runtime_installs_the_conversation_aware_sdk_at_an_immutable_commit():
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


def test_runtime_smoke_executes_a_conversation_lease_with_current_abi():
    smoke = (DIR / "smoke.sh").read_text()
    assert '"dir": "conversations/thread"' in smoke
    assert '"root_ts": {"jsonSchema"' in smoke
    assert '"operationStartedAt": started_at' in smoke
    assert '"summary": "Synthetic summary"' in smoke
    assert '"links": {"continue": "https://example.com/conversation"}' in smoke
    assert 'run_lease(lease, scope_dir=' in smoke
    assert 'assert result["outputs"] == {"root_ts": started_at, "state": message}' in smoke
