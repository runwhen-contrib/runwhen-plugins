import os

from k8s_workload_logs.errors import RwError
from k8s_workload_logs.fetch import StreamReader, load_owned_pods
from k8s_workload_logs.logs import (
    Budget,
    bound,
    compile_match,
    inspected,
    plan_streams,
    recent_logs,
    reduce_stream,
    render_section,
)
from k8s_workload_logs.settings import read_settings

MAX_TAIL_LINES = 100000
MAX_SINCE_SECONDS = 30 * 86400


def _integer(value, name, high):
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= high:
        raise RwError("invalid_input", f"{name} must be an integer from 1 to {high}, got {value!r}")
    return value


def main(ctx, tail_lines=200, container=None, match=None, since_seconds=None):
    _integer(tail_lines, "tailLines", MAX_TAIL_LINES)
    if since_seconds is not None:
        _integer(since_seconds, "sinceSeconds", MAX_SINCE_SECONDS)
    rx = compile_match(match)  # bad input fails before any kubectl call
    st = read_settings(ctx.settings)
    pods = load_owned_pods(ctx)
    plan = plan_streams(pods, only=container, max_pods=st.max_pods)
    budget = Budget(st.scan_budget_seconds)
    reader = StreamReader(
        ctx,
        plan["streams"],
        tail=tail_lines,
        since=since_seconds,
        budget=budget,
        max_bytes=st.max_bytes_total,
    )
    reduced = []
    for s, text, size in reader:  # one raw text at a time
        reduced.append(reduce_stream(s, text, size, match=rx, keep=st.max_lines, budget=budget))
        if not reduced[-1]["complete"]:
            reader.stop_early()
            break
    reader.finish()
    sections, index = recent_logs(reduced, st.max_lines, tail=tail_lines)
    # an artifact output is a file under $RW_OUT; the script returns no value for it
    out_dir = os.environ.get("RW_OUT")
    if not out_dir:
        raise RwError("internal", "RW_OUT is not set: nowhere to write the logs artifact")
    with open(os.path.join(out_dir, "logs"), "w", encoding="utf-8") as out:
        for stream, lines, r in sections:
            out.write(render_section(stream, lines, r))
    streams, n_streams, o_streams = bound(index, st.max_items)
    unavailable, n_unavailable, o_unavailable = bound(
        plan["unavailable"] + reader.unavailable(), st.max_items
    )
    counts = {"linesRead": sum(r["fetched"] for r in reduced)}
    if rx is not None:
        counts["linesMatched"] = sum(r["matched"] for r in reduced)
    return {
        "streams": streams,
        "unavailable": unavailable,
        "inspected": inspected(
            plan,
            bytesRead=reader.bytes_read,
            **counts,
            total={"streams": n_streams, "unavailable": n_unavailable},
            omitted={"streams": o_streams, "unavailable": o_unavailable},
        ),
    }
