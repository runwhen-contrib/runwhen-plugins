"""Auth script for the `api-key` method of the linear connector (D67, CONTRACTS F7).

Runs in the executor before the task script. It turns the credential reference (a Kubernetes
Secret or a RunWhen store entry holding a Linear personal API key) and the connection's optional `apiUrl` input into
the `linear/api-key` environment, by writing `NAME=value` lines to $RW_AUTH_OUT_ENV:

    LINEAR_API_KEY LINEAR_API_URL

Reference: the key `apiKey` of $RW_AUTH_REF_DIR, or its only key when it has one (until 0.7.0 the
method was a native passthrough, which took a one-key reference whatever the key was called).
Input: $RW_AUTH_INPUT_API_URL, Linear's GraphQL endpoint, by default https://api.linear.app/graphql.
It must be https, with no user name, password, query or fragment in it; a URL with no path gets
Linear's `/graphql`. Tasks send every GraphQL request to LINEAR_API_URL.

On a bad reference or input it writes one `{code, message}` JSON line to $RW_AUTH_OUT_ERROR and
exits 1. It never prints the key, and no message it writes contains it.
"""

import json
import os
import sys
from urllib.parse import urlsplit, urlunsplit

KEY = "apiKey"
DEFAULT_URL = "https://api.linear.app/graphql"
GRAPHQL_PATH = "/graphql"


class AuthError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def key_file(ref_dir):
    """The reference file that holds the key: `apiKey`, else the only file there is."""
    if not ref_dir or not os.path.isdir(ref_dir):
        raise AuthError("invalid_input", "the credential reference was not materialized")
    path = os.path.join(ref_dir, KEY)
    if os.path.isfile(path):
        return path
    files = sorted(
        name for name in os.listdir(ref_dir) if os.path.isfile(os.path.join(ref_dir, name))
    )
    if len(files) == 1:
        return os.path.join(ref_dir, files[0])
    raise AuthError(
        "invalid_input",
        f"the credential reference has no key {KEY}"
        + (f" and {len(files)} others, so which one holds the API key is unclear" if files else ""),
    )


def read_key(ref_dir):
    """The API key, without the trailing newline a key read from a file or Secret often has."""
    try:
        with open(key_file(ref_dir), encoding="utf-8", newline="") as handle:
            text = handle.read().strip()
    except (OSError, UnicodeDecodeError):
        raise AuthError("invalid_input", "the credential reference cannot be read as text") from None
    if not text:
        raise AuthError("invalid_input", "the credential reference's API key is empty")
    if any(c.isspace() or c == "\x00" for c in text):
        raise AuthError("invalid_input", "the API key must be a single word on one line")
    return text


def read_api_url(env):
    """The GraphQL endpoint tasks call: the apiUrl input, checked, else Linear's own."""
    raw = env.get("RW_AUTH_INPUT_API_URL")
    value = (raw or "").strip()
    if not value:
        return DEFAULT_URL
    refuse = "input apiUrl must be an https URL with no user, password, query or fragment"
    if any(c.isspace() or ord(c) < 0x20 or ord(c) == 0x7F for c in value):
        raise AuthError("invalid_input", refuse)
    try:
        parts = urlsplit(value)
        parts.port  # noqa: B018 -- raises ValueError on a port that is not a number
    except ValueError:
        raise AuthError("invalid_input", refuse) from None
    if (
        parts.scheme != "https"
        or not parts.hostname
        or "@" in parts.netloc
        or parts.query
        or parts.fragment
        or "?" in value
        or "#" in value
    ):
        raise AuthError("invalid_input", refuse)
    path = parts.path if parts.path not in ("", "/") else GRAPHQL_PATH
    return urlunsplit(("https", parts.netloc.lower(), path, "", ""))


def build(env):
    """The linear/api-key environment as an ordered list of (NAME, value)."""
    url = read_api_url(env)
    key = read_key(env.get("RW_AUTH_REF_DIR"))
    return [("LINEAR_API_KEY", key), ("LINEAR_API_URL", url)]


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
