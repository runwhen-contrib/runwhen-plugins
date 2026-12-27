import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from release_check import check_tag, parse_tag


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    plugin = tmp_path / "plugins" / "kubernetes"
    plugin.mkdir(parents=True)
    (plugin / "plugin.yaml").write_text(
        "name: kubernetes\nversion: 0.1.0\ndescription: x\nrequires: {}\n"
    )
    return tmp_path


def test_parse_tag_release():
    assert parse_tag("kubernetes/v0.1.0") == ("kubernetes", "0.1.0")


def test_parse_tag_rc():
    assert parse_tag("postgres/v1.2.3-rc.1") == ("postgres", "1.2.3-rc.1")


@pytest.mark.parametrize(
    "tag",
    ["kubernetes/0.1.0", "v0.1.0", "kubernetes/v1.2", "Kube/v1.0.0"],
)
def test_parse_tag_rejects_malformed(tag):
    with pytest.raises(ValueError):
        parse_tag(tag)


def test_check_tag_ok(repo):
    check_tag("kubernetes/v0.1.0", repo)


def test_check_tag_unknown_plugin_dir(repo):
    with pytest.raises(ValueError):
        check_tag("nope/v1.0.0", repo)


def test_check_tag_version_mismatch(repo):
    with pytest.raises(ValueError, match="0.2.0"):
        check_tag("kubernetes/v0.2.0", repo)


