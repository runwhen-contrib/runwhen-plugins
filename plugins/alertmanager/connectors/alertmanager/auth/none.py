"""Auth script for the `none` method of the alertmanager connector (D67, CONTRACTS F7).

For an open Alertmanager (no web config, no proxy): reads no secret. It turns the connection's
`serverUrl` and optional `contextPath` inputs into the `alertmanager/http` environment, by writing
`NAME=value` lines to $RW_AUTH_OUT_ENV:

    ALERTMANAGER_URL ALERTMANAGER_AUTH_HEADER

ALERTMANAGER_AUTH_HEADER is `Authorization:` with no value, which curl reads as "send no
Authorization header", so tasks build the same argv for every method. Inputs:
$RW_AUTH_INPUT_SERVER_URL, $RW_AUTH_INPUT_CONTEXT_PATH. On a bad input it writes one
`{code, message}` JSON line to $RW_AUTH_OUT_ERROR and exits 1. A credential-free reference
(`kind: none`) needs the universal runtime 1.1.3 or later.
"""

import json
import os
import re
import sys

URL = re.compile(r"^https?://[^/\s]+$")
CONTEXT = re.compile(r"^(/[A-Za-z0-9._~!$&'()*+,;=:@%-]+)+$")
NO_AUTH = "Authorization:"


class AuthError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def read_server_url(env):
    value = (env.get("RW_AUTH_INPUT_SERVER_URL") or "").strip().rstrip("/")
    if not value:
        raise AuthError("invalid_input", "input serverUrl is required")
    if not URL.match(value):
        raise AuthError(
            "invalid_input",
            "input serverUrl must be scheme and host only, e.g. http://alertmanager-operated.monitoring:9093; "
            "put a path such as /alertmanager in contextPath",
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
    return [("ALERTMANAGER_URL", read_server_url(env) + read_context_path(env)), ("ALERTMANAGER_AUTH_HEADER", NO_AUTH)]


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
        print(f"auth/none.py: {exc.message}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
