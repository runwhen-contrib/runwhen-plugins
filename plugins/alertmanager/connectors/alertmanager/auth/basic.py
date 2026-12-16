"""Auth script for the `basic` method of the alertmanager connector (D67, CONTRACTS F7).

Runs in the executor before the task script. It turns the credential reference (a Secret, Vault
path or file holding one key, `credentials`, with `<username>:<password>`) and the connection's
`serverUrl` and optional `contextPath` inputs into the `alertmanager/http` environment, by writing
`NAME=value` lines to $RW_AUTH_OUT_ENV:

    ALERTMANAGER_URL ALERTMANAGER_AUTH_HEADER

ALERTMANAGER_URL is scheme + host + context path (https://alertmanager.example.com/alertmanager); tasks add
/api/v2/... themselves. ALERTMANAGER_AUTH_HEADER is the whole header line,
`Authorization: Basic <base64 of username:password>`, which tasks send through curl's environment,
never argv. The key holds both values because papi keeps one secret key per plugin connection; it
is split on the first ':' (Basic authentication's own rule: a username can't hold a colon, a
password can). Reference: the key `credentials` of $RW_AUTH_REF_DIR. Inputs:
$RW_AUTH_INPUT_SERVER_URL, $RW_AUTH_INPUT_CONTEXT_PATH. On a bad reference or input it writes one
`{code, message}` JSON line to $RW_AUTH_OUT_ERROR and exits 1. It never prints the password, and no
message it writes contains it.
"""

import base64
import json
import os
import re
import sys

URL = re.compile(r"^https?://[^/\s]+$")
CONTEXT = re.compile(r"^(/[A-Za-z0-9._~!$&'()*+,;=:@%-]+)+$")
KEY = "credentials"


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


def read_pair(ref_dir, key):
    """(username, password) from `<username>:<password>`, split on the first ':'. The message names
    the form, never the value."""
    user, sep, secret = read_key(ref_dir, key).partition(":")
    if not sep or not user.strip() or not secret:
        raise AuthError("invalid_input", f"the credential key {key} must be <username>:<password>")
    return user.strip(), secret


def read_server_url(env):
    value = (env.get("RW_AUTH_INPUT_SERVER_URL") or "").strip().rstrip("/")
    if not value:
        raise AuthError("invalid_input", "input serverUrl is required")
    if not URL.match(value):
        raise AuthError(
            "invalid_input",
            "input serverUrl must be scheme and host only, e.g. https://alertmanager.example.com; put a "
            "path such as /alertmanager in contextPath",
        )
    return value


def read_context_path(env):
    value = (env.get("RW_AUTH_INPUT_CONTEXT_PATH") or "").strip().strip("/")
    if not value:
        return ""
    value = "/" + value
    if not CONTEXT.match(value) or "/../" in value + "/" or "/./" in value + "/":
        raise AuthError(
            "invalid_input", "input contextPath must be a URL path such as /alertmanager (no spaces, query or '..')"
        )
    return value


def build(env):
    """The alertmanager/http environment as an ordered list of (NAME, value)."""
    url = read_server_url(env) + read_context_path(env)
    user, password = read_pair(env.get("RW_AUTH_REF_DIR"), KEY)
    token = base64.b64encode(f"{user}:{password}".encode("utf-8")).decode("ascii")
    return [("ALERTMANAGER_URL", url), ("ALERTMANAGER_AUTH_HEADER", f"Authorization: Basic {token}")]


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
        print(f"auth/basic.py: {exc.message}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
