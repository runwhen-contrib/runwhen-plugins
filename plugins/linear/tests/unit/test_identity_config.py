"""The connector exposes the authority needed for explicit event actor links."""

import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace
from datetime import datetime, timezone

from jsonschema import Draft202012Validator
import yaml

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "connectors/linear/lib/linear_base"
SPEC = importlib.util.spec_from_file_location(
    "linear_connector_tests", PACKAGE / "__init__.py", submodule_search_locations=[str(PACKAGE)]
)
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)
check = importlib.import_module("linear_connector_tests.check")
ORG = "dc844923-f9a4-40a3-825c-dea7747e57d6"


def test_event_identity_is_optional_but_requires_an_organization_uuid_when_given():
    doc = yaml.safe_load((ROOT / "connectors/linear/connector.yaml").read_text())
    field = doc["authMethods"]["api-key"]["inputs"]["eventIdentity"]
    assert field.get("required", False) is False
    validator = Draft202012Validator(field["schema"])
    validator.validate({"authority": ORG})
    for invalid in (
        {},
        {"authority": ""},
        {"authority": "not-an-org"},
        {"authority": ORG, "botUserId": "u-1"},
    ):
        assert list(validator.iter_errors(invalid))


def test_permission_check_returns_organization_id_for_event_setup(monkeypatch):
    monkeypatch.setattr(
        check,
        "query",
        lambda *_: {"viewer": {"id": "u-me", "name": "RunWhen", "organization": {"id": ORG}}},
    )
    result = check.check(
        SimpleNamespace(now=lambda: datetime(2026, 12, 7, tzinfo=timezone.utc)), []
    )
    assert result["viewer"] == {"id": "u-me", "name": "RunWhen", "organizationId": ORG}
