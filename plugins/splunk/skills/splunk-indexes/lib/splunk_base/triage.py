"""alert-context: one call that sets a triggered alert up for investigation.

For one saved search (alert) it returns what an investigator reads first:

- the saved search itself (its SPL, dispatch window, schedule, trigger condition, the indexes it names);
- its trigger: the newest unexpired triggered instance (or a time the caller gives), with how many instances
  Splunk still lists;
- an absolute incident window around the trigger, so every later search can use fixed earliest/latest instead of
  a relative one that drifts as time passes;
- the rows behind the alert: the triggering job's results while Splunk still has the job, else the alert's SPL
  re-run over its own dispatch span ending at the trigger;
- the warning and error signatures that are new in the incident window, or surging against the window before it,
  by index, sourcetype and host, each with the first time it was seen in the incident window and a sample line.

The signature search is the generic "what changed around the alert" step: an alert's own SPL shows where the symptom
is counted (a gateway's declines, a load balancer's 5xx); the component at fault usually logs something new of its
own, often on one host among several, and often a little before the symptom starts. Lines become signatures by
replacing hex runs and digits, so one message with varying ids, times and counts is one signature.

Splunk's own cost: two searches (the rerun, when the job is gone, and the signature search) over the incident window
plus BASELINE_FACTOR times its length before it, restricted to events carrying one of TERMS.
"""

import re

from . import client, spl
from .alerts import read_instances
from .errors import RwError
from .saved import LIST_PATH, compact
from .util import (
    as_int,
    bound_rows,
    clamp,
    duration_seconds,
    epoch,
    epoch_from,
    iso_from_epoch,
    text,
    trim_fields,
)

# Words that mark a line as a warning or an error in most log formats (Splunk matches terms case-insensitively).
TERMS = (
    "error", "warn", "warning", "fatal", "critical", "fail", "failed", "failure", "timeout", "exception",
    "refused", "denied", "unavailable",
)
BASELINE_FACTOR = 4      # the baseline window is this many incident windows long, ending where the incident starts
SURGE = 5                # a signature surges when its incident count is at least SURGE times the baseline's rate
SIGNATURE_CHARS = 160    # a signature is the first this many characters of the normalized line
SAMPLE_CHARS = 400
MAX_ALERT_ROWS = 20
MAX_SIGNATURES = 50
INSTANCE_LIMIT = 500

_INDEX_NAME = re.compile(r"^[A-Za-z0-9_\-*]+$")
_RELATIVE_SPAN = re.compile(r"^-(\d+)(s|m|h|d|w)(@[A-Za-z0-9]+)?$")
_SPAN_SECONDS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}

HINT = (
    "signatures are ordered by how far each exceeds its baseline rate. The alert's rows show where the symptom is "
    "counted; the component at fault usually logs a signature of its own: look for one on a single host among "
    "several, and for the earliest firstSeen. Use window.earliest/latest (epoch) as absolute earliest/latest in "
    "follow-up searches."
)


# ------------------------------------------------------------------ pure parts

def index_clause(index):
    """`index=*` for every index the role searches by default, else `(index=a OR index=b)`. Raises invalid_input
    for a name that isn't a plain index name or pattern."""
    names = [part.strip() for part in str(index or "").split(",") if part.strip()]
    if not names:
        return "index=*"
    for name in names:
        if not _INDEX_NAME.match(name):
            raise RwError("invalid_input", f"index must be index names or patterns, comma-separated; got {name!r}")
    if len(names) == 1:
        return f"index={names[0]}"
    return "(" + " OR ".join(f"index={n}" for n in names) + ")"


def signature_query(index, incident_start, max_signatures):
    """The SPL of the signature search. Run it over [incident_start - BASELINE_FACTOR * window, incident end]."""
    terms = " OR ".join(TERMS)
    start = int(incident_start)
    return (
        f"search {index_clause(index)} ({terms})"
        f' | eval rw_period=if(_time>={start},"incident","baseline")'
        ' | eval rw_sig=replace(_raw,"[0-9A-Fa-f]{8,}","H")'
        f' | eval rw_sig=substr(replace(rw_sig,"[0-9]+","N"),1,{SIGNATURE_CHARS})'
        ' | stats count(eval(rw_period="incident")) as incident count(eval(rw_period="baseline")) as baseline'
        ' dc(host) as hostCount values(host) as hosts'
        ' min(eval(if(rw_period="incident",_time,null()))) as firstSeen max(_time) as lastSeen'
        ' latest(_raw) as sample by index sourcetype rw_sig'
        f" | eval rw_excess=incident-baseline/{BASELINE_FACTOR}"
        f" | where incident>0 AND (baseline=0 OR incident>={SURGE}*baseline/{BASELINE_FACTOR})"
        f" | sort - rw_excess | head {int(max_signatures)}"
    )


