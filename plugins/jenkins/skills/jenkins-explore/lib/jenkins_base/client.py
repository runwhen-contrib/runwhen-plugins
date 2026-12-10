"""One Jenkins remote-access API call through curl, so a recorded run replays it like any CLI call.

    doc = get_json(ctx, "/api/json", {"tree": "jobs[name]"})
    doc = get_json(ctx, names.item_path("Folder/My job") + "/api/json")

JENKINS_URL (scheme, host and any context path, e.g. https://ci.example.com/jenkins),
JENKINS_USER_ID and JENKINS_API_TOKEN reach curl through the environment the runner materialized
(`--variable %NAME`, curl 8.3+, expanded by `--expand-url` and `--expand-user`), so none of them
appears in a command line and a recorded argv replays against any controller. `:trim` drops the
trailing newline a value read from a file or Secret may carry. Basic auth with an API token is how
Jenkins documents scripted access; it needs no CSRF crumb, and this plugin only reads.

curl prints the body, then a line with the X-Jenkins header (the controller's version: proof that
Jenkins answered and not a proxy), any extra headers asked for, and the redirect target, joined by
`|`, then a line with the HTTP status.

A failure raises RwError with a D64 code: permission_denied (no credential, 401, 403), not_found
(404), rate_limited (429), invalid_input (400, 405, 413, 414, a redirect), unreachable (curl cannot
connect, a 5xx), timeout, dependency (no curl) or internal. `details.status` carries the HTTP status.
"""

import html
import json
import re
import subprocess
import urllib.parse

from .errors import RwError

MAX_TIME = 30
MESSAGE_LIMIT = 400
_SLACK = 5.0
NO_CREDENTIAL = (
    "JENKINS_URL, JENKINS_USER_ID or JENKINS_API_TOKEN is empty or not set: the connection's "
    "credential did not reach this task; check the connection's secret placement"
)
_MISSING = re.compile(r"([^<>]{0,120}?)\bis missing the ([A-Za-z]+/[A-Za-z]+) permission")
_TAGS = re.compile(r"<[^>]+>")


def _clip(text):
    text = " ".join(str(text).split())
    return text if len(text) <= MESSAGE_LIMIT else text[: MESSAGE_LIMIT - 3] + "..."


def page_message(body, status):
    """Jenkins' own words from an error page (Jetty's HTML, Jenkins' Access Denied page, JSON)."""
    body = body or ""
    found = _MISSING.search(body)
    if found:
        who = html.unescape(found.group(1)).strip()
        return _clip(f"{who} is missing the {found.group(2)} permission".strip())
    for pattern in (
        r"<th>MESSAGE:</th>\s*<td>(.*?)</td>",
        r"<p>(.*?)</p>",
        r"<h1>(.*?)</h1>",
        r"<title>(.*?)</title>",
    ):
        match = re.search(pattern, body, re.S | re.I)
        if match:
            text = html.unescape(_TAGS.sub(" ", match.group(1))).strip()
            if text:
                return _clip(text)
    try:
        doc = json.loads(body)
        if isinstance(doc, dict) and doc.get("message"):
            return _clip(doc["message"])
    except ValueError:
        pass
    return f"Jenkins answered HTTP {status}"


def _code(status):
    if status in (401, 403):
        return "permission_denied"
    if status == 404:
        return "not_found"
    if status == 429:
        return "rate_limited"
    if 300 <= status < 500:
        return "invalid_input"
    return "internal"


def url_for(path, params=None):
    """The --expand-url template for <JENKINS_URL><path>?<params>. `path` is already encoded
    (names.item_path); parameter values are percent-encoded, so a `{{` in an input can never become
    a curl variable reference."""
    if "{" in path or "}" in path:
        raise RwError("invalid_input", f"path {path!r} must be percent-encoded")
    query = urllib.parse.urlencode(
        [(k, str(v)) for k, v in (params or {}).items() if v is not None and v != ""],
        quote_via=urllib.parse.quote,
        safe="",
    )
    return "{{JENKINS_URL:trim}}" + path + (f"?{query}" if query else "")


