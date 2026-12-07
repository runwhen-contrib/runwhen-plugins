"""Runner-only App authentication retains delivery access after installation revocation."""

import base64
import importlib.util
import json
import subprocess
from pathlib import Path
from urllib.error import HTTPError

import pytest

ROOT = Path(__file__).resolve().parents[2]


def auth():
    spec = importlib.util.spec_from_file_location(
        "github_app_auth", ROOT / "connectors/github/auth/app.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def key_env(tmp_path):
    key = tmp_path / "privateKey"
    subprocess.run(
        [
            "openssl",
            "genpkey",
            "-algorithm",
            "RSA",
            "-pkeyopt",
            "rsa_keygen_bits:2048",
            "-out",
            str(key),
        ],
        check=True,
        capture_output=True,
    )
    return {
        "RW_AUTH_REF_DIR": str(tmp_path),
        "RW_AUTH_INPUT_APP_ID": "3",
        "RW_AUTH_INPUT_INSTALLATION_ID": "5",
        "RW_AUTH_INPUT_EVENT_IDENTITY": '{"authority":"5","botUserId":"8"}',
    }


def test_real_rs256_signature_and_bounded_claims(key_env, tmp_path):
    api = auth()
    key = Path(key_env["RW_AUTH_REF_DIR"]) / "privateKey"
    token = api.jwt("3", key, 1000)
    header, payload, signature = token.split(".")
    assert json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))) == {
        "iss": "3",
        "iat": 940,
        "exp": 1540,
    }
    sig = tmp_path / "signature"
    sig.write_bytes(base64.urlsafe_b64decode(signature + "=" * (-len(signature) % 4)))
    pub = tmp_path / "publicKey"
    subprocess.run(
        ["openssl", "pkey", "-in", str(key), "-pubout", "-out", str(pub)],
        capture_output=True,
        check=True,
    )
    result = subprocess.run(
        ["openssl", "dgst", "-sha256", "-verify", str(pub), "-signature", str(sig)],
        input=(header + "." + payload).encode(),
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0


@pytest.mark.parametrize("state", ["active", "suspended", "deleted"])
def test_auth_outputs_only_tokens_and_verified_identity(key_env, monkeypatch, state):
    api = auth()

    def request(path, token, body=None):
        if path == "/app":
            return {"id": 3, "slug": "review-bot"}
        if path.startswith("/users/"):
            assert token == ("synthetic-installation-token" if state == "active" else None)
            return {"id": 8, "login": "review-bot[bot]"}
        if path.endswith("/access_tokens"):
            return {"token": "synthetic-installation-token"}
        if state == "deleted":
            raise HTTPError("https://api.github.com", 404, "not found", {}, None)
        return {
            "id": 5,
            "app_id": 3,
            "suspended_at": "2026-12-07T00:00:00Z" if state == "suspended" else None,
        }

    monkeypatch.setattr(api, "request", request)
    result = dict(api.build(key_env))
    assert result["GITHUB_INSTALLATION_ID"] == "5"
    assert result["GITHUB_APP_JWT"].count(".") == 2
    assert result["GITHUB_INSTALLATION_TOKEN"] == (
        "synthetic-installation-token" if state == "active" else ""
    )
    assert "PRIVATE KEY" not in json.dumps(result)
    assert result["GITHUB_INSTALLATION_STATUS"] == ("unavailable" if state == "deleted" else state)


def test_auth_rejects_bot_or_app_identity_spoof(key_env, monkeypatch):
    api = auth()
    monkeypatch.setattr(api, "request", lambda path, *args, **kw: {"id": 4, "slug": "wrong-app"})
    with pytest.raises(ValueError):
        api.build(key_env)
