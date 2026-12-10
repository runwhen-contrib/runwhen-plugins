"""Jenkins item names: full names, the /job/ URL path, and resource names. Pure, no I/O.

An item's identity is its full name, the item names from the root joined with `/`:
`Deployment/Pre-Deployment Checks/00. All Deployemnt Checks`. Jenkins forbids `?*/\\%!@#$^&|<>[]:;`
in a name it checks (Jenkins.checkGoodName), so a name never holds `/` and may hold spaces. The
branch jobs of a multibranch project are named by an encoder and may hold `%` (`feature%2Fx`).

- URL path: `/job/Deployment/job/Pre-Deployment%20Checks/job/...`: each name encoded the way
  Jenkins' Util.rawEncode does (RFC 3986 pchar characters kept, the rest percent-encoded).
- resource name: the full name percent-encoded as one path segment (`/` is %2F, a space %20), so
  it fits a resource path (`[^/\\s]+`); unquoting it gives the full name back.
"""

import re
import urllib.parse

from .errors import RwError

SAFE = "-._~!$&'()*+,;=:@"          # what Util.rawEncode keeps in a URL path segment
PERMALINKS = (
    "lastBuild",
    "lastCompletedBuild",
    "lastFailedBuild",
    "lastStableBuild",
    "lastSuccessfulBuild",
    "lastUnstableBuild",
    "lastUnsuccessfulBuild",
)
MAX_NAME = 1024
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def segment(name):
    """One item name as a URL path segment."""
    return urllib.parse.quote(name, safe=SAFE)


def item_path(full_name):
    """`/job/a/job/b` for full name `a/b`; "" for the root."""
    full_name = full_name or ""
    return "".join(f"/job/{segment(part)}" for part in full_name.split("/") if part)


def resource_name(full_name):
    """The full name as one resource-path segment (reversible with `from_resource_name`)."""
    return urllib.parse.quote(full_name, safe=SAFE)


def from_resource_name(name):
    return urllib.parse.unquote(name)


def parent(full_name):
    """The folder a full name sits in ("" at the root)."""
    return full_name.rpartition("/")[0]


def ancestors(full_name):
    """Every folder above an item, outermost first: `a/b/c` -> [`a`, `a/b`]."""
    parts = full_name.split("/")
    return ["/".join(parts[:i]) for i in range(1, len(parts))]


def check_full_name(full_name, what="job"):
    full_name = (full_name or "").strip().strip("/")
    if not full_name:
        raise RwError("invalid_input", f"{what} is required: a full name such as Folder/My job")
    if len(full_name) > MAX_NAME or _CONTROL.search(full_name):
        raise RwError("invalid_input", f"{what} is not a Jenkins item name")
    for part in full_name.split("/"):
        if not part or part in (".", "..") or part != part.strip():
            raise RwError("invalid_input", f"{what} {full_name!r} has an empty, '.', '..' or padded name in it")
    return full_name


def _from_url_path(path):
    """(full name, build ref or None) from a path holding /job/<name>/job/<name>[/<build>]/..."""
    parts = [p for p in path.split("/")]
    try:
        start = parts.index("job")
    except ValueError:
        raise RwError("invalid_input", f"{path!r} has no /job/ segment") from None
    names, i = [], start
    while i + 1 < len(parts) and parts[i] == "job" and parts[i + 1]:
        names.append(urllib.parse.unquote(parts[i + 1]))
        i += 2
    build = None
    if i < len(parts) and (parts[i].isdigit() or parts[i] in PERMALINKS):
        build = parts[i]
    if not names:
        raise RwError("invalid_input", f"{path!r} names no job")
    return "/".join(names), build


def parse_item(text, what="job"):
    """(full name, build ref or None) from what a person or a ticket gives: a full name
    (`Folder/My job`), a resource name (`Folder%2FMy%20job`), or a Jenkins URL or URL path
    (`https://ci/job/Folder/job/My%20job/42/console`), whose build number is returned too."""
    text = str(text or "").strip()
    if not text:
        raise RwError("invalid_input", f"{what} is required: a full name such as Folder/My job")
    if "://" in text:
        full_name, build = _from_url_path(urllib.parse.urlsplit(text).path)
    elif text.startswith(("job/", "/job/")):
        full_name, build = _from_url_path(text)
    elif "/" in text or any(c.isspace() for c in text):
        full_name, build = text, None
    else:
        full_name, build = from_resource_name(text), None
    return check_full_name(full_name, what), build


def build_ref(value):
    """A build number (as text) or a permalink name; "" defaults to lastBuild."""
    text = str(value if value is not None else "").strip().lstrip("#")
    if not text:
        return "lastBuild"
    if text.isdigit() and int(text) > 0:
        return str(int(text))
    if text in PERMALINKS:
        return text
    raise RwError(
        "invalid_input",
        f"build must be a build number or one of {', '.join(PERMALINKS)}; got {value!r}",
    )
