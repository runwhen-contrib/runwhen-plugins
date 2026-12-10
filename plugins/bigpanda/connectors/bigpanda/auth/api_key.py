"""Auth script for the `api-key` method of the bigpanda connector (D67, CONTRACTS F7).

Runs in the executor before the task script. It turns the credential reference (a Secret, Vault path or
file holding a BigPanda User API key or Service Account key under the key `apiKey`) and the connection's
`apiUrl` and `environmentId` inputs into the `bigpanda/api-key` environment, by writing `NAME=value`
lines to $RW_AUTH_OUT_ENV:

    BIGPANDA_API_URL BIGPANDA_ENVIRONMENT_ID BIGPANDA_API_KEY

BIGPANDA_API_URL is scheme + host (https://api.bigpanda.io); tasks add /resources/v2.0/... themselves.
BIGPANDA_API_KEY is sent as `Authorization: Bearer <key>` through curl's environment, never argv.
Reference: the key `apiKey` of $RW_AUTH_REF_DIR. Inputs: $RW_AUTH_INPUT_API_URL,
$RW_AUTH_INPUT_ENVIRONMENT_ID. On a bad reference or input it writes one `{code, message}` JSON line to
$RW_AUTH_OUT_ERROR and exits 1. It never prints the key, and no message it writes contains it.
"""

import json
import os
import re
import sys

URL = re.compile(r"^https?://[^/\s]+$")
ENVIRONMENT = re.compile(r"^[A-Za-z0-9_.:\-]{1,128}$")
KEY = "apiKey"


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
        raise AuthError("invalid_input", f"the credential key {key} must be one key with no spaces")
    if text.lower().startswith("bearer"):
        raise AuthError("invalid_input", f"the credential key {key} must hold the key alone, without 'Bearer'")
    return text


def read_api_url(env):
    value = (env.get("RW_AUTH_INPUT_API_URL") or "").strip().rstrip("/")
    if not value:
        raise AuthError("invalid_input", "input apiUrl is required")
    if not URL.match(value):
        raise AuthError(
            "invalid_input",
            "input apiUrl must be scheme and host only, e.g. https://api.bigpanda.io (the plugin adds /resources/v2.0)",
        )
    return value


def read_environment_id(env):
    value = (env.get("RW_AUTH_INPUT_ENVIRONMENT_ID") or "").strip()
    if not value:
        raise AuthError("invalid_input", "input environmentId is required")
    if not ENVIRONMENT.match(value):
        raise AuthError("invalid_input", "input environmentId must be one BigPanda environment id (letters, digits, - _ . :)")
    return value


def build(env):
    """The bigpanda/api-key environment as an ordered list of (NAME, value)."""
    url = read_api_url(env)
    environment = read_environment_id(env)
    key = read_key(env.get("RW_AUTH_REF_DIR"), KEY)
    return [("BIGPANDA_API_URL", url), ("BIGPANDA_ENVIRONMENT_ID", environment), ("BIGPANDA_API_KEY", key)]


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
        print(f"auth/api_key.py: {exc.message}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
