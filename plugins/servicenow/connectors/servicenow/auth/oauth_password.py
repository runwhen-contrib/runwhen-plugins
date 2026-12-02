"""Auth script for the `oauth-password` method of the servicenow integration (D67, CONTRACTS F7).

Runs in the executor before the task script. It mints an access token with the OAuth password
grant (`POST <instance>/oauth_token.do`, grant_type=password) from the credential reference (the
keys `clientId`, `clientSecret`, `username` and `password` of $RW_AUTH_REF_DIR) and the
connection's `instanceUrl` input ($RW_AUTH_INPUT_INSTANCE_URL), and writes the `servicenow/api`
environment to $RW_AUTH_OUT_ENV:

    SNOW_INSTANCE_URL SNOW_USERNAME SNOW_AUTH

SNOW_AUTH is `Bearer <access token>`. The token lives for the task only; nothing is cached.
On a bad reference, input or grant it writes one `{code, message}` JSON line to
$RW_AUTH_OUT_ERROR and exits 1. It never prints a secret, and no message it writes contains one.
"""

import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

URL = re.compile(r"^https?://[^/\s]+$")
TIMEOUT = 30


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


def read_instance_url(env):
    value = (env.get("RW_AUTH_INPUT_INSTANCE_URL") or "").strip().rstrip("/")
    if not value:
        raise AuthError("invalid_input", "input instanceUrl is required")
    if not URL.match(value):
        raise AuthError("invalid_input", "input instanceUrl must be an http(s) URL with no path")
    return value


def mint_token(url, form, opener=urllib.request.urlopen):
    """The access token for a password grant, or an AuthError naming what went wrong."""
    request = urllib.request.Request(
        f"{url}/oauth_token.do",
        urllib.parse.urlencode(form).encode(),
        {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
        method="POST",
    )
    try:
        with opener(request, timeout=TIMEOUT) as response:
            doc = json.loads(response.read())
    except urllib.error.HTTPError as exc:
        exc.close()
        if exc.code in (400, 401, 403):
            raise AuthError(
                "permission_denied",
                f"ServiceNow refused the OAuth password grant (HTTP {exc.code})",
            ) from None
        raise AuthError(
            "unreachable", f"ServiceNow answered HTTP {exc.code} to the token request"
        ) from None
    except TimeoutError:
        raise AuthError(
            "timeout", f"ServiceNow did not answer the token request within {TIMEOUT}s"
        ) from None
    except (urllib.error.URLError, OSError):
        raise AuthError(
            "unreachable", "ServiceNow could not be reached for the token request"
        ) from None
    except ValueError:
        raise AuthError("internal", "ServiceNow's token answer is not JSON") from None
    token = doc.get("access_token") if isinstance(doc, dict) else None
    if not isinstance(token, str) or not token or any(c in token for c in "\r\n\x00"):
        raise AuthError("internal", "ServiceNow's token answer has no usable access_token")
    return token


def build(env, opener=urllib.request.urlopen):
    """The servicenow/api environment as an ordered list of (NAME, value)."""
    url = read_instance_url(env)
    ref_dir = env.get("RW_AUTH_REF_DIR")
    form = {
        "grant_type": "password",
        "client_id": read_key(ref_dir, "clientId"),
        "client_secret": read_key(ref_dir, "clientSecret"),
        "username": read_key(ref_dir, "username"),
        "password": read_key(ref_dir, "password"),
    }
    token = mint_token(url, form, opener)
    return [
        ("SNOW_INSTANCE_URL", url),
        ("SNOW_USERNAME", form["username"]),
        ("SNOW_AUTH", f"Bearer {token}"),
    ]


def main(env=None, opener=urllib.request.urlopen):
    env = os.environ if env is None else env
    try:
        pairs = build(env, opener)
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
        print(f"auth/oauth_password.py: {exc.message}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
