"""Projects of the connection's organization: GET /ng/api/projects, and which projects a task covers.

https://apidocs.harness.io/project/getprojectlist

Most Harness reads are project-scoped (projectIdentifier is required), so a task that covers "every
project" first lists them. A service account bound to roles inside a few projects may not be allowed
to list the organization's projects (403); a `projects` setting names them instead, and narrows the
listing when the listing works.
"""

from . import client
from .errors import RwError
from .util import identifiers, tag_strings

PAGE_SIZE = 100  # the API's maximum


def compact(item):
    """One /ng/api/projects content item ({project: {...}, createdAt, lastModifiedAt}) flattened."""
    project = item.get("project") if isinstance(item.get("project"), dict) else item
    return {
        "identifier": project.get("identifier") or "",
        "name": project.get("name") or project.get("identifier") or "",
        "orgIdentifier": project.get("orgIdentifier") or "",
        "description": project.get("description") or "",
        "modules": [m for m in project.get("modules") or [] if isinstance(m, str)],
        "tags": tag_strings(project.get("tags")),
        "color": project.get("color") or "",
        "rawTags": project.get("tags") if isinstance(project.get("tags"), dict) else {},
    }


def list_projects(ctx, max_pages=10):
    """(projects, complete): the organization's projects the token may see, at most max_pages pages."""
    out = []
    for page in range(max(1, int(max_pages))):
        data = client.call(ctx, "GET", "ng/api/projects", {"pageIndex": page, "pageSize": PAGE_SIZE})
        data = data if isinstance(data, dict) else {}
        batch = [compact(i) for i in data.get("content") or [] if isinstance(i, dict)]
        out.extend(p for p in batch if p["identifier"])
        total_pages = data.get("totalPages")
        if not batch or (isinstance(total_pages, int) and page + 1 >= total_pages):
            return out, True
    return out, False


class Scope:
    """Which projects a task covers and how that was decided.

    source: listed (GET /ng/api/projects), configured (the `projects` setting, because the listing was
    refused or is missing), or none (no listing and no setting). `listing` holds the listing's outcome
    for the check: ok, forbidden (403) or missing (404)."""

    def __init__(self, projects, source, listing, note="", complete=True, refusal_code=""):
        self.projects = projects
        self.refusal_code = refusal_code  # Harness' own error code on a refused listing, if any
        self.source = source
        self.listing = listing
        self.note = note
        self.complete = complete

    @property
    def identifiers(self):
        return [p["identifier"] for p in self.projects]


def resolve(ctx, configured="", max_pages=10):
    """The projects a task covers: the listing, narrowed to `configured` when it names any; when the
    listing is refused (403) or missing (404), the `configured` identifiers as they are."""
    wanted = identifiers(configured, "projects")
    try:
        listed, complete = list_projects(ctx, max_pages)
    except RwError as exc:
        status = client.status_of(exc)
        if status not in (403, 404):
            raise
        listing = "forbidden" if status == 403 else "missing"
        why = f"GET /ng/api/projects answered HTTP {status}: {exc}"
        code = str((getattr(exc, "details", None) or {}).get("code") or "")
        if wanted:
            projects = [{"identifier": p, "name": p, "orgIdentifier": "", "description": "", "modules": [],
                         "tags": [], "color": "", "rawTags": {}} for p in wanted]
            return Scope(projects, "configured", listing, f"{why}; using the projects setting", refusal_code=code)
        return Scope([], "none", listing, f"{why}, and the projects setting is empty", refusal_code=code)
    if wanted:
        known = {p["identifier"]: p for p in listed}
        missing = [p for p in wanted if p not in known]
        note = f"the projects setting names projects the listing does not show: {', '.join(missing)}" if missing else ""
        return Scope([known[p] for p in wanted if p in known], "listed", "ok", note, complete=True)
    return Scope(listed, "listed", "ok", "" if complete else "more projects than the page limit; the rest were not read", complete)


def for_task(ctx, named=""):
    """The projects a skill task reads: the ones it names, else the organization's (a listing that is
    refused or missing fails the task, asking for a project)."""
    wanted = identifiers(named, "project")
    if wanted:
        return Scope([{"identifier": p} for p in wanted], "configured", "skipped")
    scope = resolve(ctx)
    if scope.source == "none":
        raise RwError("permission_denied" if scope.listing == "forbidden" else "not_found",
                      f"name the project: {scope.note}")
    return scope