def _as_list(value):
    if isinstance(value, list):
        return [str(v) for v in value if str(v)]
    return [str(value)] if value not in (None, "") else []


def _clip(value, limit):
    value = " ".join(str(value or "").split())
    return value if len(value) <= limit else value[: limit - 3] + "..."


def signatures_from(rows):
    """The signature search's rows as items: counts as integers, hosts as a list, times as RFC 3339, the sample on
    one line, and `change` new (absent from the baseline) or surge."""
    items = []
    for row in rows:
        incident = as_int(row.get("incident"), 0)
        baseline = as_int(row.get("baseline"), 0)
        items.append({
            "index": str(row.get("index") or ""),
            "sourcetype": str(row.get("sourcetype") or ""),
            "hosts": _as_list(row.get("hosts")),
            "hostCount": as_int(row.get("hostCount"), 0),
            "incident": incident,
            "baseline": baseline,
            "change": "new" if baseline == 0 else "surge",
            "firstSeen": iso_from_epoch(row.get("firstSeen")),
            "lastSeen": iso_from_epoch(row.get("lastSeen")),
            "sample": _clip(row.get("sample"), SAMPLE_CHARS),
        })
    return items


def dispatch_span(earliest):
    """Seconds a saved search's dispatch.earliest_time looks back (-10m, -15m@m), or None when it isn't a plain
    relative span (empty, rt-, an absolute time)."""
    match = _RELATIVE_SPAN.match(str(earliest or "").strip())
    if not match:
        return None
    return int(match.group(1)) * _SPAN_SECONDS[match.group(2)]


def incident_window(trigger, before, after):
    """{earliest, latest, earliestEpoch, latestEpoch, baselineEarliest, baselineEarliestEpoch}: before seconds
    before the trigger to after seconds after it, and the baseline window before that."""
    start = int(trigger - before)
    end = int(trigger + after)
    base = start - BASELINE_FACTOR * (end - start)
    return {
        "earliest": iso_from_epoch(start),
        "latest": iso_from_epoch(end),
        "earliestEpoch": start,
        "latestEpoch": end,
        "baselineEarliest": iso_from_epoch(base),
        "baselineEarliestEpoch": base,
    }


# ------------------------------------------------------------------ Splunk reads

def _saved_search(ctx, name):
    try:
        doc = client.rest_get(ctx, f"{LIST_PATH}/{client.segment(name)}")
    except RwError as exc:
        if exc.code == "not_found":
            raise RwError(
                "not_found",
                f"no saved search named {name!r} is visible to this identity; list them with "
                "splunk-saved-searches/list-saved-searches (the name is exact: spaces and brackets included)",
            ) from None
        raise
    found = [compact(n, c, a) for n, c, a in client.entries(doc)]
    if not found:
        raise RwError("not_found", f"no saved search named {name!r}")
    return found[0]


def _trigger(ctx, name, trigger_time):
    """(trigger epoch, trigger block). An explicit time wins; else the newest unexpired instance; else now."""
    if str(trigger_time or "").strip():
        moment = epoch_from(str(trigger_time).strip())
        if moment is None:
            raise RwError("invalid_input", f"triggerTime must be an ISO 8601 time or epoch seconds; got {trigger_time!r}")
        return moment, {"source": "input", "time": iso_from_epoch(moment), "sid": None, "severityLabel": None,
                        "instances": None, "firstListed": None}
    try:
        found, _ = read_instances(ctx, name, INSTANCE_LIMIT)
    except RwError as exc:
        if exc.code != "not_found":
            raise
        found = []
    found = [i for i in found if i["savedSearch"] == name and i["triggerEpoch"]]
    if not found:
        now = epoch(ctx.now())
        return now, {"source": "now", "time": iso_from_epoch(now), "sid": None, "severityLabel": None,
                     "instances": 0, "firstListed": None}
    latest = found[0]
    return latest["triggerEpoch"], {
        "source": "fired_alerts",
        "time": latest["triggerTime"],
        "sid": latest["sid"],
        "severityLabel": latest["severityLabel"],
        "instances": len(found),
        "firstListed": found[-1]["triggerTime"],
    }


