"""Auth script for the `user` and `basic` methods of the servicenow connector (D67, CONTRACTS F7).

Runs in the executor before the task script. It turns the credential reference (a Secret, Vault
path or file holding the connection user's name and password) and the connection's `instanceUrl`
input into the `servicenow/api` environment, by writing `NAME=value` lines to $RW_AUTH_OUT_ENV:

    SNOW_INSTANCE_URL SNOW_USERNAME SNOW_AUTH

SNOW_AUTH is the Authorization header value, `Basic <base64 of username:password>`.
Reference, in $RW_AUTH_REF_DIR: `user` has one key, `credentials`, holding `<username>:<password>`
(split on the first ':', Basic authentication's own rule: a password may hold one, a user name
can't), because the platform holds one key of a plugin's credential; `basic` has the keys
`username` and `password`. Input: $RW_AUTH_INPUT_INSTANCE_URL.
On a bad reference or input it writes one `{code, message}` JSON line to $RW_AUTH_OUT_ERROR and
exits 1. It never prints the password, and no message it writes contains it.
"""

import base64
import json
import os
import re
import sys

URL = re.compile(r"^https?://[^/\s]+$")
PAIR_KEY = "credentials"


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
        raise AuthError(
            "invalid_input", f"the credential key {key} cannot be read as text"
        ) from None
    if text.endswith("\r\n"):
        text = text[:-2]
    elif text.endswith("\n"):
        text = text[:-1]
    if not text:
        raise AuthError("invalid_input", f"the credential key {key} is empty")
    if any(c in text for c in "\r\n\x00"):
        raise AuthError("invalid_input", f"the credential key {key} must be a single line")
    return text


def read_user(ref_dir):
    """(username, password): from the one key `credentials` (`<username>:<password>`, the `user`
    method), else from the keys `username` and `password` (the `basic` method). A message names
    the form, never the value."""

    def has(key):
        return bool(ref_dir) and os.path.exists(os.path.join(ref_dir, key))

    if has(PAIR_KEY):
        username, sep, password = read_key(ref_dir, PAIR_KEY).partition(":")
        username = username.strip()
        if not sep or not username or not password:
            raise AuthError(
                "invalid_input", f"the credential key {PAIR_KEY} must be <username>:<password>"
            )
        return username, password
    if ref_dir and os.path.isdir(ref_dir) and not has("username") and not has("password"):
        raise AuthError(
            "invalid_input",
            f"the credential reference has no key {PAIR_KEY} (<username>:<password>), "
            "nor username and password",
        )
    return read_key(ref_dir, "username"), read_key(ref_dir, "password")


def read_instance_url(env):
    value = (env.get("RW_AUTH_INPUT_INSTANCE_URL") or "").strip().rstrip("/")
    if not value:
        raise AuthError("invalid_input", "input instanceUrl is required")
    if not URL.match(value):
        raise AuthError("invalid_input", "input instanceUrl must be an http(s) URL with no path")
    return value


def build(env):
    """The servicenow/api environment as an ordered list of (NAME, value)."""
    url = read_instance_url(env)
    ref_dir = env.get("RW_AUTH_REF_DIR")
    username, password = read_user(ref_dir)
    if ":" in username:
        raise AuthError("invalid_input", "the username must not contain ':'")
    token = base64.b64encode(f"{username}:{password}".encode()).decode("ascii")
    return [
        ("SNOW_INSTANCE_URL", url),
        ("SNOW_USERNAME", username),
        ("SNOW_AUTH", f"Basic {token}"),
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
        print(f"auth/basic.py: {exc.message}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
