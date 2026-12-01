"""Auth script for the `sa-key` method of the gcp integration (D67, CONTRACTS F7, D160).

Runs in the executor, in the gcp runtime image, before the task script. The reference holds one
service-account JSON key (a Secret key, the `value` of a Vault secret, or a file). gcloud reads
the key through the file CLOUDSDK_AUTH_CREDENTIAL_FILE_OVERRIDE names, so the script checks the
reference holds exactly one JSON object key and names the reference's own file, and writes two
`NAME=value` lines to $RW_AUTH_OUT_ENV:

    CLOUDSDK_AUTH_CREDENTIAL_FILE_OVERRIDE=<the key file in $RW_AUTH_REF_DIR>   (a secret path)
    CLOUDSDK_CORE_PROJECT=<project>   (the connection's `project` input, or the key's own
                                       `project_id` when the input is absent; not a secret: the
                                       type lists it in materialize.nonSecret so it is not redacted)

The project is the one the tasks inspect, which is the production path of the scope id of a task
whose target carries no `project` identity field (the connection): a task takes it from its
target's `project` first and from CLOUDSDK_CORE_PROJECT otherwise. The input wins when given; both
are checked with the same rules.

The key is never read beyond its shape (a JSON object with a string `type`) and its `project_id`,
never copied, printed or put in a message. The only RW_* names read are the ones the executor hands an auth script:
RW_AUTH_REF_DIR, RW_AUTH_INPUT_<NAME> (`project` is RW_AUTH_INPUT_PROJECT), RW_AUTH_OUT_ENV and
RW_AUTH_OUT_ERROR. On a failure it writes one `{code, message}` JSON line to $RW_AUTH_OUT_ERROR and
exits 1.
"""

import json
import os
import re
import sys

MAX_KEY_BYTES = 64 * 1024
# 6 to 30 characters: lowercase letters, digits and hyphens, starting with a letter, not ending
# with a hyphen (https://cloud.google.com/resource-manager/docs/creating-managing-projects).
PROJECT_RE = re.compile(r"[a-z][a-z0-9-]{4,28}[a-z0-9]")


class AuthError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def check_project(value, source):
    if not isinstance(value, str) or any(c in value for c in "\r\n\x00"):
        raise AuthError("invalid_input", f"{source} must be a single line without NUL")
    if not PROJECT_RE.fullmatch(value):
        raise AuthError("invalid_input", f"{source} must be a project id such as shop-prod-1234")
    return value


def read_key(ref_dir):
    """(path, document) of the one key file of the reference, after checking its shape: a JSON
    object with a string `type`. The document is read for `project_id` only."""
    if not ref_dir or not os.path.isdir(ref_dir):
        raise AuthError("invalid_input", "the credential reference was not materialized")
    names = sorted(n for n in os.listdir(ref_dir) if os.path.isfile(os.path.join(ref_dir, n)))
    if len(names) != 1:
        raise AuthError(
            "invalid_input",
            "the credential reference must hold exactly one key, the service-account JSON; it "
            f"holds {len(names)}",
        )
    path = os.path.join(ref_dir, names[0])
    try:
        with open(path, "rb") as handle:
            raw = handle.read(MAX_KEY_BYTES + 1)
        doc = json.loads(raw.decode("utf-8")) if len(raw) <= MAX_KEY_BYTES else None
    except (OSError, ValueError):
        doc = None
    if not (isinstance(doc, dict) and isinstance(doc.get("type"), str)):
        raise AuthError(
            "invalid_input", "the credential reference is not a service-account JSON key"
        )
    return path, doc


def build(env):
    """The ordered (NAME, value) pairs of the credential type."""
    path, doc = read_key(env.get("RW_AUTH_REF_DIR"))
    given = env.get("RW_AUTH_INPUT_PROJECT")
    if given is not None and given != "":
        project = check_project(given, "input project")
    elif doc.get("project_id") not in (None, ""):
        project = check_project(doc["project_id"], "the key's project_id")
    else:
        raise AuthError(
            "invalid_input", "input project is required: the key has no project_id to fall back on"
        )
    return [
        ("CLOUDSDK_AUTH_CREDENTIAL_FILE_OVERRIDE", path),
        ("CLOUDSDK_CORE_PROJECT", project),
    ]


def main(env=None):
    env = os.environ if env is None else env
    try:
        pairs = build(env)
        out = env.get("RW_AUTH_OUT_ENV")
        if not out:
            raise AuthError("internal", "RW_AUTH_OUT_ENV is not set")
        with open(out, "w", encoding="utf-8") as handle:
            for name, value in pairs:
                handle.write(f"{name}={value}\n")
    except AuthError as exc:
        target = env.get("RW_AUTH_OUT_ERROR")
        if target:
            with open(target, "w", encoding="utf-8") as handle:
                handle.write(json.dumps({"code": exc.code, "message": exc.message}) + "\n")
        print(f"auth/sa-key.py: {exc.message}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
