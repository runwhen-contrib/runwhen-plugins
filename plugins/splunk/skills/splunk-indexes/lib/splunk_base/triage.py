"""alert-context: one call that sets a triggered alert (or a moment, when no alert names it) up for investigation.

For one saved search (alert), or for a time when the incident has no alert, it returns what an investigator reads
first:

- the saved search itself (its SPL, dispatch window, schedule, trigger condition, the indexes it names);
- its trigger: the newest unexpired triggered instance (or a time the caller gives), with how many instances
  Splunk still lists;
- an absolute incident window around the trigger (or the earliest/latest the caller gives), so every later search
  can use fixed earliest/latest instead of a relative one that drifts as time passes;
- the rows behind the alert: the triggering job's results while Splunk still has the job, else the alert's SPL
  re-run over its own dispatch span ending at the trigger;
- the warning and error signatures that are new in the incident window, or surging against the window before it,
  by index, sourcetype and host, each with the first time it was seen in the incident window, when its surge
  began, and a sample line. The earliest few are always kept (`lead`), however small their counts;
- the errors that were already there (steady) on the hosts those signatures name: a fault that started before the
  baseline window (a rotated credential, a full disk) logs at the same rate before and during the incident;
- the changes: rare deploy, release, restart, upgrade, switchover, job and configuration lines from the baseline's
  start to the window's end, newest first.

The signature search is the generic "what changed around the alert" step: an alert's own SPL shows where the symptom
is counted (a gateway's declines, a load balancer's 5xx); the component at fault usually logs something new of its
own, often on one host among several, and often a little before the symptom starts. Lines become signatures by
replacing hex runs and words with digits, so one message with varying ids, times and counts is one signature. A JSON line
(`{"@timestamp": ..., "message": ...}`) is its level, logger and message, not its first characters.

Splunk's own cost: up to four searches (the rerun, when the job is gone; the signatures; the steady errors on at
most STEADY_HOSTS hosts; the changes), each given Splunk's `max_time`, so a slow one is finalized and returns what it
has. A search that fails or times out leaves its section empty with the error, and the rest is still returned.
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
# Words that mark a change: a deploy, release, restart, upgrade, switchover, job or configuration change.
CHANGE_TERMS = (
    "deploy*", "undeploy*", "release*", "rollout", "rolled", "rollback", "upgrad*", "downgrad*", "restart*",
    "reboot*", "started", "starting", "startup", "stopped", "stopping", "shutdown", "switchover", "failover",
    "promoted", "demoted", "patch*", "config*", "reload*", "version", "migrat*", "rotat*", "change", "changed",
    "CHG*", "maintenance",
)
BASELINE_FACTOR = 4      # the baseline window is this many incident windows long, ending where the incident starts
MAX_BASELINE = 7200      # ... but at most two hours, so a wide window stays one search Splunk can finish
SURGE = 5                # a signature surges when its incident rate is at least SURGE times its baseline rate
LEADS = 3                # the signatures that began earliest are kept whatever their counts
SIGNATURE_CHARS = 160    # a signature is the first this many characters of the normalized line
SAMPLE_CHARS = 400
MAX_ALERT_ROWS = 20
MAX_SIGNATURES = 50
STEADY_HOSTS = 10        # the steady-error search reads at most this many of the signatures' hosts
MAX_STEADY = 10
STEADY_OLD = 300          # a steady signature first seen this close to the span's start was already there
MAX_CHANGES = 20
CHANGE_PER_HOST = 1      # a change line appears at most once per host in the span; more is routine (hourly jobs)
CHANGE_MAX_COUNT = 30
SIDE_SEARCH_SECONDS = 60  # Splunk's max_time for the steady and change searches
CURL_SLACK = 15          # curl waits this much longer than Splunk's max_time, so a finalized search still answers
INSTANCE_LIMIT = 500

_INDEX_NAME = re.compile(r"^[A-Za-z0-9_\-*]+$")
_HOST_NAME = re.compile(r"^[A-Za-z0-9_.:\-]{1,255}$")
_RELATIVE_SPAN = re.compile(r"^-(\d+)(s|m|h|d|w)(@[A-Za-z0-9]+)?$")
_SPAN_SECONDS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}

HINT = (
    "signatures are ordered by how far each exceeds its baseline rate; lead marks the few that began earliest. The alert's rows "
    "show where the symptom is counted; the component at fault usually logs a signature of its own: look for one on "
    "a single host among several, and for the earliest firstSeen (surgeStart for a surge: firstSeen of a surge can "
    "be a background line). steady lists errors that were already there on the hosts the signatures name: a fault "
    "older than the baseline window logs at the same rate before and during the incident (startedBeforeSpan: it was "
    "logging when the searched span began, so it started earlier still). changes lists rare deploy, "
    "restart, upgrade, switchover, job and configuration lines, oldest first. Use window.earliestEpoch/latestEpoch "
    "as absolute earliest/latest in follow-up searches."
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


def host_clause(hosts):
    """`host IN ("a", "b")` for the host names that are plain names; None when none is."""
    names = sorted({str(h) for h in hosts or [] if _HOST_NAME.match(str(h))})
    if not names:
        return None
    return "host IN (" + ", ".join(f'"{n}"' for n in names) + ")"


# A line's signature: a JSON event's level, logger and message (its first characters are a timestamp and a version
# in every line), else the raw line; then hex runs, and every word with a digit in it (ids, counts, host numbers,
# order numbers like 012b6), replaced, cut to SIGNATURE_CHARS.
SIGNATURE_EVAL = (
    ' | eval rw_msg=if(like(_raw,"{%"),coalesce(spath(_raw,"message"),spath(_raw,"msg"),spath(_raw,"log")),null())'
    ' | eval rw_text=if(isnull(rw_msg),_raw,'
    'coalesce(spath(_raw,"level"),spath(_raw,"log_level"),spath(_raw,"severity"),"")." "'
    '.coalesce(spath(_raw,"logger_name"),spath(_raw,"logger"),"")." ".rw_msg)'
    ' | eval rw_sig=replace(rw_text,"[0-9A-Fa-f]{8,}","H")'
    f' | eval rw_sig=substr(replace(rw_sig,"[A-Za-z]*[0-9][A-Za-z0-9]*","N"),1,{SIGNATURE_CHARS})'
)


def _ratio(incident_seconds, baseline_seconds):
    """Baseline seconds per incident second, for comparing rates: a signature's baseline count / ratio is what it
    would count in the incident window at its baseline rate."""
    return round(max(int(baseline_seconds), 1) / max(int(incident_seconds), 1), 4)


def signature_query(index, incident_start, incident_seconds, baseline_seconds, max_signatures):
    """The SPL of the signature search. Run it over [incident_start - baseline_seconds, incident end].

    Two stats: per signature, period and minute (the baseline is one bucket), then per signature. A minute of the
    incident window is hot when it counts at least SURGE times the baseline's per-minute rate (and at least 2), so
    surgeStart is the first hot minute's first event. The LEADS signatures with the earliest onset (firstSeen for a
    new one, surgeStart for a surge) are kept beyond max_signatures."""
    terms = " OR ".join(TERMS)
    start = int(incident_start)
    ratio = _ratio(incident_seconds, baseline_seconds)
    per_minute = round(SURGE * 60 / max(int(baseline_seconds), 1), 6)
    return (
        f"search {index_clause(index)} ({terms})"
        f' | eval rw_period=if(_time>={start},"incident","baseline")'
        + SIGNATURE_EVAL +
        ' | eval rw_bucket=if(rw_period="incident",floor(_time/60)*60,0)'
        ' | stats count as rw_n values(host) as hosts min(_time) as rw_first max(_time) as _time'
        ' latest(_raw) as sample by index sourcetype rw_sig rw_period rw_bucket'
        ' | eval rw_bn=if(rw_period="baseline",rw_n,0)'
        ' | eventstats sum(rw_bn) as baseline by index sourcetype rw_sig'
        f' | eval rw_hot=if(rw_period="incident" AND rw_n>=max(2,baseline*{per_minute}),rw_first,null())'
        ' | eval rw_in=if(rw_period="incident",rw_n,0)'
        ' | eval rw_if=if(rw_period="incident",rw_first,null())'
        ' | stats sum(rw_in) as incident max(baseline) as baseline values(hosts) as hosts min(rw_if) as firstSeen'
        ' min(rw_hot) as surgeStart max(_time) as lastSeen latest(sample) as sample by index sourcetype rw_sig'
        ' | eval hostCount=mvcount(hosts)'
        f" | eval rw_excess=incident-baseline/{ratio}"
        f" | where incident>0 AND (baseline=0 OR incident>={SURGE}*baseline/{ratio})"
        " | eventstats count as rw_total"
        " | sort 0 - rw_excess | streamstats count as rw_xrank"
        " | eval rw_onset=coalesce(if(baseline=0,firstSeen,surgeStart),9999999999)"
        " | sort 0 rw_onset | streamstats count as rw_frank"
        f" | where rw_xrank<={int(max_signatures)} OR rw_frank<={LEADS}"
        " | sort 0 - rw_excess"
    )


def steady_query(index, hosts, incident_start, incident_seconds, baseline_seconds, limit=MAX_STEADY):
    """The SPL of the steady-error search on the signatures' hosts: warning and error signatures in both windows
    whose incident rate is below a surge. None when no host is a plain name. Run it over the same span as the
    signature search."""
    where_hosts = host_clause(hosts)
    if where_hosts is None:
        return None
    terms = " OR ".join(TERMS)
    ratio = _ratio(incident_seconds, baseline_seconds)
    return (
        f"search {index_clause(index)} {where_hosts} ({terms})"
        f' | eval rw_period=if(_time>={int(incident_start)},"incident","baseline")'
        + SIGNATURE_EVAL +
        ' | stats count(eval(rw_period="incident")) as incident count(eval(rw_period="baseline")) as baseline'
        ' dc(host) as hostCount values(host) as hosts min(_time) as firstSeen max(_time) as lastSeen'
        ' latest(_raw) as sample by index sourcetype rw_sig'
        f" | where incident>0 AND baseline>0 AND incident<{SURGE}*baseline/{ratio}"
        f" | sort 0 - incident | head {int(limit) + 1}"
    )


def changes_query(index, limit=MAX_CHANGES):
    """The SPL of the change search: lines with a change word whose signature appears at most CHANGE_PER_HOST
    times per host (routine "started" lines repeat), newest first."""
    terms = " OR ".join(CHANGE_TERMS)
    return (
        f"search {index_clause(index)} ({terms})"
        + SIGNATURE_EVAL +
        " | stats count dc(host) as hostCount values(host) as hosts min(_time) as firstSeen max(_time) as lastSeen"
        " latest(_raw) as sample by index sourcetype rw_sig"
        f" | where count<={CHANGE_PER_HOST}*hostCount AND count<={CHANGE_MAX_COUNT}"
        f" | sort 0 - firstSeen | head {int(limit) + 1}"
    )


def _as_list(value):
    if isinstance(value, list):
        return [str(v) for v in value if str(v)]
    return [str(value)] if value not in (None, "") else []


def _clip(value, limit):
    value = " ".join(str(value or "").split())
    return value if len(value) <= limit else value[: limit - 3] + "..."


def _common(row):
    hosts = _as_list(row.get("hosts"))
    return {
        "index": str(row.get("index") or ""),
        "sourcetype": str(row.get("sourcetype") or ""),
        "hosts": hosts,
        "hostCount": as_int(row.get("hostCount"), len(hosts)),
    }


def signatures_from(rows):
    """The signature search's rows as items: counts as integers, hosts as a list, times as RFC 3339, the sample on
    one line, `change` new (absent from the baseline) or surge, surgeStart (firstSeen for a new one), and `lead`
    for the LEADS that began earliest."""
    items = []
    for row in rows:
        incident = as_int(row.get("incident"), 0)
        baseline = as_int(row.get("baseline"), 0)
        first = iso_from_epoch(row.get("firstSeen"))
        item = _common(row)
        item.update({
            "incident": incident,
            "baseline": baseline,
            "change": "new" if baseline == 0 else "surge",
            "firstSeen": first,
            "surgeStart": first if baseline == 0 else iso_from_epoch(row.get("surgeStart")),
            "lastSeen": iso_from_epoch(row.get("lastSeen")),
            "lead": as_int(row.get("rw_frank"), LEADS + 1) <= LEADS,
            "sample": _clip(row.get("sample"), SAMPLE_CHARS),
        })
        items.append(item)
    return items


def steady_from(rows, span_start):
    """The steady-error search's rows as items, the busiest first. firstSeen is the first line in the whole span
    (baseline included); startedBeforeSpan marks one already logging when the span began, so it is older than that."""
    items = []
    for row in rows:
        item = _common(row)
        first = epoch_from(row.get("firstSeen"))
        item.update({
            "incident": as_int(row.get("incident"), 0),
            "baseline": as_int(row.get("baseline"), 0),
            "change": "steady",
            "firstSeen": iso_from_epoch(first),
            "startedBeforeSpan": first is not None and first - int(span_start) < STEADY_OLD,
            "lastSeen": iso_from_epoch(row.get("lastSeen")),
            "sample": _clip(row.get("sample"), SAMPLE_CHARS),
        })
        items.append(item)
    return items


def changes_from(rows):
    """The change search's rows as items, oldest first (the search returns the newest MAX_CHANGES)."""
    items = []
    for row in rows:
        item = _common(row)
        item.update({
            "count": as_int(row.get("count"), 0),
            "firstSeen": iso_from_epoch(row.get("firstSeen")),
            "lastSeen": iso_from_epoch(row.get("lastSeen")),
            "sample": _clip(row.get("sample"), SAMPLE_CHARS),
        })
        items.append(item)
    items.sort(key=lambda i: i["firstSeen"] or "")
    return items


