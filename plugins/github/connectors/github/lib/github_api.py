"""Bounded GitHub API calls; runner credentials expand inside curl, never in task argv."""

import json
import re
import subprocess

from runwhen_capability.rwerrors import RwError

API = "https://api.github.com"
_REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}/[A-Za-z0-9_.-]{1,100}\Z")


def identifier(value):
    value = str(value)
    if not re.fullmatch(r"[1-9][0-9]{0,19}", value):
        raise RwError("invalid_input", "Expected a positive GitHub database ID")
    return value


def repository(value):
    if (
        not isinstance(value, str)
        or not _REPO.fullmatch(value)
        or any(p in (".", "..") for p in value.split("/"))
    ):
        raise RwError("invalid_input", "Expected a GitHub owner/repository name")
    return value


def argv(path, *, method="GET", body=None, app=False):
    token = "GITHUB_APP_JWT" if app else "GITHUB_INSTALLATION_TOKEN"
    args = [
        "curl",
        "-sS",
        "--max-time",
        "20",
        "-i",
        "-X",
        method,
        API + path,
        "-H",
        "Accept: application/vnd.github+json",
        "-H",
        "X-GitHub-Api-Version: 2026-03-10",
    ]
    if body is not None:
        args += [
            "-H",
            "Content-Type: application/json",
            "--data",
            json.dumps(body, separators=(",", ":"), sort_keys=True),
        ]
    return args + [
        "--variable",
        "%" + token,
        "--expand-header",
        "Authorization: Bearer {{" + token + ":trim}}",
        "-w",
        "\n%{http_code}",
    ]


def call(ctx, path, *, method="GET", body=None, app=False, write=False, paginate=False):
    # Paths are constructed solely from validated IDs and repository names in this item.
    if not path.startswith("/") or any(c in path for c in "\r\n\x00"):
        raise RwError("invalid_input", "Invalid GitHub API path")
    try:
        response = ctx.run(argv(path, method=method, body=body, app=app), timeout=25, check=False)
    except (subprocess.TimeoutExpired, OSError):
        raise RwError(
            "internal" if write else "unreachable",
            "GitHub write outcome ambiguous; reconcile before retry"
            if write
            else "GitHub API unavailable",
        ) from None
    if response.returncode:
        raise RwError(
            "internal" if write else "unreachable",
            "GitHub write outcome ambiguous; reconcile before retry"
            if write
            else "GitHub API unavailable",
        )
    raw, _, status = response.stdout.rstrip().rpartition("\n")
    if status == "429":
        raise RwError("rate_limited", "GitHub rate limited; defer without retrying writes")
    if status in ("401", "403"):
        raise RwError(
            "permission_denied", "GitHub denied access; verify installation and permissions"
        )
    if status == "404":
        raise RwError("not_found", "GitHub object or installation unavailable")
    if not status.startswith("2"):
        raise RwError(
            "internal" if write else "unreachable",
            "GitHub write outcome ambiguous; reconcile before retry"
            if write
            else "GitHub API request failed",
        )
    headers = {}
    while raw.startswith("HTTP/"):
        header, separator, raw = raw.replace("\r\n", "\n").partition("\n\n")
        if not separator:
            raise RwError("internal", "GitHub response headers invalid")
        headers = {
            k.strip().lower(): v.strip()
            for line in header.splitlines()[1:]
            for k, sep, v in [line.partition(":")]
            if sep
        }
    try:
        doc = json.loads(raw)
    except ValueError:
        raise RwError(
            "internal", "GitHub response invalid; reconcile writes before retry"
        ) from None
    if not isinstance(doc, (dict, list)):
        raise RwError("internal", "GitHub response invalid")
    return (doc, headers) if paginate else doc
