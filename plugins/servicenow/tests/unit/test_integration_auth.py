"""The two auth methods' scripts (run as the executor runs them, with temp dirs) and their fit
with the credential type and the connection setup."""

import base64
import importlib.util
import io
import json
import urllib.error
from pathlib import Path

import pytest
import yaml

PLUGIN = Path(__file__).parents[2]
ENV_NAMES = ["SNOW_INSTANCE_URL", "SNOW_USERNAME", "SNOW_AUTH"]
INTEGRATION = yaml.safe_load((PLUGIN / "connectors" / "servicenow" / "connector.yaml").read_text())


def load(name):
    path = PLUGIN / "connectors" / "servicenow" / "auth" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"snow_auth_{name}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


basic = load("basic")
oauth_password = load("oauth_password")


def run(module, tmp_path, ref, inputs=None, **kwargs):
    """(exit code, parsed $RW_AUTH_OUT_ENV or None, error JSON or None)."""
    ref_dir = tmp_path / "ref"
    ref_dir.mkdir(exist_ok=True)
    for key, value in ref.items():
        (ref_dir / key).write_text(value, encoding="utf-8")
    out_env, out_error = tmp_path / "out.env", tmp_path / "out.error"
    env = {
        "RW_AUTH_REF_DIR": str(ref_dir),
        "RW_AUTH_OUT_ENV": str(out_env),
        "RW_AUTH_OUT_ERROR": str(out_error),
        "RW_AUTH_INPUT_INSTANCE_URL": "https://acme.service-now.com/",
    }
    env.update(inputs or {})
    code = module.main(env, **kwargs)
    parsed = None
    if out_env.exists():
        parsed = dict(line.split("=", 1) for line in out_env.read_text().splitlines())
    error = json.loads(out_error.read_text()) if out_error.exists() else None
    return code, parsed, error


def test_basic_writes_the_credential_types_names_in_order(tmp_path):
    code, env, error = run(basic, tmp_path, {"username": "svc", "password": "p@ss:w0rd\n"})
    assert (code, error) == (0, None)
    assert list(env) == ENV_NAMES
    assert env["SNOW_INSTANCE_URL"] == "https://acme.service-now.com"
    assert env["SNOW_USERNAME"] == "svc"
    assert env["SNOW_AUTH"] == "Basic " + base64.b64encode(b"svc:p@ss:w0rd").decode()


@pytest.mark.parametrize(
    ("ref", "inputs", "message"),
    [
        ({"username": "svc"}, None, "no key password"),
        ({"password": "x"}, None, "no key username"),
        ({"username": "", "password": "x"}, None, "empty"),
        ({"username": "a:b", "password": "x"}, None, "':'"),
        ({"username": "svc", "password": "x"}, {"RW_AUTH_INPUT_INSTANCE_URL": ""}, "required"),
        (
            {"username": "svc", "password": "x"},
            {"RW_AUTH_INPUT_INSTANCE_URL": "acme.service-now.com"},
            "http(s) URL",
        ),
    ],
)
def test_basic_refuses_a_bad_reference_or_input_without_echoing_the_password(
    tmp_path, ref, inputs, message
):
    code, env, error = run(basic, tmp_path, ref, inputs)
    assert (code, env) == (1, None)
    assert error["code"] == "invalid_input"
    assert message in error["message"]
    assert "password" not in error["message"] or "no key password" in error["message"]