def implicated_hosts(items, limit=STEADY_HOSTS):
    """The hosts the signatures name, leads and the top signatures first, at most `limit`."""
    ordered = [i for i in items if i.get("lead")] + [i for i in items if not i.get("lead")]
    hosts = []
    for item in ordered:
        for host in item.get("hosts") or []:
            if host not in hosts and _HOST_NAME.match(host):
                hosts.append(host)
            if len(hosts) >= limit:
                return hosts
    return hosts


def dispatch_span(earliest):
    """Seconds a saved search's dispatch.earliest_time looks back (-10m, -15m@m), or None when it isn't a plain
    relative span (empty, rt-, an absolute time)."""
    match = _RELATIVE_SPAN.match(str(earliest or "").strip())
    if not match:
        return None
    return int(match.group(1)) * _SPAN_SECONDS[match.group(2)]


def incident_window(start, end):
    """{earliest, latest, earliestEpoch, latestEpoch, baselineEarliest, baselineEarliestEpoch, baselineSeconds}:
    the incident window [start, end] and the baseline window before it, BASELINE_FACTOR times as long, at most
    MAX_BASELINE."""
    start, end = int(start), int(end)
    baseline = min(BASELINE_FACTOR * max(end - start, 60), MAX_BASELINE)
    return {
        "earliest": iso_from_epoch(start),
        "latest": iso_from_epoch(end),
        "earliestEpoch": start,
        "latestEpoch": end,
        "baselineEarliest": iso_from_epoch(start - baseline),
        "baselineEarliestEpoch": start - baseline,
        "baselineSeconds": baseline,
    }


