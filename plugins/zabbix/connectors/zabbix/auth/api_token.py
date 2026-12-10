"""Auth script for the `api-token` method of the zabbix connector (D67, CONTRACTS F7).

Runs in the executor before the task script. It turns the credential reference (a Secret, Vault
path or file holding a Zabbix API token under the key `token`) and the connection's inputs
`frontendUrl` and `apiPath` into the `zabbix/api` environment, by writing `NAME=value` lines to
$RW_AUTH_OUT_ENV:

    ZABBIX_URL        the API endpoint: frontendUrl + apiPath (https://zabbix.example.com/api_jsonrpc.php)
    ZABBIX_AUTH       the API token, which tasks send as `Authorization: Bearer <token>` (Zabbix 6.4+)
    ZABBIX_AUTH_TYPE  `token`: the user.checkAuthentication parameter that takes ZABBIX_AUTH

Reference: the key `token` of $RW_AUTH_REF_DIR. Inputs: $RW_AUTH_INPUT_FRONTEND_URL,
$RW_AUTH_INPUT_API_PATH (default /api_jsonrpc.php). A Zabbix API token is 64 hexadecimal
characters (Users > API tokens); anything else is refused here, before a task sends it.
On a bad reference or input it writes one `{code, message}` JSON line to $RW_AUTH_OUT_ERROR and
exits 1. It never prints the token, and no message it writes contains it.
"""

import json
import os
import re
import sys

URL = re.compile(r"^https?://[^/\s]+$")
API_PATH = re.compile(r"^(/[A-Za-z0-9._~-]+)*/api_jsonrpc\.php$")
DEFAULT_API_PATH = "/api_jsonrpc.php"
TOKEN = re.compile(r"^[0-9a-fA-F]{64}$")
KEY = "token"


class AuthError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def read_key(ref_dir, key):
    """One reference key's text; a single trailing newline (from `echo` or an editor) is dropped."""
    if not ref_dir or not os.path.isdir(ref_dir):
        raise AuthError("invalid_input", "the credential reference was not materialized")
    path = os.path.join(ref_dir, key)
    if not os.path.exists(path):
        raise AuthError("invalid_input", f"the credential reference has no key {key}")
    try:
        with open(path, encoding="utf-8", newline="") as handle:
            text = handle.read()
    except (OSError, UnicodeDecodeError):
        raise AuthError("invalid_input", f"the credential key {key} cannot be read as text") from None
    if text.endswith("\r\n"):
        text = text[:-2]
    elif text.endswith("\n"):
        text = text[:-1]
    text = text.strip()
    if not text:
        raise AuthError("invalid_input", f"the credential key {key} is empty")
    if any(c in text for c in "\r\n\x00"):
        raise AuthError("invalid_input", f"the credential key {key} must be a single line")
    return text


def endpoint(env):
    """frontendUrl + apiPath, checked."""
    url = (env.get("RW_AUTH_INPUT_FRONTEND_URL") or "").strip().rstrip("/")
    if not url:
        raise AuthError("invalid_input", "input frontendUrl is required")
    if not URL.match(url):
        raise AuthError(
            "invalid_input",
            "input frontendUrl must be scheme and host only, e.g. https://zabbix.example.com; put a path in apiPath",
        )
    path = (env.get("RW_AUTH_INPUT_API_PATH") or "").strip() or DEFAULT_API_PATH
    if not API_PATH.match(path):
        raise AuthError(
            "invalid_input",
            "input apiPath must be the path of api_jsonrpc.php, e.g. /api_jsonrpc.php or /zabbix/api_jsonrpc.php",
        )
    return url + path


def build(env):
    """The zabbix/api environment as an ordered list of (NAME, value)."""
    url = endpoint(env)
    token = read_key(env.get("RW_AUTH_REF_DIR"), KEY)
    if not TOKEN.match(token):
        raise AuthError(
            "invalid_input",
            "the credential key token is not a Zabbix API token (64 hexadecimal characters, from Users > API tokens)",
        )
    return [("ZABBIX_URL", url), ("ZABBIX_AUTH", token), ("ZABBIX_AUTH_TYPE", "token")]


def main(env=None):
    env = os.environ if env is None else env
    try:
        pairs = build(env)
        out = env.get("RW_AUTH_OUT_ENV")
        if not out:
            raise AuthError("internal", "RW_AUTH_OUT_ENV is not set")
        with open(out, "w", encoding="utf-8") as handle:
            handle.writelines(f"{name}={value}\n" for name, value in pairs)
    except AuthError as exc:
        target = env.get("RW_AUTH_OUT_ERROR")
        if target:
            with open(target, "w", encoding="utf-8") as handle:
                handle.write(json.dumps({"code": exc.code, "message": exc.message}) + "\n")
        print(f"auth/api_token.py: {exc.message}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
