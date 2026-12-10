"""Auth script for the `password` method of the zabbix connector (D67, CONTRACTS F7).

Runs in the executor before the task script. It logs in with user.login (`username` and
`password` from the credential reference's keys `user` and `password`) at the API endpoint the
connection's inputs `frontendUrl` and `apiPath` name, and writes the `zabbix/api` environment to
$RW_AUTH_OUT_ENV:

    ZABBIX_URL        the API endpoint: frontendUrl + apiPath
    ZABBIX_AUTH       the session id user.login returned, which tasks send as `Authorization: Bearer <id>`
    ZABBIX_AUTH_TYPE  `sessionid`: the user.checkAuthentication parameter that takes ZABBIX_AUTH

The session lives on the Zabbix server until the user's Auto-logout expires it; nothing is cached
here, so every task run opens one session. Prefer the api-token method; with this one, set an
Auto-logout (e.g. 15m) on the service user.
On a bad reference, input or login it writes one `{code, message}` JSON line to
$RW_AUTH_OUT_ERROR and exits 1. It never prints a secret, and no message it writes contains one.
"""

import json
import os
import re
import sys
import urllib.error
import urllib.request

URL = re.compile(r"^https?://[^/\s]+$")
API_PATH = re.compile(r"^(/[A-Za-z0-9._~-]+)*/api_jsonrpc\.php$")
DEFAULT_API_PATH = "/api_jsonrpc.php"
SESSION = re.compile(r"^[0-9A-Za-z]{16,128}$")
TIMEOUT = 30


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


def login(url, username, password, opener=urllib.request.urlopen):
    """The session id user.login returns, or an AuthError naming what went wrong."""
    payload = json.dumps(
        {"jsonrpc": "2.0", "method": "user.login", "params": {"username": username, "password": password}, "id": 1}
    ).encode()
    request = urllib.request.Request(
        url, payload, {"Content-Type": "application/json-rpc", "Accept": "application/json"}, method="POST"
    )
    try:
        with opener(request, timeout=TIMEOUT) as response:
            doc = json.loads(response.read())
    except urllib.error.HTTPError as exc:
        exc.close()
        if exc.code in (401, 403):
            raise AuthError("permission_denied", f"the server refused user.login (HTTP {exc.code})") from None
        if exc.code == 404:
            raise AuthError("not_found", "there is no Zabbix API at this URL (HTTP 404): check apiPath") from None
        raise AuthError("unreachable", f"Zabbix answered HTTP {exc.code} to user.login") from None
    except TimeoutError:
        raise AuthError("timeout", f"Zabbix did not answer user.login within {TIMEOUT}s") from None
    except (urllib.error.URLError, OSError):
        raise AuthError("unreachable", "Zabbix could not be reached for user.login") from None
    except ValueError:
        raise AuthError("internal", "Zabbix's answer to user.login is not JSON: is apiPath right?") from None
    if not isinstance(doc, dict):
        raise AuthError("internal", "Zabbix's answer to user.login is not a JSON-RPC response")
    error = doc.get("error")
    if isinstance(error, dict):
        data = str(error.get("data") or error.get("message") or "").strip()
        # -32500 "Incorrect user name or password or account is temporarily blocked." and friends
        raise AuthError("permission_denied", f"Zabbix refused user.login: {data[:300]}")
    result = doc.get("result")
    if isinstance(result, dict):  # userData: true
        result = result.get("sessionid")
    if not isinstance(result, str) or not SESSION.match(result):
        raise AuthError("internal", "Zabbix's answer to user.login has no usable session id")
    return result


def build(env, opener=urllib.request.urlopen):
    """The zabbix/api environment as an ordered list of (NAME, value)."""
    url = endpoint(env)
    ref_dir = env.get("RW_AUTH_REF_DIR")
    username = read_key(ref_dir, "user")
    password = read_key(ref_dir, "password")
    session = login(url, username, password, opener)
    return [("ZABBIX_URL", url), ("ZABBIX_AUTH", session), ("ZABBIX_AUTH_TYPE", "sessionid")]


def main(env=None, opener=urllib.request.urlopen):
    env = os.environ if env is None else env
    try:
        pairs = build(env, opener)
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
        print(f"auth/password.py: {exc.message}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
