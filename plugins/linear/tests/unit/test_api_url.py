"""The connection's apiUrl input: the auth script checks it and writes LINEAR_API_URL, and every
task's curl sends its GraphQL request there (Linear's own endpoint when it is not set)."""

import importlib
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
CONNECTOR = yaml.safe_load((ROOT / "connectors/linear/connector.yaml").read_text())
METHOD = CONNECTOR["authMethods"]["api-key"]
DEFAULT = "https://api.linear.app/graphql"
COPIES = {
    "connector": ROOT / "connectors/linear/lib/linear_base",
    "event": ROOT / "events/linear-issue-changed/lib/linear_base",
    "base": ROOT / "skills/linear-base/lib/linear_base",
    "issues": ROOT / "skills/linear-issues/lib/linear_base",
    "conversation": ROOT / "conversations/issue/lib/linear_conversation",
}


def _graphql(key, package):
    name = f"linear_api_url_{key}"
    spec = importlib.util.spec_from_file_location(
        name, package / "__init__.py", submodule_search_locations=[str(package)]
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return importlib.import_module(f"{name}.graphql")


GRAPHQL = {key: _graphql(key, package) for key, package in COPIES.items()}


def _auth():
    spec = importlib.util.spec_from_file_location(
        "linear_auth_api_key", ROOT / "connectors/linear" / METHOD["script"]
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


auth = _auth()


def run(tmp_path, ref, api_url=None):
    """(exit code, $RW_AUTH_OUT_ENV as a dict or None, error JSON or None)."""
    ref_dir = tmp_path / "ref"
    ref_dir.mkdir()
    for key, value in ref.items():
        (ref_dir / key).write_text(value, encoding="utf-8")
    out_env, out_error = tmp_path / "out.env", tmp_path / "out.error"
    env = {
        "RW_AUTH_REF_DIR": str(ref_dir),
        "RW_AUTH_OUT_ENV": str(out_env),
        "RW_AUTH_OUT_ERROR": str(out_error),
    }
    if api_url is not None:
        env["RW_AUTH_INPUT_API_URL"] = api_url
    code = auth.main(env)
    parsed = None
    if out_env.exists():
        parsed = dict(line.split("=", 1) for line in out_env.read_text().splitlines())
    error = json.loads(out_error.read_text()) if out_error.exists() else None
    return code, parsed, error


# --- the auth script ---------------------------------------------------------------------------


def test_the_script_writes_the_key_and_linears_endpoint_by_default(tmp_path):
    code, env, error = run(tmp_path, {"apiKey": "lin_api_secret\n"})
    assert (code, error) == (0, None)
    assert env == {"LINEAR_API_KEY": "lin_api_secret", "LINEAR_API_URL": DEFAULT}
    assert list(env) == CONNECTOR["credentialTypes"]["linear/api-key"]["materialize"]["env"]


@pytest.mark.parametrize(
    ("given", "written"),
    [
        ("", DEFAULT),
        ("  ", DEFAULT),
        ("https://linear-215.sut.shared.runwhen.com", "https://linear-215.sut.shared.runwhen.com/graphql"),
        ("https://linear-215.sut.shared.runwhen.com/", "https://linear-215.sut.shared.runwhen.com/graphql"),
        ("https://Proxy.Example.com:8443/linear/graphql", "https://proxy.example.com:8443/linear/graphql"),
        (DEFAULT, DEFAULT),
    ],
)
def test_apiurl_is_used_and_a_bare_host_gets_graphql(tmp_path, given, written):
    code, env, error = run(tmp_path, {"apiKey": "lin_api_secret"}, given)
    assert (code, error) == (0, None)
    assert env["LINEAR_API_URL"] == written


@pytest.mark.parametrize(
    "given",
    [
        "http://api.linear.app/graphql",
        "ftp://api.linear.app/graphql",
        "api.linear.app/graphql",
        "https://user:lin_api_secret@api.linear.app/graphql",
        "https://lin_api_secret@api.linear.app/graphql",
        "https://api.linear.app/graphql?key=lin_api_secret",
        "https://api.linear.app/graphql#lin_api_secret",
        "https://api.linear.app/graph ql",
        "https://api.linear.app:port/graphql",
        "https:///graphql",
        "https://api.linear.app/graphql\nX=1",
    ],
)
def test_apiurl_must_be_https_without_credentials(tmp_path, given):
    code, env, error = run(tmp_path, {"apiKey": "lin_api_secret"}, given)
    assert (code, env) == (1, None)
    assert error["code"] == "invalid_input"
    assert "apiUrl" in error["message"]
    assert "lin_api_secret" not in error["message"]


def test_the_references_only_key_holds_the_api_key_whatever_its_name(tmp_path):
    """Until 0.7.0 the method was a native passthrough, which took a one-key reference whatever the
    key was called: those connections keep working."""
    code, env, _ = run(tmp_path, {"LINEAR_API_KEY": "lin_api_secret"})
    assert code == 0 and env["LINEAR_API_KEY"] == "lin_api_secret"


@pytest.mark.parametrize(
    ("ref", "message"),
    [
        ({}, "no key apiKey"),
        ({"one": "lin_api_secret", "two": "lin_api_secret"}, "unclear"),
        ({"apiKey": ""}, "empty"),
        ({"apiKey": "\n"}, "empty"),
        ({"apiKey": "lin_api secret"}, "single word"),
        ({"apiKey": "lin_api_secret\nmore"}, "single word"),
    ],
)
def test_a_bad_reference_is_refused_without_echoing_it(tmp_path, ref, message):
    code, env, error = run(tmp_path, ref)
    assert (code, env) == (1, None)
    assert error["code"] == "invalid_input"
    assert message in error["message"]
    assert "lin_api" not in error["message"]


# --- the connector ------------------------------------------------------------------------------


def test_the_method_runs_the_script_with_an_optional_apiurl_input():
    assert "native" not in METHOD
    assert METHOD["script"] == "auth/api_key.py"
    spec = METHOD["inputs"]["apiUrl"]
    assert spec["required"] is False
    assert spec["default"] == DEFAULT
    pattern = re.compile(spec["pattern"])
    assert pattern.search(DEFAULT) and pattern.search("https://linear-215.sut.shared.runwhen.com")
    for bad in ("http://api.linear.app/graphql", "https://u:p@api.linear.app/graphql", DEFAULT + "?k=1"):
        assert not pattern.search(bad)
    keys = [k["name"] for s in METHOD["setup"]["steps"] if s["type"] == "secret" for k in s["keys"]]
    assert keys == ["apiKey"]


def test_the_endpoint_is_not_a_secret_and_the_key_is():
    materialize = CONNECTOR["credentialTypes"]["linear/api-key"]["materialize"]
    assert materialize["env"] == ["LINEAR_API_KEY", "LINEAR_API_URL"]
    assert materialize["nonSecret"] == ["LINEAR_API_URL"]


# --- the tasks' curl -----------------------------------------------------------------------------


class Recorder:
    def __init__(self):
        self.argv = None

    def run(self, argv, timeout=None, check=None):
        self.argv = argv
        return SimpleNamespace(returncode=0, stdout='{"data": {"viewer": {"id": "u"}}}\n200', stderr="")


@pytest.mark.parametrize("copy", sorted(COPIES))
def test_every_copy_sends_to_the_url_template_never_a_literal_url(copy):
    graphql = GRAPHQL[copy]
    assert graphql.DEFAULT_URL == DEFAULT and graphql.URL_ENV == "LINEAR_API_URL"
    ctx = Recorder()
    graphql.query(ctx, "query { viewer { id } }")
    argv = ctx.argv
    at = argv.index("--expand-url")
    assert argv[at + 1] == "{{LINEAR_API_URL:trim}}"
    assert argv[argv.index(f"%LINEAR_API_URL={DEFAULT}") - 1] == "--variable"
    assert not [a for a in argv if a.startswith("https://")]


def _curl_is_new_enough():
    if not shutil.which("curl"):
        return False
    first = subprocess.run(["curl", "--version"], capture_output=True, text=True).stdout.split()[1]
    return tuple(int(p) for p in first.split(".")[:2]) >= (8, 3)


@pytest.mark.skipif(not _curl_is_new_enough(), reason="needs curl 8.3+ (--variable)")
def test_a_request_reaches_the_endpoint_in_linear_api_url(monkeypatch):
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append((self.path, self.headers.get("Authorization")))
            body = b'{"data": {"viewer": {"id": "u-me"}}}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("LINEAR_API_KEY", "lin_api_secret\n")
    monkeypatch.setenv("LINEAR_API_URL", f"http://127.0.0.1:{server.server_port}/sut/graphql\n")

    class Ctx:
        def run(self, argv, timeout=None, check=None):
            return subprocess.run(argv, capture_output=True, text=True, timeout=timeout)

    try:
        data = GRAPHQL["event"].query(Ctx(), "query { viewer { id } }")
    finally:
        server.shutdown()
        server.server_close()
    assert data == {"viewer": {"id": "u-me"}}
    assert seen == [("/sut/graphql", "lin_api_secret")]