def absolute_time(value, name):
    """Epoch seconds from an ISO 8601 time (no offset: UTC) or epoch seconds; None when empty. Relative times are
    refused: the window must not drift."""
    value = str(value or "").strip()
    if not value:
        return None
    moment = epoch_from(value)
    if moment is None:
        raise RwError(
            "invalid_input",
            f"{name} must be an absolute time: ISO 8601 (2026-12-20T22:00:00Z) or epoch seconds; got {value!r}. "
            "For a window relative to the trigger use before and after.",
        )
    return moment


def finalized(messages):
    """Whether Splunk finalized the search at its max_time (its results are partial)."""
    return any("finaliz" in str(m.get("text") or "").lower() for m in messages or [])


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


def _no_trigger(source, moment):
    return {"source": source, "time": iso_from_epoch(moment), "sid": None, "severityLabel": None,
            "instances": None, "firstListed": None}


def _trigger(ctx, name, trigger_time):
    """(trigger epoch, trigger block). An explicit time wins; else the newest unexpired instance; else now."""
    if str(trigger_time or "").strip():
        moment = epoch_from(str(trigger_time).strip())
        if moment is None:
            raise RwError("invalid_input", f"triggerTime must be an ISO 8601 time or epoch seconds; got {trigger_time!r}")
        return moment, _no_trigger("input", moment)
    try:
        found, _ = read_instances(ctx, name, INSTANCE_LIMIT)
    except RwError as exc:
        if exc.code != "not_found":
            raise
        found = []
    found = [i for i in found if i["savedSearch"] == name and i["triggerEpoch"]]
    if not found:
        now = epoch(ctx.now())
        block = _no_trigger("now", now)
        block["instances"] = 0
        return now, block
    latest = found[0]
    return latest["triggerEpoch"], {
        "source": "fired_alerts",
        "time": latest["triggerTime"],
        "sid": latest["sid"],
        "severityLabel": latest["severityLabel"],
        "instances": len(found),
        "firstListed": found[-1]["triggerTime"],
    }