def test_plugin_tools_release_and_pr_checks_use_approved_immutable_sdks():
    import re

    import yaml

    workflows = Path(__file__).resolve().parents[2] / ".github" / "workflows"
    release = yaml.safe_load((workflows / "release.yml").read_text())
    checks = yaml.safe_load((workflows / "plugins.yml").read_text())
    release_pin = re.match(
        r"\$\{\{\s*startsWith\(github.ref_name, 'plugin-tools/v2\.3\.'\) && '([0-9a-f]{40})' \|\| "
        r"startsWith\(github.ref_name, 'plugin-tools/v'\) && '([0-9a-f]{40})' \|\| ",
        release["env"]["SDK_REF"],
    )
    assert release_pin, "plugin-tools releases must select their SDK before any repository override"
    # 2.3.x is gated on the SDK that knows subjects, conversation v2 and per-field credential references;
    # 1.0.0 to 2.2.x keep the reviewed credential-free commit so those tags stay reproducible.
    assert release_pin.group(1) == "40ca1aba26184ac068c7169a72f94c648435e4af"
    assert release_pin.group(2) == "9e4a9413aafb4b4d25ce7cb0aa4e066b377bd674"
    # Plugin PR checks use the authoring SDK with credential field references, file inputs and
    # conversation v2. Runtime smoke tests install their image's SDK separately; release tags keep their own pins.
    assert checks["env"]["SDK_REF"] == "373da830afb85e8635780706ccce7a4fe5e1535a"
    assert "SDK_REF" not in checks["jobs"]["plugin"].get("env", {})
    assert "SDK_REF" not in checks["jobs"]["ci"].get("env", {})
    install = checks["jobs"]["ci"]["steps"][2]["run"]
    assert "runwhen-capability@${SDK_REF}" in install
    ci_steps = {step.get("name"): step for step in checks["jobs"]["ci"]["steps"]}
    assert "--ignore=ci/tests/test_runtime_sdk.py" in ci_steps["Plugin tooling tests"]["run"]
    assert (
        "runwhen-capability@e6b03bd29966e7213b3dc43129864ef7db5518e5"
        in ci_steps["Install runtime SDK"]["run"]
    )
    runtime_install = ci_steps["Install runtime SDK"]["run"]
    assert "--force-reinstall --no-deps" in runtime_install
    assert 'read_text("direct_url.json")' in runtime_install
    assert '["vcs_info"]["commit_id"] == sys.argv[1]' in runtime_install
    assert ci_steps["Runtime SDK smoke tests"]["run"] == (
        "python -m pytest ci/tests/test_runtime_sdk.py -q"
    )
    # Conversation plugins keep the conversation SDK; the rest keep their reviewed pin and other overrides.
    assert release["env"]["SDK_REF"][release_pin.end() :] == (
        "(startsWith(github.ref_name, 'servicenow/v3.1.') || startsWith(github.ref_name, 'linear/v1.2.') || "
        "startsWith(github.ref_name, 'linear/v1.3.') || "
        "startsWith(github.ref_name, 'splunk/v0.4.') || startsWith(github.ref_name, 'splunk/v0.5.') || "
        "startsWith(github.ref_name, 'core/v0.2.')) "
        "&& '373da830afb85e8635780706ccce7a4fe5e1535a' || "
        "(startsWith(github.ref_name, 'servicenow/v2.') || startsWith(github.ref_name, 'zabbix/v0.2.') || "
        "startsWith(github.ref_name, 'bigpanda/v0.2.') || startsWith(github.ref_name, 'splunk/v0.2.') || "
        "startsWith(github.ref_name, 'aws/v0.4.') || startsWith(github.ref_name, 'kubernetes/v0.11.') || "
        "startsWith(github.ref_name, 'alertmanager/v0.2.') || startsWith(github.ref_name, 'nvidia-ufm/v0.2.') || "
        "startsWith(github.ref_name, 'github/v2.') || startsWith(github.ref_name, 'linear/v1.') || "
        "startsWith(github.ref_name, 'slack/v2.') || startsWith(github.ref_name, 'servicenow/v3.') || "
        "startsWith(github.ref_name, 'splunk/v0.3.') || startsWith(github.ref_name, 'alertmanager/v0.3.') || "
        "startsWith(github.ref_name, 'nvidia-ufm/v0.3.') || startsWith(github.ref_name, 'prometheus/v0.2.') || "
        "startsWith(github.ref_name, 'jenkins/v0.4.') || startsWith(github.ref_name, 'netcool/v0.4.') || "
        "startsWith(github.ref_name, 'xmatters/v0.4.') || startsWith(github.ref_name, 'postgres/v0.4.') || "
        "startsWith(github.ref_name, 'azure/v0.4.') || startsWith(github.ref_name, 'gcp/v0.4.') || "
        "startsWith(github.ref_name, 'linux-ssh/v0.2.') || startsWith(github.ref_name, 'harness/v0.2.') || "
        "startsWith(github.ref_name, 'carbon-black-app-control/v0.2.') || "
        "startsWith(github.ref_name, 'dynatrace/v0.2.')) && '40ca1aba26184ac068c7169a72f94c648435e4af' || "
        "(startsWith(github.ref_name, 'github/v') || startsWith(github.ref_name, 'servicenow/v') || "
        "startsWith(github.ref_name, 'slack/v') || startsWith(github.ref_name, 'linear/v')) && '8b8be8618125669c537d0d26f886cd6b9c2f4d02' || "
        "(startsWith(github.ref_name, 'core/v') || "
        "startsWith(github.ref_name, 'kubernetes/v')) && "
        "'44a10af4b601fb782190831b1844886c9a160e1c' || vars.SDK_REF }}"
    )


def test_plugin_tools_release_cannot_skip_sdk_gates_with_an_empty_repository_override():
    import yaml

    workflow = Path(__file__).resolve().parents[2] / ".github/workflows/release.yml"
    release = yaml.safe_load(workflow.read_text())
    # A nonempty immutable first branch makes SDK_REF nonempty for plugin-tools/v* even when
    # vars.SDK_REF is empty. None of the release gates may replace that environment or use vars.
    assert release["env"]["SDK_REF"].startswith(
        "${{ startsWith(github.ref_name, 'plugin-tools/v2.3.') && '40ca1aba26184ac068c7169a72f94c648435e4af' || "
        "startsWith(github.ref_name, 'plugin-tools/v') && '9e4a9413aafb4b4d25ce7cb0aa4e066b377bd674' || "
    )
    job = release["jobs"]["release"]
    assert "SDK_REF" not in job.get("env", {})
    by_name = {step.get("name"): step for step in job["steps"]}
    for name in (
        "Install rwtask",
        "Validate",
        "Test (replay recorded fixtures)",
        "Compile",
        "Create release",
    ):
        step = by_name[name]
        assert step["if"] == "env.SDK_REF != ''"
        assert "SDK_REF" not in step.get("env", {})


