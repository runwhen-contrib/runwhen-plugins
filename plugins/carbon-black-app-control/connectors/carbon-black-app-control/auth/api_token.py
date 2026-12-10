"""Auth script for the `api-token` method of the carbon-black-app-control connector (D67, CONTRACTS F7).

Runs in the executor before the task script. It turns the credential reference (a Secret, Vault
path or file holding a console user's API token under the key `apiToken`) and the connection's
inputs into the `carbon-black-app-control/api-token` environment, by writing `NAME=value` lines to
$RW_AUTH_OUT_ENV:

    CBAC_SERVER_URL CBAC_API_TOKEN CBAC_VERIFY_TLS

CBAC_SERVER_URL is scheme + host (https://appcontrol.example.com); tasks add /api/bit9platform/v1/...
themselves. CBAC_API_TOKEN is the API token (a GUID), which tasks send as `X-Auth-Token: <token>`
through curl's environment, never argv. CBAC_VERIFY_TLS is `true` unless the verifyTls input is
false (cbapi's ssl_verify, for a server with a self-signed certificate).
Reference: the key `apiToken` of $RW_AUTH_REF_DIR. Inputs: $RW_AUTH_INPUT_SERVER_URL,
$RW_AUTH_INPUT_VERIFY_TLS (JSON true/false). On a bad reference or input it writes one
`{code, message}` JSON line to $RW_AUTH_OUT_ERROR and exits 1. It never prints the token, and no
message it writes contains it.
"""

import json
import os
import re
import sys

URL = re.compile(r"^https?://[^/\s]+$")
KEY = "apiToken"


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
    text = text.strip()
    if not text:
        raise AuthError("invalid_input", f"the credential key {key} is empty")
    if any(c.isspace() or c == "\x00" for c in text):
        raise AuthError("invalid_input", f"the credential key {key} must be one token with no spaces")
    return text


def read_server_url(env):
    value = (env.get("RW_AUTH_INPUT_SERVER_URL") or "").strip().rstrip("/")
    if not value:
        raise AuthError("invalid_input", "input serverUrl is required")
    if not URL.match(value):
        raise AuthError(
            "invalid_input",
            "input serverUrl must be scheme and host only, e.g. https://appcontrol.example.com "
            "(the plugin adds /api/bit9platform/v1)",
        )
    return value


def read_verify_tls(env):
    raw = (env.get("RW_AUTH_INPUT_VERIFY_TLS") or "").strip().lower()
    if raw in ("", "true", '"true"'):
        return "true"
    if raw in ("false", '"false"'):
        return "false"
    raise AuthError("invalid_input", "input verifyTls must be true or false")


def build(env):
    """The carbon-black-app-control/api-token environment as an ordered list of (NAME, value)."""
    url = read_server_url(env)
    verify = read_verify_tls(env)
    token = read_key(env.get("RW_AUTH_REF_DIR"), KEY)
    return [("CBAC_SERVER_URL", url), ("CBAC_API_TOKEN", token), ("CBAC_VERIFY_TLS", verify)]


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
