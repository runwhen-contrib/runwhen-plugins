"""Reading and summarising BNK container logs.

Formats (F5 BNK 2.4 docs, observability__logs__spk-log-formats and the controller/CWC message lists):
- TMM syslog: `[<pri>]Mon dd hh:mm:ss <pod> tmm[<pid>]: <msgid>:<sev>: <text>`, where <text> is either
  plain (audit log lines, "Connection reset: ...") or key=value `"v"="1.0";"lt"="U";"l"="warning";"m"="..."`.
- CNE controller and CWC: `<yyyy-mm-dd hh:mm:ss.mmm>|<type>|<severity>|<version>|K=V|K="V"|...`.
- Newer Go components (EPP, Analyzer, coremond): `"ts"="..."|"l"="info"|"m"="..."|"k"="v"|...`.
- Anything else (DPDK and xnet startup lines) is kept as text with a level guessed from words.
`kubectl logs --timestamps` prefixes each line with an RFC 3339 time, which is preferred over the
line's own (syslog lines carry no year).
"""

import re

from f5_bnk.clock import iso, parse_time
from f5_bnk.kube import MESSAGE_LIMIT, classify, run
from f5_bnk.errors import RwError
from f5_bnk.text import cut

_KUBE_TS = re.compile(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2}))\s(.*)$")
_TMM = re.compile(
    r"^(?:<(?P<pri>\d+)>)?(?P<stamp>[A-Z][a-z]{2}\s+\d{1,2}\s\d{1,2}:\d{2}:\d{2})\s(?P<host>\S+)\s"
    r"(?P<proc>[\w.-]+)\[(?P<pid>\d+)\]:\s(?:(?P<msgid>[0-9a-fA-F]{8}):(?P<sev>\d):\s)?(?P<text>.*)$"
)
_PIPE = re.compile(r"^(?P<ts>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}(?:\.\d+)?)\|(?P<type>[A-Z])\|(?P<sev>[a-z]+)\|(?P<ver>[^|]*)\|?(?P<rest>.*)$")
_QKV = re.compile(r'"(\w[\w.-]*)"="((?:[^"\\]|\\.)*)"')
_KV = re.compile(r'(\w[\w.-]*)=("(?:[^"\\]|\\.)*"|[^|]*)')
_MESSAGE = re.compile(r'(?:^|\|)Message="(.*)"(?=\||$)')
_SYSLOG_SEV = {"0": "critical", "1": "critical", "2": "critical", "3": "error", "4": "warning",
               "5": "notice", "6": "info", "7": "debug"}
_LEVELS = {
    "emerg": "critical", "emergency": "critical", "alert": "critical", "crit": "critical",
    "critical": "critical", "fatal": "critical", "panic": "critical",
    "err": "error", "error": "error",
    "warn": "warning", "warning": "warning",
    "notice": "notice",
    "info": "info", "informational": "info",
    "debug": "debug", "trace": "debug",
}
LEVEL_ORDER = ("critical", "error", "warning", "notice", "info", "debug")
_WORDS = (("critical", ("fatal", "panic", "emergency")), ("error", ("error", "failed", "failure")),
          ("warning", ("warn", "down", "timeout", "retransmit")))


def level_name(text):
    return _LEVELS.get((text or "").strip().lower())


def _guess_level(text):
    low = (text or "").lower().replace("error: no error", "")
    for lvl, words in _WORDS:
        if any(w in low for w in words):
            return lvl
    return "info"


def _unquote(v):
    v = v.strip()
    if len(v) >= 2 and v[0] == '"' and v[-1] == '"':
        v = v[1:-1]
    return v.replace('\\"', '"')


def parse_line(line):
    """One log line as {ts, level, message, msgid, fields, format}; None for an empty line."""
    raw = (line or "").rstrip("\n")
    if not raw.strip():
        return None
    ts = None
    m = _KUBE_TS.match(raw)
    if m:
        ts, raw = m.group(1), m.group(2)
    entry = {"ts": ts, "level": None, "message": None, "msgid": None, "fields": {}, "format": "text"}
    m = _TMM.match(raw)
    if m:
        text = m.group("text")
        entry["format"] = "tmm"
        entry["msgid"] = m.group("msgid")
        entry["fields"]["proc"] = m.group("proc")
        level = _SYSLOG_SEV.get(m.group("sev") or "")
        if text.startswith('"'):
            kv = dict(_QKV.findall(text))
            entry["message"] = kv.pop("m", text)
            level = level_name(kv.pop("l", "")) or level
            kv.pop("v", None)
            entry["fields"].update(kv)
        else:
            entry["message"] = text
        entry["level"] = level or _guess_level(text)
        return entry
    m = _PIPE.match(raw)
    if m:
        entry["format"] = "pipe"
        entry["ts"] = entry["ts"] or m.group("ts")
        entry["level"] = level_name(m.group("sev")) or "info"
        entry["fields"]["logType"] = m.group("type")
        rest = m.group("rest") or ""
        # Message="..." may itself hold quotes (a CWC error quoting a URL): take it greedily up to
        # the quote that ends the field, then parse the other Key=Value pairs.
        mm = _MESSAGE.search(rest)
        message = None
        if mm:
            message = mm.group(1).replace('\\"', '"')
            rest = rest[: mm.start()] + rest[mm.end():]
        fields = {k: _unquote(v) for k, v in _KV.findall(rest)}
        entry["message"] = message if message is not None else fields.pop("Message", None)
        entry["fields"].update(fields)
        if entry["message"] is None:
            entry["message"] = " ".join(f"{k}={v}" for k, v in fields.items())
        return entry
    if raw.startswith('"') and '"=' in raw:
        kv = dict(_QKV.findall(raw))
        if "m" in kv or "l" in kv:
            entry["format"] = "kv"
            entry["ts"] = entry["ts"] or kv.pop("ts", None)
            kv.pop("ts", None)
            entry["level"] = level_name(kv.pop("l", "")) or "info"
            entry["message"] = kv.pop("m", "")
            kv.pop("v", None)
            entry["fields"] = kv
            return entry
    entry["message"] = raw
    entry["level"] = _guess_level(raw)
    return entry


