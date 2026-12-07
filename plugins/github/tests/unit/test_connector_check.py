"""Readiness checks attest exact requested rules from authenticated App permissions."""

import importlib.util
import sys
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from runwhen_capability.contracts import permission_hash
from runwhen_capability.rwerrors import RwError
from test_github import ROOT, load


def script(monkeypatch, installation):
    api = load("connectors/github", "github_check_api")
    monkeypatch.setitem(sys.modules, "github_api", api)
    monkeypatch.setenv("GITHUB_INSTALLATION_ID", "5")
    monkeypatch.setenv("GITHUB_APP_ID", "3")
    monkeypatch.setenv("GITHUB_BOT_USER_ID", "8")
    monkeypatch.setenv("GITHUB_INSTALLATION_STATUS", "active")
    spec = importlib.util.spec_from_file_location(
        "github_check_script", ROOT / "connectors/github/scripts/check.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    called = []

    def call(ctx, path, **kw):
        called.append((path, kw))
        return installation if path == "/app/installations/5" else {"repositories": [{"id": 7}]}

    monkeypatch.setattr(module, "call", call)
    return module, called


def context():
    return SimpleNamespace(now=lambda: datetime(2026, 12, 7, tzinfo=UTC))


def test_healthy_app_reports_definite_grants_for_exact_requested_rules(monkeypatch):
    module, calls = script(
        monkeypatch,
        {
            "id": 5,
            "app_id": 3,
            "suspended_at": None,
            "permissions": {
                "metadata": "read",
                "issues": "read",
                "pull_requests": "write",
                "checks": "write",
            },
        },
    )
    rules = [
        {"permission": "metadata", "access": "read"},
        {"permission": "issues", "access": "read"},
        {"permission": "pull_requests", "access": "write"},
        {"permission": "checks", "access": "write"},
    ]
    access = module.main(context(), rules)["access"]
    assert [v["verdict"] for v in access["rules"]] == ["granted"] * 4
    assert [v["rule"] for v in access["rules"]] == rules
    assert [v["hash"] for v in access["rules"]] == [permission_hash(rule) for rule in rules]
    assert calls == [
        ("/app/installations/5", {"app": True}),
        ("/installation/repositories?per_page=1", {}),
    ]


def test_read_only_or_missing_permissions_never_grant_write(monkeypatch):
    module, _ = script(
        monkeypatch,
        {"id": 5, "app_id": 3, "permissions": {"pull_requests": "read", "contents": "admin"}},
    )
    rules = [
        {"permission": "pull_requests", "access": "read"},
        {"permission": "pull_requests", "access": "write"},
        {"permission": "checks", "access": "write"},
        {"permission": "unknown", "access": "read"},
        {"permission": "contents", "access": "read"},
    ]
    assert [e["verdict"] for e in module.main(context(), rules)["access"]["rules"]] == [
        "granted",
        "denied",
        "denied",
        "denied",
        "granted",
    ]


@pytest.mark.parametrize(
    "installation",
    [
        {"id": 6, "app_id": 3, "permissions": {"checks": "write"}},
        {"id": 5, "app_id": 4, "permissions": {"checks": "write"}},
        {
            "id": 5,
            "app_id": 3,
            "suspended_at": "2026-12-07T00:00:00Z",
            "permissions": {"checks": "write"},
        },
    ],
)
def test_wrong_installation_app_or_suspension_rejects_check(monkeypatch, installation):
    module, _ = script(monkeypatch, installation)
    with pytest.raises(RwError):
        module.main(context(), [{"permission": "checks", "access": "write"}])


def test_uninstalled_app_does_not_report_grants(monkeypatch):
    module, _ = script(monkeypatch, {})

    def missing(*a, **kw):
        raise RwError("not_found", "GitHub installation unavailable")

    monkeypatch.setattr(module, "call", missing)
    with pytest.raises(RwError):
        module.main(context(), [{"permission": "checks", "access": "write"}])