def _search(ctx, query, earliest, latest, count, max_time):
    """One oneshot search Splunk finalizes after max_time seconds; curl waits CURL_SLACK longer for the answer."""
    return client.oneshot(
        ctx, query, str(int(earliest)), str(int(latest)), count,
        max_time=max_time + CURL_SLACK, extra=[("max_time", str(int(max_time)))],
    )


def _failed(ctx, section, exc):
    """Record a section's failure (the task's status becomes partial) and return it for the section."""
    ctx.error(exc.code, f"{section}: {exc.message}")
    return {"code": exc.code, "message": exc.message}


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
        return _no_rows(messages)
    span = dispatch_span(saved.get("earliest"))
    if span:
        earliest, latest = int(trigger_epoch - span), int(trigger_epoch)
    else:
        earliest, latest = window["earliestEpoch"], window["latestEpoch"]
    answer = _search(ctx, query, earliest, latest, MAX_ALERT_ROWS + 1, timeout)
    return _rows_block("rerun", query, earliest, latest, answer, max_bytes, messages)


def _no_rows(messages):
    return {"source": "none", "query": None, "earliest": None, "latest": None, "fields": [], "results": [],
            "count": 0, "truncated": False, "omitted": 0, "messages": messages}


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


def _section(query, earliest, latest):
    return {"query": query, "earliest": iso_from_epoch(earliest), "latest": iso_from_epoch(latest), "items": [],
            "count": 0, "truncated": False, "partial": False, "messages": [], "error": None}


