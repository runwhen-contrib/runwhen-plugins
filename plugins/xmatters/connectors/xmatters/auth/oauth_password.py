"""Auth script for the `oauth-password` method of the xmatters connector (D67, CONTRACTS F7).

Runs in the executor before the task script. It mints an access token with xMatters' OAuth2
password grant (`POST <instance>/api/xm/1/oauth2/token`, form fields grant_type=password,
client_id, username, password) from the credential reference (the key `credentials` of
$RW_AUTH_REF_DIR, `<username>:<password>` split on its first ':'; one key because the platform holds one key
of a plugin's credential) and the connection's inputs `instanceUrl` and `clientId`
($RW_AUTH_INPUT_INSTANCE_URL, $RW_AUTH_INPUT_CLIENT_ID), and writes the `xmatters/api`
environment to $RW_AUTH_OUT_ENV:

    XMATTERS_BASE_URL XMATTERS_USERNAME XMATTERS_AUTH

XMATTERS_AUTH is `Bearer <access token>`. The token has the user's own permissions and lives for
the task only (xMatters access tokens expire after minutes); nothing is cached and the refresh
token is dropped. The client ID is the instance's (Workflows › OAuth), not a secret.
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
CLIENT_ID = re.compile(r"^[A-Za-z0-9-]{8,64}$")
API = "/api/xm/1"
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


def read_instance_url(env):
    value = (env.get("RW_AUTH_INPUT_INSTANCE_URL") or "").strip().rstrip("/")
    if not value:
        raise AuthError("invalid_input", "input instanceUrl is required")
    if not URL.match(value):
        raise AuthError(
            "invalid_input",
            "input instanceUrl must be scheme and host only, e.g. https://acme.xmatters.com (no /api/xm/1)",
        )
    return value


def read_client_id(env):
    value = (env.get("RW_AUTH_INPUT_CLIENT_ID") or "").strip()
    if not value:
        raise AuthError("invalid_input", "input clientId is required (Workflows › OAuth in xMatters)")
    if not CLIENT_ID.match(value):
        raise AuthError("invalid_input", "input clientId must be the instance's client ID, a GUID")
    return value


def mint_token(base, form, opener=urllib.request.urlopen):
    """The access token for a password grant, or an AuthError naming what went wrong."""
    request = urllib.request.Request(
        f"{base}/oauth2/token",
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
                "permission_denied", f"xMatters refused the OAuth password grant (HTTP {exc.code})"
            ) from None
        if exc.code == 429:
            raise AuthError("rate_limited", "xMatters rate-limited the token request (HTTP 429)") from None
        raise AuthError("unreachable", f"xMatters answered HTTP {exc.code} to the token request") from None
    except TimeoutError:
        raise AuthError("timeout", f"xMatters did not answer the token request within {TIMEOUT}s") from None
    except (urllib.error.URLError, OSError):
        raise AuthError("unreachable", "xMatters could not be reached for the token request") from None
    except ValueError:
        raise AuthError("internal", "xMatters' token answer is not JSON") from None
    token = doc.get("access_token") if isinstance(doc, dict) else None
    if not isinstance(token, str) or not token or any(c.isspace() or c == "\x00" for c in token):
        raise AuthError("internal", "xMatters' token answer has no usable access_token")
    return token


def read_pair(ref_dir, key, first, second):
    """`<first>:<second>` from one reference key, split on the first ':'. Basic authentication's own rule: the
    user part can't hold a ':', the secret part can. The message names the form, never the value."""
    user, sep, secret = read_key(ref_dir, key).partition(":")
    if not sep or not user.strip() or not secret:
        raise AuthError("invalid_input", f"the credential key {key} must be {first}:{second}")
    return user.strip(), secret


def build(env, opener=urllib.request.urlopen):
    """The xmatters/api environment as an ordered list of (NAME, value)."""
    base = read_instance_url(env) + API
    client_id = read_client_id(env)
    ref_dir = env.get("RW_AUTH_REF_DIR")
    username, password = read_pair(ref_dir, "credentials", "<username>", "<password>")
    form = {"grant_type": "password", "client_id": client_id, "username": username, "password": password}
    token = mint_token(base, form, opener)
    return [
        ("XMATTERS_BASE_URL", base),
        ("XMATTERS_USERNAME", form["username"]),
        ("XMATTERS_AUTH", f"Bearer {token}"),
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
