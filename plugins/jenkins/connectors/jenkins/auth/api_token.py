"""Auth script for the `api-token` method of the jenkins connector (D67, CONTRACTS F7).

Runs in the executor before the task script. It turns the credential reference (a Secret, Vault
path or file holding the Jenkins user id and that user's API token as one key, `credentials`, in the
form `<user id>:<API token>`) and the connection's inputs into the `jenkins/api-token` environment, by
writing `NAME=value` lines to $RW_AUTH_OUT_ENV:

    JENKINS_URL JENKINS_USER_ID JENKINS_API_TOKEN

(the variables jenkins-cli and most Jenkins tooling read). JENKINS_URL is `controllerUrl` (scheme and
host only) plus the optional `contextPath` a controller served under a path has
(https://ci.example.com + /jenkins). Tasks send `JENKINS_USER_ID:JENKINS_API_TOKEN` as Basic auth
through curl's environment, never argv.
Reference: key `credentials` of $RW_AUTH_REF_DIR, split on its first ':' (a user id can't hold one, a
token may). One key because the platform holds one key of a plugin's credential. Inputs: $RW_AUTH_INPUT_CONTROLLER_URL,
$RW_AUTH_INPUT_CONTEXT_PATH. On a bad reference or input it writes one `{code, message}` JSON line to
$RW_AUTH_OUT_ERROR and exits 1. It never prints the token, and no message it writes contains it.
"""

import json
import os
import re
import sys

URL = re.compile(r"^https?://[^/\s]+$")
CONTEXT = re.compile(r"^(/[A-Za-z0-9._~!$&'()*+,;=:@%-]+)+$")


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
    if any(c in text for c in "\r\n\x00"):
        raise AuthError("invalid_input", f"the credential key {key} must be a single line")
    return text


def read_pair(ref_dir, key, first, second):
    """`<first>:<second>` from one reference key, split on the first ':'. Basic authentication's own rule: the
    user part can't hold a ':', the secret part can. The message names the form, never the value."""
    user, sep, secret = read_key(ref_dir, key).partition(":")
    if not sep or not user.strip() or not secret:
        raise AuthError("invalid_input", f"the credential key {key} must be {first}:{second}")
    return user.strip(), secret


def read_controller_url(env):
    value = (env.get("RW_AUTH_INPUT_CONTROLLER_URL") or "").strip().rstrip("/")
    if not value:
        raise AuthError("invalid_input", "input controllerUrl is required")
    if not URL.match(value):
        raise AuthError(
            "invalid_input",
            "input controllerUrl must be scheme and host only, e.g. https://ci.example.com; put a path "
            "such as /jenkins in contextPath",
        )
    return value


def read_context_path(env):
    value = (env.get("RW_AUTH_INPUT_CONTEXT_PATH") or "").strip().strip("/")
    if not value:
        return ""
    value = "/" + value
    if not CONTEXT.match(value) or "/../" in value + "/" or "/./" in value + "/":
        raise AuthError(
            "invalid_input", "input contextPath must be a URL path such as /jenkins (no spaces, query or '..')"
        )
    return value


def build(env):
    """The jenkins/api-token environment as an ordered list of (NAME, value)."""
    url = read_controller_url(env) + read_context_path(env)
    ref_dir = env.get("RW_AUTH_REF_DIR")
    user, token = read_pair(ref_dir, "credentials", "<user id>", "<API token>")
    if any(c.isspace() for c in user):
        raise AuthError("invalid_input", "the user id must not contain spaces")
    return [("JENKINS_URL", url), ("JENKINS_USER_ID", user), ("JENKINS_API_TOKEN", token)]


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
        print(f"auth/api_token.py: {exc.message}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