def _signatures(ctx, index, window, max_signatures, timeout, max_bytes):
    incident_seconds = window["latestEpoch"] - window["earliestEpoch"]
    query = signature_query(index, window["earliestEpoch"], incident_seconds, window["baselineSeconds"],
                            max_signatures)
    block = _section(query, window["baselineEarliestEpoch"], window["latestEpoch"])
    block["total"] = 0
    try:
        answer = _search(ctx, query, window["baselineEarliestEpoch"], window["latestEpoch"],
                         max_signatures + LEADS + 1, timeout)
    except RwError as exc:
        block["error"] = _failed(ctx, "signatures", exc)
        return block
    rows = answer["results"][: max_signatures + LEADS]
    items, omitted = bound_rows(signatures_from(rows), max_bytes // 4)
    total = max([as_int(r.get("rw_total"), 0) for r in rows] or [0])
    block.update({"items": items, "count": len(items), "total": total,
                  "truncated": total > len(items) or omitted > 0, "partial": finalized(answer["messages"]),
                  "messages": answer["messages"]})
    return block


def _steady(ctx, index, window, signature_items, timeout, max_bytes):
    hosts = implicated_hosts(signature_items)
    incident_seconds = window["latestEpoch"] - window["earliestEpoch"]
    query = steady_query(index, hosts, window["earliestEpoch"], incident_seconds, window["baselineSeconds"])
    block = _section(query, window["baselineEarliestEpoch"], window["latestEpoch"])
    block["hosts"] = hosts
    if query is None:
        block["messages"] = [{"type": "INFO", "text": "no signature names a host, so there are no hosts to read"}]
        return block
    try:
        answer = _search(ctx, query, window["baselineEarliestEpoch"], window["latestEpoch"], MAX_STEADY + 1,
                         min(timeout, SIDE_SEARCH_SECONDS))
    except RwError as exc:
        block["error"] = _failed(ctx, "steady", exc)
        return block
    items, omitted = bound_rows(steady_from(answer["results"][:MAX_STEADY], window["baselineEarliestEpoch"]),
                                max_bytes // 8)
    block.update({"items": items, "count": len(items), "truncated": len(answer["results"]) > MAX_STEADY or omitted > 0,
                  "partial": finalized(answer["messages"]), "messages": answer["messages"]})
    return block


def _changes(ctx, index, window, timeout, max_bytes):
    query = changes_query(index)
    block = _section(query, window["baselineEarliestEpoch"], window["latestEpoch"])
    try:
        answer = _search(ctx, query, window["baselineEarliestEpoch"], window["latestEpoch"], MAX_CHANGES + 1,
                         min(timeout, SIDE_SEARCH_SECONDS))
    except RwError as exc:
        block["error"] = _failed(ctx, "changes", exc)
        return block
    items, omitted = bound_rows(changes_from(answer["results"][:MAX_CHANGES]), max_bytes // 8)
    block.update({"items": items, "count": len(items),
                  "truncated": len(answer["results"]) > MAX_CHANGES or omitted > 0,
                  "partial": finalized(answer["messages"]), "messages": answer["messages"]})
    return block


def alert_context(ctx, saved_search, trigger_time, before, after, earliest, latest, index, max_signatures, timeout,
                  max_bytes):
    name = text(saved_search, "savedSearch", required=False, limit=1024)
    before_s = duration_seconds(before, "before") or 1800
    after_s = duration_seconds(after, "after")
    if before_s > 86400 or after_s > 86400:
        raise RwError("invalid_input", "before and after are at most 1d each")
    start_at = absolute_time(earliest, "earliest")
    end_at = absolute_time(latest, "latest")
    max_signatures = clamp(max_signatures, 1, MAX_SIGNATURES, "maxSignatures")
    index_clause(index)  # validates index before any call

    saved = None
    if name:
        saved = _saved_search(ctx, name)
        trigger_epoch, trigger = _trigger(ctx, name, trigger_time)
    elif str(trigger_time or "").strip():
        trigger_epoch, trigger = _trigger(ctx, None, trigger_time)
    elif end_at is not None:
        trigger_epoch, trigger = end_at, _no_trigger("input", end_at)
    else:
        trigger_epoch = epoch(ctx.now())
        trigger = _no_trigger("now", trigger_epoch)
    start = start_at if start_at is not None else trigger_epoch - before_s
    end = end_at if end_at is not None else trigger_epoch + after_s
    if end <= start:
        raise RwError("invalid_input", "the window is empty: latest (or the trigger plus after) must be after earliest")
    if end - start > 2 * 86400:
        raise RwError("invalid_input", "the window is at most 2d long")
    window = incident_window(start, end)

    if saved is not None:
        try:
            rows = _alert_rows(ctx, saved, trigger, trigger_epoch, window, timeout, max_bytes)
        except RwError as exc:
            rows = _no_rows([{"type": "ERROR", "text": exc.message}])
            rows["error"] = _failed(ctx, "alertRows", exc)
    else:
        rows = _no_rows([{"type": "INFO", "text": "no savedSearch: the context of a moment, not of an alert"}])

    signatures = _signatures(ctx, index, window, max_signatures, timeout, max_bytes)
    steady = _steady(ctx, index, window, signatures["items"], timeout, max_bytes)
    changes = _changes(ctx, index, window, timeout, max_bytes)
    return {
        "savedSearch": ({k: saved[k] for k in ("name", "app", "description", "search", "earliest", "latest",
                                                "cronSchedule", "alert", "indexes")} if saved else None),
        "trigger": trigger,
        "window": window,
        "alertRows": rows,
        "signatures": signatures,
        "steady": steady,
        "changes": changes,
        "hint": HINT,
    }
