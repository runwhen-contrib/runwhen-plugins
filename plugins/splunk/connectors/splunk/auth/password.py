"""Auth script for the `password` method of the splunk connector (D67, CONTRACTS F7).

Runs in the executor before the task script. It turns the credential reference (a Secret, Vault path or file holding
a Splunk user and its password as one key, `credentials`, in the form `<username>:<password>`) and the connection's
inputs into the `splunk/api` environment, by writing `NAME=value` lines to $RW_AUTH_OUT_ENV:

    SPLUNK_URL SPLUNK_AUTHORIZATION SPLUNK_VERIFY_TLS

SPLUNK_URL is the management endpoint, scheme + host + port (https://splunk.example.com:8089). SPLUNK_AUTHORIZATION
is `Basic <base64 of username:password>`, which tasks send as the Authorization header through curl's environment,
never argv; splunkd's management port accepts HTTP Basic authentication for a native or LDAP user.
Reference: key `credentials` of $RW_AUTH_REF_DIR, split on its first ':' (a Splunk username can't hold one, a
password may). One key because the platform holds one key of a plugin's credential. Inputs:
$RW_AUTH_INPUT_MANAGEMENT_URL, $RW_AUTH_INPUT_VERIFY_TLS. On a bad reference or input it writes one
`{code, message}` JSON line to $RW_AUTH_OUT_ERROR and exits 1. It never prints the password, and no message it
writes contains it.
"""

import base64
import json
import os
import re
import sys

URL = re.compile(r"^https?://[^/\s]+$")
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
    if not text.strip():
        raise AuthError("invalid_input", f"the credential key {key} is empty")
    if any(c in text for c in "\r\n\x00"):
        raise AuthError("invalid_input", f"the credential key {key} must be a single line")
    return text


def read_pair(ref_dir):
    """(username, password) from `<username>:<password>`, split on the first ':'. The message names the form,
    never the value."""
    user, sep, password = read_key(ref_dir, KEY).partition(":")
    user = user.strip()
    if not sep or not user or not password:
        raise AuthError("invalid_input", f"the credential key {KEY} must be <username>:<password>")
    if any(c.isspace() for c in user):
        raise AuthError("invalid_input", "the Splunk username must not contain spaces")
    return user, password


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
    user, password = read_pair(env.get("RW_AUTH_REF_DIR"))
    basic = base64.b64encode(f"{user}:{password}".encode("utf-8")).decode("ascii")
    return [("SPLUNK_URL", url), ("SPLUNK_AUTHORIZATION", f"Basic {basic}"), ("SPLUNK_VERIFY_TLS", verify)]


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
        print(f"auth/password.py: {exc.message}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
