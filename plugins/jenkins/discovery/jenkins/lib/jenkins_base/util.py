"""Small pure helpers: times, bounds, item kinds and statuses, build causes and parameters. No I/O."""

from datetime import datetime, timezone

from .errors import RwError

# _class -> kind, for the item classes Jenkins and its common plugins ship
KINDS = {
    "com.cloudbees.hudson.plugins.folder.Folder": "folder",
    "jenkins.branch.OrganizationFolder": "organization-folder",
    "org.jenkinsci.plugins.workflow.multibranch.WorkflowMultiBranchProject": "multibranch",
    "hudson.model.FreeStyleProject": "freestyle",
    "org.jenkinsci.plugins.workflow.job.WorkflowJob": "pipeline",
    "hudson.matrix.MatrixProject": "matrix",
    "hudson.maven.MavenModuleSet": "maven",
    "hudson.model.ExternalJob": "external",
}
# Job.getIconColor() names (`_anime` is appended while a build runs)
COLORS = {
    "blue": "passing",
    "red": "failing",
    "yellow": "unstable",
    "aborted": "aborted",
    "notbuilt": "never-built",
    "nobuilt": "never-built",
    "disabled": "disabled",
    "grey": "never-built",
}
STATUSES = ("passing", "failing", "unstable", "aborted", "never-built", "disabled")
RESULTS = ("SUCCESS", "UNSTABLE", "FAILURE", "NOT_BUILT", "ABORTED")
# Cause classes -> a short trigger kind (event match field `trigger`)
TRIGGERS = (
    ("TimerTrigger", "timer"),
    ("UserIdCause", "user"),
    ("UserCause", "user"),
    ("SCMTrigger", "scm"),
    ("BranchIndexingCause", "branch-indexing"),
    ("BranchEventCause", "scm"),
    ("GitHubPushCause", "scm"),
    ("GitLabWebHookCause", "scm"),
    ("UpstreamCause", "upstream"),
    ("RemoteCause", "remote"),
    ("ReplayCause", "replay"),
    ("RebuildCause", "user"),
    ("ParameterizedTimerTriggerCause", "timer"),
)


def iso(ms):
    """UTC milliseconds as RFC 3339 with milliseconds and Z; None for a missing time."""
    if ms is None or isinstance(ms, bool) or not isinstance(ms, (int, float)) or ms <= 0:
        return None
    moment = datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{int(ms) % 1000:03d}Z"


def millis(moment):
    return int(moment.astimezone(timezone.utc).timestamp() * 1000)


def stamp(moment):
    return iso(millis(moment))


def clamp(value, low, high, name):
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise RwError("invalid_input", f"{name} must be an integer, got {value!r}") from None
    return max(low, min(high, number))


def text(value, name, required=True, limit=2000):
    value = "" if value is None else str(value).strip()
    if required and not value:
        raise RwError("invalid_input", f"{name} is required")
    if len(value) > limit:
        raise RwError("invalid_input", f"{name} is longer than {limit} characters")
    return value


def kind_of(item):
    """folder | organization-folder | multibranch | freestyle | pipeline | ... | other."""
    cls = str(item.get("_class") or "")
    if cls in KINDS:
        return KINDS[cls]
    return "folder" if "jobs" in item else "other"


def is_folder(item):
    """An item that holds items: Jenkins exports `jobs` only for ItemGroups, and the walk asks for it."""
    return isinstance(item, dict) and isinstance(item.get("jobs"), list)


def status_of(job):
    """(status, building) from a job's color, or from its last completed build's result."""
    color = str(job.get("color") or "")
    building = color.endswith("_anime")
    base = color[: -len("_anime")] if building else color
    if base in COLORS:
        status = COLORS[base]
    else:
        result = ((job.get("lastCompletedBuild") or {}).get("result")) or ""
        status = {
            "SUCCESS": "passing",
            "FAILURE": "failing",
            "UNSTABLE": "unstable",
            "ABORTED": "aborted",
        }.get(result, "never-built")
    if job.get("disabled") is True:
        status = "disabled"
    last = job.get("lastBuild") or {}
    building = building or bool(last.get("building"))
    return status, building


def completed_at(build):
    """When a completed build ended (start + duration), UTC ms; None while it runs."""
    if not isinstance(build, dict) or build.get("building") or build.get("result") is None:
        return None
    start, duration = build.get("timestamp"), build.get("duration")
    if not isinstance(start, (int, float)) or not isinstance(duration, (int, float)):
        return None
    return int(start) + max(0, int(duration))


def build_brief(build):
    """{number, result, building, startedAt, durationMs} of a build reference; None for none."""
    if not isinstance(build, dict) or not isinstance(build.get("number"), int):
        return None
    out = {"number": build["number"]}
    if "result" in build:
        out["result"] = build.get("result")
    if "building" in build:
        out["building"] = bool(build.get("building"))
    if "timestamp" in build:
        out["startedAt"] = iso(build.get("timestamp"))
    if isinstance(build.get("duration"), int) and not build.get("building"):
        out["durationMs"] = build["duration"]
    return out


def _actions(build):
    return [a for a in (build.get("actions") or []) if isinstance(a, dict)]


def trigger_of(cls):
    cls = str(cls or "")
    for marker, kind in TRIGGERS:
        if marker in cls:
            return kind
    return "other"


def causes(build):
    """The build's causes (CauseAction): type, trigger kind, Jenkins' sentence, and who or what."""
    out = []
    for action in _actions(build):
        for cause in action.get("causes") or []:
            if not isinstance(cause, dict):
                continue
            row = {
                "type": str(cause.get("_class") or "").rpartition(".")[2] or "Cause",
                "trigger": trigger_of(cause.get("_class")),
                "description": str(cause.get("shortDescription") or ""),
            }
            for key in ("userId", "userName", "upstreamProject", "upstreamBuild", "upstreamUrl"):
                if cause.get(key) is not None:
                    row[key] = cause[key]
            if row not in out:
                out.append(row)
    return out


def triggers(build):
    kinds = []
    for cause in causes(build):
        if cause["trigger"] not in kinds:
            kinds.append(cause["trigger"])
    return kinds


SECRET_VALUE = "<hidden>"


def parameters(build):
    """The build's parameters (ParametersAction): name, value and type. A password or credentials
    parameter's value is never exported by Jenkins; it is shown as <hidden> whatever comes back. A
    credentials parameter's value is a credential id, not the secret."""
    out = []
    for action in _actions(build):
        for param in action.get("parameters") or []:
            if not isinstance(param, dict) or not param.get("name"):
                continue
            cls = str(param.get("_class") or "")
            kind = cls.rpartition(".")[2] or "ParameterValue"
            value = param.get("value")
            if "Password" in kind or "Secret" in kind:
                value = SECRET_VALUE
            if isinstance(value, (dict, list)):
                value = str(value)
            out.append({"name": str(param["name"]), "value": value, "type": kind})
    return out


def test_summary(build):
    """{failCount, skipCount, totalCount} from a test result action (JUnit and friends), or None."""
    for action in _actions(build):
        if "totalCount" in action and isinstance(action.get("totalCount"), int):
            return {
                "failCount": int(action.get("failCount") or 0),
                "skipCount": int(action.get("skipCount") or 0),
                "totalCount": int(action["totalCount"]),
            }
    return None