def _alert_rows(ctx, saved, trigger, trigger_epoch, window, timeout, max_bytes):
    """The rows behind the alert: the triggering job's results, else the alert's SPL re-run over its dispatch span
    ending at the trigger (the incident window when the span isn't a plain relative time)."""
    messages = []
    if trigger.get("sid"):
        try:
            answer = client.job_results(ctx, trigger["sid"], MAX_ALERT_ROWS + 1, max_time=timeout)
            return _rows_block("job", None, None, None, answer, max_bytes, messages)
        except RwError as exc:
            if exc.code != "not_found":
                raise
            messages.append({"type": "INFO", "text": f"job {trigger['sid']} is gone (reaped); re-ran the alert's SPL"})
    try:
        query = spl.normalize(saved["search"])
    except RwError as exc:
        messages.append({"type": "WARN", "text": f"the alert's SPL was not re-run: {exc.message}"})
        return {"source": "none", "query": None, "earliest": None, "latest": None, "fields": [], "results": [],
                "count": 0, "truncated": False, "omitted": 0, "messages": messages}
    span = dispatch_span(saved.get("earliest"))
    if span:
        earliest, latest = int(trigger_epoch - span), int(trigger_epoch)
    else:
        earliest, latest = window["earliestEpoch"], window["latestEpoch"]
    answer = client.oneshot(ctx, query, str(earliest), str(latest), MAX_ALERT_ROWS + 1, max_time=timeout)
    return _rows_block("rerun", query, earliest, latest, answer, max_bytes, messages)


def _rows_block(source, query, earliest, latest, answer, max_bytes, messages):
    fields, rows = trim_fields(answer["fields"], answer["results"])
    more = len(rows) > MAX_ALERT_ROWS
    rows, omitted = bound_rows(rows[:MAX_ALERT_ROWS], max_bytes // 2)
    return {
        "source": source,
        "query": query,
        "earliest": iso_from_epoch(earliest) if earliest is not None else None,
        "latest": iso_from_epoch(latest) if latest is not None else None,
        "fields": fields,
        "results": rows,
        "count": len(rows),
        "truncated": more or omitted > 0,
        "omitted": omitted,
        "messages": messages + answer["messages"],
    }


def alert_context(ctx, saved_search, trigger_time, before, after, index, max_signatures, timeout, max_bytes):
    name = text(saved_search, "savedSearch", limit=1024)
    before_s = duration_seconds(before, "before") or 1800
    after_s = duration_seconds(after, "after")
    if before_s > 86400 or after_s > 86400:
        raise RwError("invalid_input", "before and after are at most 1d each")
    max_signatures = clamp(max_signatures, 1, MAX_SIGNATURES, "maxSignatures")
    query = signature_query(index, 0, max_signatures)  # validates index before any call

    saved = _saved_search(ctx, name)
    trigger_epoch, trigger = _trigger(ctx, name, trigger_time)
    window = incident_window(trigger_epoch, before_s, after_s)
    rows = _alert_rows(ctx, saved, trigger, trigger_epoch, window, timeout, max_bytes)

    query = signature_query(index, window["earliestEpoch"], max_signatures)
    answer = client.oneshot(
        ctx, query, str(window["baselineEarliestEpoch"]), str(window["latestEpoch"]), max_signatures + 1,
        max_time=timeout,
    )
    items = signatures_from(answer["results"][:max_signatures])
    items, omitted = bound_rows(items, max_bytes // 2)
    return {
        "savedSearch": {k: saved[k] for k in ("name", "app", "description", "search", "earliest", "latest",
                                              "cronSchedule", "alert", "indexes")},
        "trigger": trigger,
        "window": window,
        "alertRows": rows,
        "signatures": {
            "query": query,
            "earliest": window["baselineEarliest"],
            "latest": window["latest"],
            "items": items,
            "count": len(items),
            "truncated": len(answer["results"]) > max_signatures or omitted > 0,
            "messages": answer["messages"],
        },
        "hint": HINT,
    }
