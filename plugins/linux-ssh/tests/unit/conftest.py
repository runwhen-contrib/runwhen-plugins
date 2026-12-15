"""Shared helpers: the connector's copy of linux_ssh on sys.path, the auth script, and a fake ctx
whose `run` answers sshexec invocations (by their remote command) the way a fixture does."""

import importlib.util
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
LIB = ROOT / "connectors/linux-ssh/lib"
if str(LIB) not in sys.path:
    sys.path.insert(0, str(LIB))

NOW = datetime(2026, 12, 14, 10, 0, 0, tzinfo=timezone.utc)


def load_auth():
    spec = importlib.util.spec_from_file_location("linux_ssh_auth", ROOT / "connectors/linux-ssh/auth/ssh_login.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeCtx:
    """ctx.run answers from `answers`: {remote command or "hosts": (rc, stdout, stderr)}, or a
    callable(argv) -> (rc, stdout, stderr). Every argv is kept in `calls`."""

    def __init__(self, answers, resource=None, settings=None):
        self.answers = answers
        self.calls = []
        self.errors = []
        self.resource = resource or {"type": "linux-ssh/host", "name": "h1", "path": "linux-ssh/connections/c/hosts/h1"}
        self.settings = SimpleNamespace(**(settings or {}))

    def now(self):
        return NOW

    def error(self, code, message, scope=None):
        self.errors.append((code, message, scope))

    def run(self, argv, env=None, timeout=None, check=None):
        self.calls.append((list(argv), dict(env or {})))
        if callable(self.answers):
            rc, out, err = self.answers(argv)
        else:
            key = "hosts" if argv[4] == "hosts" else argv[-1]
            if key not in self.answers:
                raise AssertionError(f"unexpected call {argv!r}")
            rc, out, err = self.answers[key]
        return subprocess.CompletedProcess(argv, rc, out, err)


@pytest.fixture
def fake_ctx():
    return FakeCtx
