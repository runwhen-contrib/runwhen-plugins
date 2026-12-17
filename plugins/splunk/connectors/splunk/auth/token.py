"""Auth script for the `token` method of the splunk connector (D67, CONTRACTS F7).

Runs in the executor before the task script. It turns the credential reference (a Secret, Vault path or file holding
a Splunk authentication token under the key `token`) and the connection's inputs into the `splunk/api`
environment, by writing `NAME=value` lines to $RW_AUTH_OUT_ENV:

    SPLUNK_URL SPLUNK_AUTHORIZATION SPLUNK_VERIFY_TLS

SPLUNK_URL is the management endpoint, scheme + host + port (https://splunk.example.com:8089); tasks add
/services/... themselves. SPLUNK_AUTHORIZATION is `Bearer <token>`, which tasks send as the Authorization header
through curl's environment, never argv. SPLUNK_VERIFY_TLS is `true` unless the verifyTls input is false.
Reference: the key `token` of $RW_AUTH_REF_DIR. Inputs: $RW_AUTH_INPUT_MANAGEMENT_URL, $RW_AUTH_INPUT_VERIFY_TLS
(JSON true/false). On a bad reference or input it writes one `{code, message}` JSON line to $RW_AUTH_OUT_ERROR and
exits 1. It never prints the token, and no message it writes contains it.
"""

import json
import os
import re
import sys

URL = re.compile(r"^https?://[^/\s]+$")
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
    return text


def read_token(ref_dir):
    token = read_key(ref_dir, KEY)
    for prefix in ("Bearer ", "Splunk "):
        if token.startswith(prefix):
            token = token[len(prefix):].strip()
    if any(c.isspace() or c == "\x00" for c in token):
        raise AuthError("invalid_input", f"the credential key {KEY} must be one token with no spaces")
    return token


def read_management_url(env):
    value = (env.get("RW_AUTH_INPUT_MANAGEMENT_URL") or "").strip().rstrip("/")
    if not value:
        raise AuthError("invalid_input", "input managementUrl is required")
    if not URL.match(value):
        raise AuthError(
            "invalid_input",
            "input managementUrl must be scheme, host and port only, e.g. https://splunk.example.com:8089",
        )
    return value


def read_verify_tls(env):
    raw = (env.get("RW_AUTH_INPUT_VERIFY_TLS") or "").strip().lower()
    if raw in ("", "true", "1", "yes"):
        return "true"
    if raw in ("false", "0", "no"):
        return "false"
    raise AuthError("invalid_input", "input verifyTls must be true or false")


def build(env):
    """The splunk/api environment as an ordered list of (NAME, value)."""
    url = read_management_url(env)
    verify = read_verify_tls(env)
    token = read_token(env.get("RW_AUTH_REF_DIR"))
    return [("SPLUNK_URL", url), ("SPLUNK_AUTHORIZATION", f"Bearer {token}"), ("SPLUNK_VERIFY_TLS", verify)]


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
        print(f"auth/token.py: {exc.message}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
