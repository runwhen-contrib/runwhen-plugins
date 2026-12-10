"""Auth script for the `basic` method of the netcool connector (D67, CONTRACTS F7).

Runs in the executor before the task script. It turns the credential reference (a Secret, Vault path or file
holding the ObjectServer user's name and password as one key, `credentials`, in the form
`<username>:<password>`) and the connection's inputs into the
`netcool/objectserver` environment, by writing `NAME=value` lines to $RW_AUTH_OUT_ENV:

    NETCOOL_OBJECTSERVER_URL NETCOOL_OBJECTSERVER NETCOOL_USERNAME NETCOOL_AUTH

NETCOOL_OBJECTSERVER_URL is the `objectserverUrl` input (scheme, host and port) plus /objectserver/restapi, the
REST interface's root; tasks add /<database>/<table>. NETCOOL_OBJECTSERVER is the optional `objectserver`
input (NCOMS), empty when not given. NETCOOL_AUTH is the Authorization header value, `Basic <base64 of
username:password>`: the ObjectServer HTTP interface supports only Basic authentication.
Reference: the key `credentials` of $RW_AUTH_REF_DIR, split on its first ':' (a username can't hold one, a
password may). One key because the platform holds one key of a plugin's credential. Inputs: $RW_AUTH_INPUT_OBJECTSERVER_URL,
$RW_AUTH_INPUT_OBJECTSERVER. On a bad reference or input it writes one `{code, message}` JSON line to
$RW_AUTH_OUT_ERROR and exits 1. It never prints the password, and no message it writes contains it.
"""

import base64
import json
import os
import re
import sys

URL = re.compile(r"^https?://[^/\s]+$")
NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
REST_ROOT = "/objectserver/restapi"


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


def read_url(env):
    value = (env.get("RW_AUTH_INPUT_OBJECTSERVER_URL") or "").strip().rstrip("/")
    if not value:
        raise AuthError("invalid_input", "input objectserverUrl is required")
    if not URL.match(value):
        raise AuthError(
            "invalid_input",
            "input objectserverUrl must be scheme, host and port only, e.g. https://netcool.example.com:8080 "
            "(the plugin adds /objectserver/restapi)",
        )
    return value


def read_objectserver(env):
    value = (env.get("RW_AUTH_INPUT_OBJECTSERVER") or "").strip()
    if value and not NAME.match(value):
        raise AuthError("invalid_input", "input objectserver must be an ObjectServer name such as NCOMS or AGG_P")
    return value


def read_pair(ref_dir, key, first, second):
    """`<first>:<second>` from one reference key, split on the first ':'. Basic authentication's own rule: the
    user part can't hold a ':', the secret part can. The message names the form, never the value."""
    user, sep, secret = read_key(ref_dir, key).partition(":")
    if not sep or not user.strip() or not secret:
        raise AuthError("invalid_input", f"the credential key {key} must be {first}:{second}")
    return user.strip(), secret


def build(env):
    """The netcool/objectserver environment as an ordered list of (NAME, value)."""
    url = read_url(env)
    objectserver = read_objectserver(env)
    ref_dir = env.get("RW_AUTH_REF_DIR")
    username, password = read_pair(ref_dir, "credentials", "<username>", "<password>")
    token = base64.b64encode(f"{username}:{password}".encode()).decode("ascii")
    return [
        ("NETCOOL_OBJECTSERVER_URL", url + REST_ROOT),
        ("NETCOOL_OBJECTSERVER", objectserver),
        ("NETCOOL_USERNAME", username),
        ("NETCOOL_AUTH", f"Basic {token}"),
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
