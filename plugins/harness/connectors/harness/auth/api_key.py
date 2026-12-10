"""Auth script for the `api-key` method of the harness connector (D67, CONTRACTS F7).

Runs in the executor before the task script. It turns the credential reference (a Secret, Vault path
or file holding a Harness API key under the key `platformApiKey`: a service account token
`sat.<account>.<id>.<secret>` or a personal access token `pat.<account>.<id>.<secret>`) and the
connection's inputs (`baseUrl`, `accountId`, `orgId`) into the `harness/api-key` environment, by
writing `NAME=value` lines to $RW_AUTH_OUT_ENV:

    HARNESS_ENDPOINT HARNESS_ACCOUNT_ID HARNESS_ORG_ID HARNESS_PLATFORM_API_KEY

HARNESS_ENDPOINT is scheme + host (https://app.harness.io); tasks add /pipeline/api/..., /ng/api/...
themselves. Tasks send the key as `x-api-key` through curl's environment, never argv, and put
HARNESS_ACCOUNT_ID and HARNESS_ORG_ID in every call's accountIdentifier and orgIdentifier.
Reference: the key `platformApiKey` of $RW_AUTH_REF_DIR. Inputs: $RW_AUTH_INPUT_BASE_URL,
$RW_AUTH_INPUT_ACCOUNT_ID, $RW_AUTH_INPUT_ORG_ID. On a bad reference or input it writes one
`{code, message}` JSON line to $RW_AUTH_OUT_ERROR and exits 1. It never prints the key, and no
message it writes contains it.
"""

import json
import os
import re
import sys

URL = re.compile(r"^https?://[^/\s]+$")
ACCOUNT = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
IDENTIFIER = re.compile(r"^[A-Za-z_][0-9A-Za-z_$]{0,127}$")
TOKEN = re.compile(r"^(pat|sat)\.([^.]+)\.[^.]+\.[^.]+$")
KEY = "platformApiKey"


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


def read_input(env, name, title, pattern, example):
    value = (env.get(f"RW_AUTH_INPUT_{name}") or "").strip()
    if name == "BASE_URL":
        value = value.rstrip("/")
    if not value:
        raise AuthError("invalid_input", f"input {title} is required")
    if not pattern.match(value):
        raise AuthError("invalid_input", f"input {title} is not valid: {example}")
    return value


def build(env):
    """The harness/api-key environment as an ordered list of (NAME, value)."""
    url = read_input(env, "BASE_URL", "baseUrl", URL, "scheme and host only, e.g. https://app.harness.io")
    account = read_input(env, "ACCOUNT_ID", "accountId", ACCOUNT, "the account identifier from Account Settings › Overview")
    org = read_input(env, "ORG_ID", "orgId", IDENTIFIER, "an organization identifier such as default")
    key = read_key(env.get("RW_AUTH_REF_DIR"), KEY)
    shaped = TOKEN.match(key)
    if shaped and shaped.group(2) != account:
        raise AuthError("invalid_input", "the API key was issued in a different account than accountId")
    return [
        ("HARNESS_ENDPOINT", url),
        ("HARNESS_ACCOUNT_ID", account),
        ("HARNESS_ORG_ID", org),
        ("HARNESS_PLATFORM_API_KEY", key),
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
        print(f"auth/api_key.py: {exc.message}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
