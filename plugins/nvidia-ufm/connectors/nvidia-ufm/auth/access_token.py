"""Auth script for the `access-token` method of the nvidia-ufm connector (D67, CONTRACTS F7).

Runs in the executor before the task script. It turns the credential reference (a Secret, Vault
path or file holding a UFM access token under the key `accessToken`) and the connection's inputs
into the `nvidia-ufm/rest` environment, by writing `NAME=value` lines to $RW_AUTH_OUT_ENV:

    UFM_URL UFM_API_URL UFM_AUTH UFM_VERIFY_TLS

UFM_URL is `ufmUrl` (scheme and host). UFM_API_URL is UFM_URL + /ufmRestV3, the prefix UFM serves
to access tokens. UFM_AUTH is `Basic <token>`: UFM's documented header for a token (the token
itself, not base64 of a user and password). Tasks send it through curl's environment, never argv.
UFM_VERIFY_TLS is `true` unless the verifyTls input is false.
Reference: the key `accessToken` of $RW_AUTH_REF_DIR. Inputs: $RW_AUTH_INPUT_UFM_URL,
$RW_AUTH_INPUT_VERIFY_TLS (JSON true/false, absent for the default). On a bad reference or input it
writes one `{code, message}` JSON line to $RW_AUTH_OUT_ERROR and exits 1. It never prints the token,
and no message it writes contains it.
"""

import json
import os
import re
import sys

URL = re.compile(r"^https?://[^/\s]+$")
KEY = "accessToken"
KEYS = (KEY,)  # every reference key this script reads
PREFIX = "/ufmRestV3"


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
        raise AuthError("invalid_input", f"the credential key {key} must be the access token alone, one word with no spaces")
    return text


def read_url(env):
    value = (env.get("RW_AUTH_INPUT_UFM_URL") or "").strip().rstrip("/")
    if not value:
        raise AuthError("invalid_input", "input ufmUrl is required")
    if not URL.match(value):
        raise AuthError("invalid_input", "input ufmUrl must be scheme and host only, e.g. https://ufm.example.com")
    return value


def read_verify_tls(env):
    raw = (env.get("RW_AUTH_INPUT_VERIFY_TLS") or "").strip().lower()
    if raw in ("", "true", '"true"'):
        return "true"
    if raw in ("false", '"false"'):
        return "false"
    raise AuthError("invalid_input", "input verifyTls must be true or false")


def build(env):
    """The nvidia-ufm/rest environment as an ordered list of (NAME, value)."""
    url = read_url(env)
    verify = read_verify_tls(env)
    token = read_key(env.get("RW_AUTH_REF_DIR"), KEY)
    return [
        ("UFM_URL", url),
        ("UFM_API_URL", url + PREFIX),
        ("UFM_AUTH", f"Basic {token}"),
        ("UFM_VERIFY_TLS", verify),
    ]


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
        print(f"auth/access_token.py: {exc.message}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