_IP_PORT = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?\b")
_HEX = re.compile(r"\b0x[0-9a-fA-F]+\b|\b[0-9a-f]{8,}\b")
_NUM = re.compile(r"\b\d+(?:\.\d+)?\b")
_DURATION = re.compile(r"\b(?:\d+(?:\.\d+)?(?:ms|us|s|m|h|d|w))+\b")


def template(message):
    """A message with addresses, durations and numbers replaced, so repeats group together."""
    t = _IP_PORT.sub("<ip>", message or "")
    t = _HEX.sub("<hex>", t)
    t = _DURATION.sub("<dur>", t)
    return _NUM.sub("<n>", t)


FIELD_VALUES_MAX = 12  # a field with more distinct values than this in a group is not counted


def summarize(entries, max_groups=50, sample_fields=8):
    """Counts by level and message groups (most severe, then most frequent first). Per group,
    fieldValues counts the values of each low-cardinality field that varies within the group (an
    EPP's scheduling profile, a TMM line's log type); constant fields are in sampleFields."""
    by_level = {lvl: 0 for lvl in LEVEL_ORDER}
    groups = {}
    for e in entries:
        lvl = e.get("level") or "info"
        by_level[lvl] = by_level.get(lvl, 0) + 1
        k = (lvl, e.get("msgid") or "", template(e.get("message")))
        g = groups.get(k)
        if g is None:
            fields = {fk: cut(fv, 256) for fk, fv in list((e.get("fields") or {}).items())[:sample_fields]}
            g = groups[k] = {
                "level": lvl,
                "msgid": e.get("msgid"),
                "template": cut(k[2], 512),
                "sample": cut(e.get("message"), 512),
                "sampleFields": fields,
                "count": 0,
                "firstSeen": e.get("ts"),
                "lastSeen": e.get("ts"),
                "sources": [],
            }
        g["count"] += 1
        fv = g.setdefault("_fv", {})
        for fk, fval in (e.get("fields") or {}).items():
            counts = fv.get(fk, {})
            if counts is None:
                continue
            key_ = str(fval)[:128]
            counts[key_] = counts.get(key_, 0) + 1
            fv[fk] = None if len(counts) > FIELD_VALUES_MAX else counts
        if e.get("ts"):
            g["lastSeen"] = e.get("ts")
            g["firstSeen"] = g["firstSeen"] or e.get("ts")
        src = e.get("source")
        if src and src not in g["sources"] and len(g["sources"]) < 10:
            g["sources"].append(src)
    for g in groups.values():
        fv = g.pop("_fv", {})
        g["fieldValues"] = {k: v for k, v in fv.items() if v is not None and len(v) > 1}
    order = {lvl: i for i, lvl in enumerate(LEVEL_ORDER)}
    ranked = sorted(groups.values(), key=lambda g: (order.get(g["level"], 9), -g["count"]))
    return {
        "lines": sum(by_level.values()),
        "byLevel": {k: v for k, v in by_level.items() if v},
        "groups": ranked[:max_groups],
        "omittedGroups": max(0, len(ranked) - max_groups),
    }


def fetch(ctx, namespace, pod, container, since, tail):
    """(entries, error) for `kubectl logs --timestamps`: entries carry `source` pod/container.

    A failure is returned (code, message) rather than raised, so a task can carry on with the
    other pods; an empty log is just no entries.
    """
    argv = ["kubectl", "logs", "-n", namespace, pod, "-c", container, "--timestamps",
            f"--since={since}", f"--tail={int(tail)}"]
    result = run(ctx, argv)
    if result.returncode:
        stderr = (result.stderr or "").strip()
        code = classify(result.returncode, stderr)
        return [], ("dependency" if code == "absent" else code, cut(stderr, MESSAGE_LIMIT))
    out = []
    for line in (result.stdout or "").splitlines():
        e = parse_line(line)
        if e:
            e["source"] = f"{pod}/{container}"
            out.append(e)
    return out, None


def window(entries, now):
    """First and last timestamp seen (RFC 3339) and the span in minutes."""
    times = [parse_time(e.get("ts")) for e in entries if e.get("ts")]
    times = [t for t in times if t is not None]
    if not times:
        return {"from": None, "to": None, "minutes": None}
    lo, hi = min(times), max(times)
    return {"from": iso(lo), "to": iso(hi), "minutes": round((hi - lo).total_seconds() / 60.0, 1)}


def validate_since(since):
    """`since` must be a kubectl duration such as 30m, 6h or 1h30m."""
    if not isinstance(since, str) or not re.fullmatch(r"(\d+[smh])+", since.strip()):
        raise RwError("invalid_input", f"since must be a duration like 30m, 6h or 1h30m, got {since!r}")
    return since.strip()
