"""connectors/git/auth/https-token.py: the `token` auth method of the git integration."""

import importlib.util

import pytest
from conftest import PLUGIN

SPEC = importlib.util.spec_from_file_location(
    "git_auth_token", PLUGIN / "connectors" / "git" / "auth" / "https-token.py"
)
auth = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(auth)

TOKEN = "ghp_secretsecretsecret"


def _env(tmp_path, files, **inputs):
    ref = tmp_path / "ref"
    ref.mkdir()
    for name, text in files.items():
        (ref / name).write_text(text)
    env = {
        "RW_AUTH_REF_DIR": str(ref),
        "RW_AUTH_OUT_ENV": str(tmp_path / "out.env"),
        "RW_AUTH_OUT_ERROR": str(tmp_path / "err.json"),
    }
    env.update({f"RW_AUTH_INPUT_{k.upper()}": v for k, v in inputs.items()})
    return env


@pytest.mark.parametrize("key", ["token", "GIT_TOKEN", "gitToken", "value"])
def test_token_from_any_accepted_key(tmp_path, key):
    env = _env(tmp_path, {key: TOKEN + "\n"})
    assert auth.main(env) == 0
    assert (tmp_path / "out.env").read_text() == f"GIT_USERNAME=x-access-token\nGIT_TOKEN={TOKEN}\n"


def test_username_input(tmp_path):
    env = _env(tmp_path, {"token": TOKEN}, username="deploy-bot")
    assert auth.main(env) == 0
    assert "GIT_USERNAME=deploy-bot\n" in (tmp_path / "out.env").read_text()


@pytest.mark.parametrize(
    "files",
    [{}, {"token": ""}, {"token": TOKEN, "value": TOKEN}, {"gitToken": TOKEN, "GIT_TOKEN": TOKEN}, {"token": "a\nb"}],
)
def test_bad_reference_is_invalid_input_and_never_echoes_the_token(tmp_path, files, capsys):
    env = _env(tmp_path, files)
    assert auth.main(env) == 1
    err = (tmp_path / "err.json").read_text()
    assert '"code": "invalid_input"' in err and TOKEN not in err
    assert TOKEN not in capsys.readouterr().err
    assert not (tmp_path / "out.env").exists()


def test_papi_store_fields(tmp_path):
    """A connection whose token went to papi's store as secretValues: every field camel-cased."""
    env = _env(tmp_path, {"gitToken": TOKEN, "gitUsername": "lift-sync", "gitAuthMethod": "token"})
    assert auth.main(env) == 0
    assert (tmp_path / "out.env").read_text() == f"GIT_USERNAME=lift-sync\nGIT_TOKEN={TOKEN}\n"


def test_username_input_wins_over_the_stored_one(tmp_path):
    env = _env(tmp_path, {"gitToken": TOKEN, "gitUsername": "stored"}, username="deploy-bot")
    assert auth.main(env) == 0
    assert "GIT_USERNAME=deploy-bot\n" in (tmp_path / "out.env").read_text()


def test_empty_stored_username_falls_back_to_x_access_token(tmp_path):
    env = _env(tmp_path, {"gitToken": TOKEN, "gitUsername": ""})
    assert auth.main(env) == 0
    assert "GIT_USERNAME=x-access-token\n" in (tmp_path / "out.env").read_text()


def test_multiline_stored_username_is_refused(tmp_path):
    env = _env(tmp_path, {"gitToken": TOKEN, "gitUsername": "a\nGIT_TOKEN=evil"})
    assert auth.main(env) == 1
    assert not (tmp_path / "out.env").exists()


def test_multiline_username_is_refused(tmp_path):
    env = _env(tmp_path, {"token": TOKEN}, username="a\nGIT_TOKEN=evil")
    assert auth.main(env) == 1


def test_public_auth_produces_only_an_explicit_public_marker(tmp_path):
    spec = importlib.util.spec_from_file_location(
        "git_auth_public", PLUGIN / "connectors" / "git" / "auth" / "public.py"
    )
    public = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(public)
    out = tmp_path / "public.env"
    assert public.main({"RW_AUTH_OUT_ENV": str(out), "GIT_TOKEN": TOKEN}) == 0
    assert out.read_text() == "GIT_AUTH_METHOD=public\n"
    assert TOKEN not in out.read_text() and "GIT_TOKEN" not in out.read_text()
