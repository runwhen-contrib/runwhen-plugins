"""Auth script for the `api-token` method of the dynatrace connector (D67, CONTRACTS F7).

Runs in the executor before the task script. It turns the credential reference (a Secret, Vault
path or file holding the access token under the key `apiToken`) and the connection's
`environmentUrl` input into the `dynatrace/api-token` environment, by writing `NAME=value` lines
to $RW_AUTH_OUT_ENV:

    DT_ENVIRONMENT_URL DT_API_TOKEN

DT_ENVIRONMENT_URL is scheme + host (https://abc12345.live.dynatrace.com); tasks add
/api/v2/... themselves. DT_API_TOKEN is the access token (dt0c01....), which tasks send as
`Authorization: Api-Token <token>` through curl's environment, never argv.
Reference: the key `apiToken` of $RW_AUTH_REF_DIR. Input: $RW_AUTH_INPUT_ENVIRONMENT_URL.
On a bad reference or input it writes one `{code, message}` JSON line to $RW_AUTH_OUT_ERROR and
exits 1. It never prints the token, and no message it writes contains it.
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
    if text.endswith("\r\n"):
        text = text[:-2]
    elif text.endswith("\n"):
        text = text[:-1]
    text = text.strip()
    if not text:
        raise AuthError("invalid_input", f"the credential key {key} is empty")
    if any(c.isspace() or c == "\x00" for c in text):
        raise AuthError("invalid_input", f"the credential key {key} must be one token with no spaces")
    return text


def read_environment_url(env):
    value = (env.get("RW_AUTH_INPUT_ENVIRONMENT_URL") or "").strip().rstrip("/")
    if not value:
        raise AuthError("invalid_input", "input environmentUrl is required")
    if not URL.match(value):
        raise AuthError(
            "invalid_input",
            "input environmentUrl must be scheme and host only, e.g. https://abc12345.live.dynatrace.com",
        )
    return value


def build(env):
    """The dynatrace/api-token environment as an ordered list of (NAME, value)."""
    url = read_environment_url(env)
    token = read_key(env.get("RW_AUTH_REF_DIR"), KEY)
    return [("DT_ENVIRONMENT_URL", url), ("DT_API_TOKEN", token)]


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