def argv_for(path, params=None, headers=(), head=False, accept="application/json"):
    argv = ["curl", "-sS", "--globoff", "--max-time", str(MAX_TIME)]
    if head:
        argv += ["--head", "-o", "/dev/null"]
    argv += [
        "--variable",
        "%JENKINS_URL",
        "--variable",
        "%JENKINS_USER_ID",
        "--variable",
        "%JENKINS_API_TOKEN",
        "--expand-url",
        url_for(path, params),
        "--expand-user",
        "{{JENKINS_USER_ID:trim}}:{{JENKINS_API_TOKEN:trim}}",
        "-H",
        f"Accept: {accept}",
        "-w",
        "\n" + "|".join(["%header{x-jenkins}", *[f"%header{{{h}}}" for h in headers], "%{redirect_url}"])
        + "\n%{http_code}",
    ]
    return argv


class Answer:
    """One response: body text, HTTP status, the Jenkins version and the extra headers."""

    __slots__ = ("body", "status", "version", "headers", "redirect")

    def __init__(self, body, status, version, headers, redirect):
        self.body, self.status, self.version = body, status, version
        self.headers, self.redirect = headers, redirect


def parse_output(stdout, headers=()):
    head, _, status = (stdout or "").rpartition("\n")
    body, _, line = head.rpartition("\n")
    fields = line.split("|", len(headers) + 1)
    fields += [""] * (len(headers) + 2 - len(fields))
    try:
        code = int(status.strip() or 0)
    except ValueError:
        code = 0
    return Answer(body, code, fields[0].strip(), dict(zip(headers, (f.strip() for f in fields[1:-1]))), fields[-1].strip())


def request(ctx, path, params=None, headers=(), head=False, accept="application/json"):
    """The Answer to one GET (or HEAD); raises RwError for anything but a 2xx."""
    argv = argv_for(path, params, headers, head, accept)
    try:
        result = ctx.run(argv, timeout=MAX_TIME + _SLACK, check=False)
    except subprocess.TimeoutExpired:
        raise RwError("timeout", f"Jenkins did not answer within {MAX_TIME}s") from None
    except FileNotFoundError:
        raise RwError("dependency", "curl is not installed in this runtime") from None
    if result.returncode != 0:
        stderr = _clip(result.stderr or "") or f"curl exited {result.returncode}"
        # curl exits 2 ("variable expansion failure") when --variable names an unset variable.
        if result.returncode == 2 and "variable" in (result.stderr or "").lower():
            raise RwError("permission_denied", NO_CREDENTIAL)
        if result.returncode == 127:
            raise RwError("dependency", stderr)
        if result.returncode == 28:
            raise RwError("timeout", stderr)
        raise RwError("unreachable", stderr)
    answer = parse_output(result.stdout, headers)
    status = answer.status
    if 200 <= status < 300:
        return answer
    details = {"status": status}
    if status >= 500 or status == 0:
        raise RwError("unreachable", f"Jenkins answered HTTP {status}: {page_message(answer.body, status)}", details=details)
    if 300 <= status < 400:
        target = answer.redirect or "another URL"
        raise RwError(
            "invalid_input",
            f"Jenkins answered HTTP {status}, a redirect to {target}: check the connection's "
            "controllerUrl and contextPath, or a sign-in proxy in front of Jenkins",
            details=details,
        )
    if status == 401:
        raise RwError(
            "permission_denied",
            f"Jenkins rejected the credential (HTTP 401): {page_message(answer.body, status)}",
            details=details,
        )
    raise RwError(_code(status), page_message(answer.body, status), details=details)


def json_answer(ctx, path, params=None):
    """(JSON object, Answer) of one GET of an api/json path."""
    answer = request(ctx, path, params)
    try:
        doc = json.loads(answer.body) if answer.body.strip() else None
    except ValueError:
        doc = None
    if not isinstance(doc, dict):
        hint = "" if answer.version else (
            " and no X-Jenkins header: is controllerUrl or contextPath pointing at a proxy or a sign-in page?"
        )
        raise RwError("internal", f"Jenkins answered HTTP {answer.status} with a body that is not a JSON object{hint}")
    return doc, answer


def get_json(ctx, path, params=None):
    """GET <path> (an api/json path); the JSON object."""
    return json_answer(ctx, path, params)[0]
