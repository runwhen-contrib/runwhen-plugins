"""search: one read-only SPL search, run to completion, results bounded. The explore task."""

from . import client, spl
from .util import bound_rows, clamp, splunk_time, trim_fields

MAX_RESULTS = 10000


def run_search(ctx, query, earliest, latest, max_results, max_bytes, timeout):
    """{query, earliest, latest, fields, results, count, truncated, omitted, messages}.

    Asks Splunk for one more result than max_results, so `truncated` says whether the search had more. Splunk's
    bookkeeping fields (_bkt, _cd, _si, date_*, linecount, ...) are dropped; _time and _raw stay."""
    query = spl.normalize(query)
    earliest = splunk_time(earliest, "earliest", "-24h")
    latest = splunk_time(latest, "latest", "now")
    limit = clamp(max_results, 1, MAX_RESULTS, "maxResults")
    answer = client.oneshot(ctx, query, earliest, latest, limit + 1, max_time=timeout)
    fields, rows = trim_fields(answer["fields"], answer["results"])
    more = len(rows) > limit
    rows = rows[:limit]
    rows, omitted = bound_rows(rows, max_bytes)
    return {
        "query": query,
        "earliest": earliest,
        "latest": latest,
        "fields": fields,
        "results": rows,
        "count": len(rows),
        "truncated": more or omitted > 0,
        "omitted": omitted,
        "messages": answer["messages"],
    }
