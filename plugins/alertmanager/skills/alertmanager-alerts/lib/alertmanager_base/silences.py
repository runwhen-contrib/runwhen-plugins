"""Silences (API v2), read only: list and get.

https://github.com/prometheus/alertmanager/blob/main/api/v2/openapi.yaml (getSilences, getSilence)
"""

from . import client
from .errors import RwError
from .util import clamp, iso_text, matchers, text

STATES = ("active", "pending", "expired")
_ORDER = {"active": 0, "pending": 1, "expired": 2}


def matcher_text(m):
    """A silence matcher as Alertmanager prints it: name="value", name=~"regex", name!="value"."""
    if not isinstance(m, dict):
        return ""
    regex, equal = bool(m.get("isRegex")), m.get("isEqual", True) is not False
    op = ("=~" if regex else "=") if equal else ("!~" if regex else "!=")
    return f'{m.get("name", "")}{op}"{m.get("value", "")}"'


def compact(silence):
    status = silence.get("status") if isinstance(silence.get("status"), dict) else {}
    return {
        "id": silence.get("id") or "",
        "state": status.get("state") or "",
        "matchers": [matcher_text(m) for m in silence.get("matchers") or []],
        "startsAt": iso_text(silence.get("startsAt")),
        "endsAt": iso_text(silence.get("endsAt")),
        "updatedAt": iso_text(silence.get("updatedAt")),
        "createdBy": silence.get("createdBy") or "",
        "comment": silence.get("comment") or "",
    }


def _states(value):
    states = [s.strip().lower() for s in str(value or "").split(",") if s.strip()]
    bad = [s for s in states if s not in STATES]
    if bad:
        raise RwError("invalid_input", f"state must be a comma-separated list of active, pending, expired; got {bad}")
    return states


def list_silences(ctx, state, filter_, max_items):
    """Silences in the given states (default active and pending), active first, then by end time,
    at most `max_items`; counts by state over every silence the filter matched."""
    max_items = clamp(max_items, 1, 5000, "maxItems")
    states = _states(state) or ["active", "pending"]
    doc = client.get(ctx, "silences", [("filter", m) for m in matchers(filter_)])
    if not isinstance(doc, list):
        raise RwError("internal", "Alertmanager's silences answer is not a list")
    rows = [compact(s) for s in doc if isinstance(s, dict)]
    by_state = {}
    for s in rows:
        by_state[s["state"]] = by_state.get(s["state"], 0) + 1
    rows = [s for s in rows if s["state"] in states]
    rows.sort(key=lambda s: (_ORDER.get(s["state"], 3), s["endsAt"] or "", s["id"]))
    return {"total": len(rows), "omitted": max(len(rows) - max_items, 0), "byState": dict(sorted(by_state.items())),
            "items": rows[:max_items]}


def get_silence(ctx, silence_id):
    silence_id = client.silence_segment(text(silence_id, "silenceId", limit=64))
    doc = client.get(ctx, f"silence/{silence_id}")
    if not isinstance(doc, dict):
        raise RwError("internal", "Alertmanager's silence answer is not an object")
    return compact(doc)