def test_release_sdk_selection_by_tag():
    """Evaluate the SDK_REF expression for tags: current releases use main, older tags keep their pins."""
    import re

    import yaml

    expr = yaml.safe_load(
        (Path(__file__).resolve().parents[2] / ".github/workflows/release.yml").read_text()
    )["env"]["SDK_REF"]
    body = expr[len("${{") : -len("}}")].strip()

    def pick(tag):
        # startsWith(...) chains of && / || over string literals: evaluate with python semantics.
        py = re.sub(r"startsWith\(github\.ref_name, ('[^']*')\)", lambda m: f"tag.startswith({m.group(1)})", body)
        py = py.replace("&&", " and ").replace("||", " or ")
        return eval(py, {"tag": tag, "vars": type("V", (), {"SDK_REF": "var"})()})  # noqa: S307

    main = "40ca1aba26184ac068c7169a72f94c648435e4af"
    for tag in (
        "plugin-tools/v2.3.0",
        "servicenow/v2.0.0",
        "zabbix/v0.2.0",
        "bigpanda/v0.2.0",
        "splunk/v0.2.0",
        "aws/v0.4.0",
        "kubernetes/v0.11.0",
        "alertmanager/v0.2.0",
        "nvidia-ufm/v0.2.0",
        "github/v2.0.0",
        "linear/v1.0.0",
        "slack/v2.0.0",
        "servicenow/v3.0.0",
        "splunk/v0.3.0",
        "alertmanager/v0.3.0",
        "nvidia-ufm/v0.3.0",
        "prometheus/v0.2.0",
        "jenkins/v0.4.0",
        "netcool/v0.4.0",
        "xmatters/v0.4.0",
        "kubernetes/v0.11.1",
        "alertmanager/v0.3.1",
        "prometheus/v0.2.1",
        "jenkins/v0.4.1",
        "zabbix/v0.2.1",
        "postgres/v0.4.0",
        "azure/v0.4.0",
        "gcp/v0.4.0",
        "linux-ssh/v0.2.0",
        "harness/v0.2.0",
        "carbon-black-app-control/v0.2.0",
        "dynatrace/v0.2.0",
    ):
        assert pick(tag) == main, tag
    # Their releases before per-field credential references keep whatever the repository variable names.
    for tag in ("postgres/v0.3.0", "azure/v0.3.0", "gcp/v0.3.0", "linux-ssh/v0.1.0", "harness/v0.1.1",
                "dynatrace/v0.1.2"):
        assert pick(tag) == "var", tag
    # Their one-key predecessors keep the pins they were released with.
    for tag in ("jenkins/v0.2.0", "netcool/v0.2.0", "xmatters/v0.2.1", "prometheus/v0.1.0"):
        assert pick(tag) == "var", tag
    # Templates that set subscription concurrency need the SDK that accepts it (runwhen-capability #74).
    for tag in ("servicenow/v3.1.0", "linear/v1.2.0"):
        assert pick(tag) == "373da830afb85e8635780706ccce7a4fe5e1535a", tag
    assert pick("linear/v1.1.0") == main
    assert pick("plugin-tools/v2.2.0") == "9e4a9413aafb4b4d25ce7cb0aa4e066b377bd674"
    for tag in ("servicenow/v1.0.1", "slack/v1.0.1", "github/v1.1.0", "linear/v0.5.0"):
        assert pick(tag) == "8b8be8618125669c537d0d26f886cd6b9c2f4d02", tag
    assert pick("kubernetes/v0.10.0") == "44a10af4b601fb782190831b1844886c9a160e1c"
    assert pick("core/v0.1.0") == "44a10af4b601fb782190831b1844886c9a160e1c"