class Reply(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def opener_for(captured, status=200, body=None):
    def opener(request, timeout):
        captured["url"] = request.full_url
        captured["body"] = request.data.decode()
        captured["timeout"] = timeout
        if status != 200:
            raise urllib.error.HTTPError(request.full_url, status, "x", {}, io.BytesIO(b"{}"))
        return Reply(json.dumps(body if body is not None else {"access_token": "tok-123"}).encode())

    return opener


OAUTH_REF = {"clientId": "cid", "clientSecret": "csec", "username": "svc", "password": "pw"}


def test_oauth_mints_a_token_with_the_password_grant(tmp_path):
    seen = {}
    code, env, error = run(oauth_password, tmp_path, OAUTH_REF, opener=opener_for(seen))
    assert (code, error) == (0, None)
    assert list(env) == ENV_NAMES
    assert env["SNOW_AUTH"] == "Bearer tok-123"
    assert env["SNOW_USERNAME"] == "svc"
    assert seen["url"] == "https://acme.service-now.com/oauth_token.do"
    assert (
        seen["body"]
        == "grant_type=password&client_id=cid&client_secret=csec&username=svc&password=pw"
    )


@pytest.mark.parametrize(
    ("status", "code"),
    [(401, "permission_denied"), (400, "permission_denied"), (503, "unreachable")],
)
def test_oauth_maps_a_refused_grant(tmp_path, status, code):
    exit_code, env, error = run(
        oauth_password, tmp_path, OAUTH_REF, opener=opener_for({}, status=status)
    )
    assert (exit_code, env) == (1, None)
    assert error["code"] == code
    assert "csec" not in error["message"] and "pw" not in error["message"].split()


def test_oauth_refuses_an_answer_without_a_token(tmp_path):
    _, _, error = run(oauth_password, tmp_path, OAUTH_REF, opener=opener_for({}, body={"nope": 1}))
    assert error["code"] == "internal"


def test_oauth_needs_all_four_reference_keys(tmp_path):
    ref = {k: v for k, v in OAUTH_REF.items() if k != "clientSecret"}
    _, _, error = run(oauth_password, tmp_path, ref, opener=opener_for({}))
    assert (error["code"], "clientSecret" in error["message"]) == ("invalid_input", True)


def test_both_methods_produce_the_credential_type_the_tasks_declare():
    types = INTEGRATION["credentialTypes"]
    assert list(types) == ["servicenow/api"]
    assert types["servicenow/api"]["materialize"]["env"] == ENV_NAMES
    assert set(types["servicenow/api"]["materialize"]["nonSecret"]) == {
        "SNOW_INSTANCE_URL",
        "SNOW_USERNAME",
    }
    methods = INTEGRATION["authMethods"]
    assert list(methods) == ["user", "basic", "oauth-password"]  # user is the default: first
    for name, method in methods.items():
        assert method["produces"] == "servicenow/api"
        assert (PLUGIN / "connectors" / "servicenow" / method["script"]).is_file(), name


def test_the_oauth_setup_asks_for_the_keys_the_script_reads():
    steps = INTEGRATION["authMethods"]["oauth-password"]["setup"]["steps"]
    keys = [k["name"] for s in steps if s["type"] == "secret" for k in s["keys"]]
    assert keys == ["clientId", "clientSecret", "username", "password"]
    steps = INTEGRATION["authMethods"]["basic"]["setup"]["steps"]
    keys = [k["name"] for s in steps if s["type"] == "secret" for k in s["keys"]]
    assert keys == ["username", "password"]
    steps = INTEGRATION["authMethods"]["user"]["setup"]["steps"]
    keys = [k["name"] for s in steps if s["type"] == "secret" for k in s["keys"]]
    assert keys == ["credentials"]


def test_user_is_the_method_papi_lists_first():
    """papi serves authMethods in jsonb key order (shorter names first, then bytewise), and a harness
    binds the first method it can fill. `user`, the one-key method, must come first there."""
    names = list(INTEGRATION["authMethods"])
    assert min(names, key=lambda n: (len(n.encode()), n.encode())) == "user"


def test_user_reads_one_key_split_on_the_first_colon(tmp_path):
    code, env, error = run(basic, tmp_path, {"credentials": "svc:p@ss:w0rd\n"})
    assert (code, error) == (0, None)
    assert list(env) == ENV_NAMES
    assert env["SNOW_USERNAME"] == "svc"
    assert env["SNOW_AUTH"] == "Basic " + base64.b64encode(b"svc:p@ss:w0rd").decode()


@pytest.mark.parametrize(
    ("ref", "message"),
    [
        ({"credentials": "svc"}, "must be <username>:<password>"),
        ({"credentials": ":pw-secret"}, "must be <username>:<password>"),
        ({"credentials": "svc:"}, "must be <username>:<password>"),
        ({"credentials": ""}, "empty"),
        ({}, "no key credentials"),
    ],
)
def test_user_refuses_a_bad_key_without_echoing_it(tmp_path, ref, message):
    code, env, error = run(basic, tmp_path, ref)
    assert (code, env) == (1, None)
    assert error["code"] == "invalid_input"
    assert message in error["message"]
    assert "pw-secret" not in error["message"]
