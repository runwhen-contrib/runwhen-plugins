"""Line shapes for error-patterns: each log line collapsed into a template (timestamps, IPs,
UUIDs, hex ids and numbers masked; HTTP status codes kept as their class), the shapes that make
up most of a container's log (probes, /metrics scrapes) set apart, and the rest listed rarest
first with one sample line each.

A regex mask, not a learned parser: two lines are one shape when they differ only in what the
masks replace. Indented lines (stack frames, wrapped text) are continuations of the line before
and get no shape of their own.
"""

import re

from k8s_workload_logs.logs import CHECK_EVERY, MAX_LINE_CHARS, clip, redact

COMMON_SHARE = 0.05  # a shape with at least this share of a container's lines is common...
COMMON_MIN = 10  # ...and at least this many lines
MAX_COMMON = 10  # common shapes listed
MAX_DISTINCT = 10000  # shapes tracked per task; lines of new shapes after that are counted only
MAX_PODS_LISTED = 10

_STATUS_CONTEXT = r'\b(?:status[_ ]?code|status|code)\W{0,3}|\bHTTP(?:/\d(?:\.\d)?)?"?\s+|"\s+'

# (regex, replacement), applied in order to a redacted line
_MASKS = [
    # 2026-12-18 00:01:09,283  2026-12-18T00:01:09.283Z  2026-12-18T00:01:09+00:00
    (
        re.compile(
            r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:[.,]\d+)?)?(?:Z|[+-]\d{2}:?\d{2}\b)?"
        ),
        "<ts>",
    ),
    # common log format: 17/Dec/2026:19:16:20 +0000
    (re.compile(r"\b\d{1,2}/[A-Z][a-z]{2}/\d{4}:\d{2}:\d{2}:\d{2}(?: [+-]\d{4})?"), "<ts>"),
    # syslog: Dec 17 19:16:20
    (re.compile(r"\b[A-Z][a-z]{2} {1,2}\d{1,2} \d{2}:\d{2}:\d{2}\b"), "<ts>"),
    # a bare time of day (klog's I1217 19:16:20.123456)
    (re.compile(r"\b\d{2}:\d{2}:\d{2}(?:[.,]\d+)?\b"), "<ts>"),
    (
        re.compile(r"(?i)\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b"),
        "<id>",
    ),
    (re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}(?::\d{1,5})?\b"), "<ip>"),
    (re.compile(r"(?i)\b0x[0-9a-f]+\b"), "<hex>"),
    # hex ids with both a digit and a letter: trace ids, pod-template hashes, commit shas
    (re.compile(r"(?i)\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{8,}\b"), "<id>"),
    # an HTTP status after its usual context keeps its class: a 500 among 200s is a different shape
    (re.compile(rf"(?i)({_STATUS_CONTEXT})([1-5])\d\d\b"), r"\1<\2xx>"),
    # any other number not glued to a word before it (v1 and x2k4p stay, 123ms becomes <n>ms)
    (re.compile(r"(?<![\w<])[-+]?\d+(?:[.,]\d+)*"), "<n>"),
    (re.compile(r"\s+"), " "),
]


def template(line):
    """The shape of one log line: credentials redacted, then the variable parts masked."""
    t = redact(line)
    for rx, repl in _MASKS:
        t = rx.sub(repl, t)
    return t.strip()


def _clip_template(t):
    return t if len(t) <= MAX_LINE_CHARS else t[: MAX_LINE_CHARS - 3] + "..."


class TemplateCounter:
    """Counts line shapes per container, one stream at a time."""

    def __init__(self, max_distinct=MAX_DISTINCT):
        self.max_distinct = max_distinct
        self.groups = {}  # (container, template) -> group
        self.lines = {}  # container -> lines given a shape (or counted in overflow)
        self.continuation = 0  # indented lines, folded into the line before
        self.overflow = 0  # lines of new shapes after max_distinct

    def add(self, stream, lines, budget=None):
        """Count one stream's lines; False when `budget` ran out mid-stream (counts are partial)."""
        container, pod = stream["container"], stream["pod"]
        for n, line in enumerate(lines):
            if budget is not None and n % CHECK_EVERY == 0 and budget.expired():
                return False
            if not line.strip():
                continue
            if line[0] in " \t":
                self.continuation += 1
                continue
            self.lines[container] = self.lines.get(container, 0) + 1
            key = (container, template(line))
            group = self.groups.get(key)
            if group is None:
                if len(self.groups) >= self.max_distinct:
                    self.overflow += 1
                    continue
                sample, cut = clip(line)
                group = self.groups[key] = {
                    "count": 0,
                    "pods": [],
                    "previous": False,
                    "sample": sample,
                    "truncated": cut,
                }
            group["count"] += 1
            if pod not in group["pods"] and len(group["pods"]) < MAX_PODS_LISTED:
                group["pods"].append(pod)
            group["previous"] = group["previous"] or stream["previous"]
        return True

    def is_common(self, container, count):
        return count >= max(COMMON_MIN, COMMON_SHARE * self.lines.get(container, 0))

    def summary(self):
        """(rare shapes rarest first, common shapes most frequent first, at most MAX_COMMON, stats)."""
        rare, common = [], []
        for (container, tmpl), g in self.groups.items():
            if self.is_common(container, g["count"]):
                common.append(
                    {"container": container, "template": _clip_template(tmpl), "count": g["count"]}
                )
            else:
                rare.append(
                    {
                        "container": container,
                        "template": _clip_template(tmpl),
                        "count": g["count"],
                        "pods": list(g["pods"]),
                        "previous": g["previous"],
                        "sample": g["sample"],
                        "truncated": g["truncated"],
                    }
                )
        rare.sort(key=lambda e: (e["count"], e["container"], e["template"]))
        common.sort(key=lambda e: (-e["count"], e["container"], e["template"]))
        stats = {
            "lines": sum(self.lines.values()),
            "linesInCommon": sum(e["count"] for e in common),
            "continuationLines": self.continuation,
            "distinct": len(self.groups),
            "common": len(common),
            "overflowLines": self.overflow,
        }
        return rare, common[:MAX_COMMON], stats
