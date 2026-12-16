"""Connector methods use only supported secret stores and declare AWS fields."""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def test_shipped_auth_methods_do_not_accept_retired_stores():
    for path in sorted((ROOT / "plugins").glob("*/connectors/*/connector.yaml")):
        for name, method in (yaml.safe_load(path.read_text()).get("authMethods") or {}).items():
            assert not {"vault", "papi", "file"}.intersection(method["accepts"]), (path, name)


def test_aws_secret_steps_declare_required_pair_and_optional_session_token():
    methods = yaml.safe_load((ROOT / "plugins/aws/connectors/aws/connector.yaml").read_text())[
        "authMethods"
    ]
    expected = [
        {"name": "AWS_ACCESS_KEY_ID", "title": "Access key ID"},
        {"name": "AWS_SECRET_ACCESS_KEY", "title": "Secret access key"},
        {"name": "AWS_SESSION_TOKEN", "title": "Session token", "optional": True},
    ]
    for name in ("access-key", "assume-role"):
        secret = next(step for step in methods[name]["setup"]["steps"] if step["type"] == "secret")
        assert secret["keys"] == expected
        assert "aws-access-key" in methods[name]["accepts"]
    assert "setup" not in methods["cloud-identity"]
