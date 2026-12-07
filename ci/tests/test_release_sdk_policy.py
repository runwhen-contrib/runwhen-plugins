"""Release tags use the SDK that validates their agent templates despite stale overrides."""

from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
AGENT_SDK = "73a6a3fa22fbfe5ae13b7b67fc76aa75315d33ae"


def release_sdk(tag: str, repository_ref: str) -> str:
    expression = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())["env"][
        "SDK_REF"
    ]
    assert expression.startswith("${{ ") and expression.endswith(" }}")
    expression = (
        expression[4:-3]
        .replace("github.ref_name", "tag")
        .replace("vars.SDK_REF", "repository_ref")
        .replace("&&", " and ")
        .replace("||", " or ")
    )
    return eval(
        expression,
        {"__builtins__": {}},
        {
            "tag": tag,
            "repository_ref": repository_ref,
            "startsWith": lambda value, prefix: value.startswith(prefix),
        },
    )


@pytest.mark.parametrize("plugin", ["github", "linear", "servicenow", "slack"])
@pytest.mark.parametrize("repository_ref", ["", "stale-sdk-ref"])
def test_agent_template_releases_use_the_required_sdk(plugin, repository_ref):
    assert release_sdk(f"{plugin}/v0.1.1", repository_ref) == AGENT_SDK


@pytest.mark.parametrize("repository_ref", ["", "configured-sdk-ref"])
@pytest.mark.parametrize("plugin", ["kubernetes", "postgres", "github-extra"])
def test_other_releases_preserve_the_repository_override(plugin, repository_ref):
    assert release_sdk(f"{plugin}/v1.0.0", repository_ref) == repository_ref
