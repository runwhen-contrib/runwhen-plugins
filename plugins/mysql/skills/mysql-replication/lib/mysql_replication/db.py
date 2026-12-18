"""Running a task's read-only queries against MySQL, and classifying what went wrong.

This file is shared by every mysql item. Items do not import each other (a task sees only its own lib/), so each
skill carries verbatim copies of `errors.py`, `db.py`, `mysqlq.py` and `settings.py` in its own
`lib/<skill_snake>/`; they import only `.errors`, so a copy needs no edit. A unit test (test_mysql_copies.py) fails
when a copy drifts from `mysql_base`'s.

    from mysql_base.db import run_queries

    res = run_queries(ctx, {"trx": "SELECT trx_id, trx_state FROM information_schema.INNODB_TRX LIMIT 200"})
    res.rows("trx")          # list of dicts; raises RwError when that query failed
    res.error("trx")         # {"code", "message"} of a query that failed, else None
    res.server               # {"version", "tls", "connectionId"}

Every call goes through `ctx.run` with a static argv, so `rwtask test` replays it from a fixture:

    sh -c 'exec python3 -I "$MYSQL_QUERY_EXEC" "$@"' mysql <request JSON: the queries and timeouts>

MYSQL_QUERY_EXEC, the path of this package's mysqlq.py, is passed in the call's environment, never argv; mysqlq.py
reads the connection (MYSQL_HOST, MYSQL_PORT, MYSQL_USER, MYSQL_PASSWORD, MYSQL_DATABASE, MYSQL_SSL_MODE) from the
materialized credential and connects with PyMySQL. The session is made read-only first (SET SESSION TRANSACTION READ
ONLY: any write fails with 1792) and every SELECT runs under max_execution_time (the task's statementTimeout). The
queries must be the task's own fixed text, never user input.
"""

import json
import re
import subprocess
from pathlib import Path

from .errors import RwError

try:  # pragma: no cover - present in every SDK that has ctx.run
    from runwhen_capability.errors import OutputTooLargeError
except ImportError:  # pragma: no cover

    class OutputTooLargeError(ValueError):
        pass


STUB = 'exec python3 -I "$MYSQL_QUERY_EXEC" "$@"'
EXEC = str(Path(__file__).resolve().with_name("mysqlq.py"))
DEFAULT_CONNECT_TIMEOUT = "10s"
DEFAULT_STATEMENT_TIMEOUT = "30s"
MESSAGE_LIMIT = 1024
_SLACK = 5.0
MAX_MS = 2147483647

_DURATION = re.compile(r"(\d+(?:\.\d+)?)(ms|s|m|h|d)")
_UNITS = {"ms": 0.001, "s": 1.0, "m": 60.0, "h": 3600.0, "d": 86400.0}

# MySQL error numbers (server 1xxx-4xxx, client 2xxx) -> D64 codes.
PERMISSION = {1044, 1045, 1142, 1143, 1227, 1370, 1698, 3118, 4031}
UNREACHABLE = {2002, 2003, 2005, 2006, 2013, 2026, 2055, 1053, 1077, 1129, 1130, 1152, 1153, 1159, 1161, 3032}
TIMEOUT = {3024, 1205, 1317, 1969}
RATE = {1040, 1203, 1226}
NOT_FOUND = {1049}
DEPENDENCY = {1109, 1146, 1193, 1235, 1305, 3167}


def parse_duration(value, name="duration"):
    """Seconds from a duration such as `500ms`, `30s`, `1m30s`; a bad value raises invalid_input."""
    text = str(value).strip().lower()
    parts = _DURATION.findall(text)
    if not text or "".join(n + u for n, u in parts) != text:
        raise RwError("invalid_input", f"{name} must be a duration such as 10s or 1m, got {value!r}")
    seconds = sum(float(n) * _UNITS[u] for n, u in parts)
    if seconds <= 0:
        raise RwError("invalid_input", f"{name} must be greater than zero, got {value!r}")
    return seconds


def timeouts(settings):
    """(connect seconds, statement seconds) from the task's settings, validated."""
    connect = getattr(settings, "connect_timeout", DEFAULT_CONNECT_TIMEOUT)
    statement = getattr(settings, "statement_timeout", DEFAULT_STATEMENT_TIMEOUT)
    return parse_duration(connect, "connectTimeout"), parse_duration(statement, "statementTimeout")


def classify(code, message=""):
    """D64 error code for a MySQL error number (and its message, for client-side wording)."""
    text = str(message).lower()
    if code in TIMEOUT or "timed out" in text or "timeout" in text and code in (2013, 2003):
        return "timeout"
    if code in PERMISSION:
        return "permission_denied"
    if code in RATE:
        return "rate_limited"
    if code in NOT_FOUND:
        return "not_found"
    if code in UNREACHABLE:
        return "unreachable"
    if code in DEPENDENCY:
        return "dependency"
    return "internal"


def _clip(text):
    text = " ".join(str(text).split())
    return text if len(text) <= MESSAGE_LIMIT else text[: MESSAGE_LIMIT - 3] + "..."


class Results:
    """What one call answered: the server's identity and each named query's rows or error."""

    def __init__(self, doc):
        self.server = doc.get("server") or {}
        self._results = doc.get("results") or {}

    def error(self, name):
        r = self._results.get(name) or {}
        return r.get("error")

    def rows(self, name):
        """The rows of a query as dicts; raises RwError (classified) when the query failed."""
        r = self._results.get(name)
        if r is None:
            raise RwError("internal", f"query {name} was not answered")
        if "error" in r:
            e = r["error"]
            raise RwError(classify(e.get("code"), e.get("message")),
                          _clip(f"{name}: ERROR {e.get('code')}: {e.get('message')}"))
        cols = r.get("columns") or []
        return [dict(zip(cols, row)) for row in r.get("rows") or []]

    def rows_or_none(self, name, ctx=None, scope=None):
        """The rows, or None with a ctx.error when the query failed (the task goes on, partial)."""
        try:
            return self.rows(name)
        except RwError as exc:
            if ctx is not None:
                ctx.error(exc.code, exc.message, scope=scope or name)
            return None


def request(ctx, queries):
    connect, statement = timeouts(ctx.settings)
    if not isinstance(queries, dict) or not queries:
        raise RwError("internal", "no queries to run")
    return {"connectTimeout": max(1, min(int(round(connect)), 3600)),
            "statementTimeoutMs": min(max(int(statement * 1000), 1), MAX_MS),
            "queries": [{"name": n, "sql": q} for n, q in queries.items()]}


def argv(ctx, queries):
    body = json.dumps(request(ctx, queries), sort_keys=True, separators=(",", ":"))
    return ["sh", "-c", STUB, "mysql", body]


def run_queries(ctx, queries):
    """Run the named queries in one read-only session; returns Results. A connection failure raises RwError with the
    D64 code from the MySQL error number: permission_denied (1045 access denied, 1044, 1142, 1227), unreachable
    (2003 cannot connect, 2005 unknown host, 2013 lost connection, TLS failures, 1290 read-only/offline), timeout
    (connect or statement), rate_limited (1040 too many connections), not_found (1049 unknown database), dependency
    (no python3 or PyMySQL in the runtime) or internal. A single query that fails is reported in Results."""
    connect, statement = timeouts(ctx.settings)
    budget = connect + statement * max(1, len(queries)) + _SLACK
    try:
        result = ctx.run(argv(ctx, queries), env={"MYSQL_QUERY_EXEC": EXEC}, timeout=budget, check=False)
    except subprocess.TimeoutExpired:
        raise RwError("timeout", f"the queries did not finish within {budget:.0f}s") from None
    except OutputTooLargeError:
        raise RwError("invalid_input", "the query result is too large to return; lower maxItems") from None
    except FileNotFoundError:
        raise RwError("dependency", "sh or python3 is not installed in this runtime") from None
    if result.returncode != 0:
        stderr = (result.stderr or "").strip()
        m = re.search(r"mysql-error (\d+): (.*)", stderr)
        if m:
            raise RwError(classify(int(m.group(1)), m.group(2)), _clip(f"ERROR {m.group(1)}: {m.group(2)}"))
        m = re.search(r"^(dependency|invalid_input|unreachable|timeout|internal): (.*)$", stderr, re.M)
        if m:
            raise RwError(m.group(1), _clip(m.group(2)))
        if result.returncode == 127:
            raise RwError("dependency", "python3 is not installed in this runtime")
        raise RwError("internal", _clip(stderr) or f"the query helper exited {result.returncode}")
    try:
        doc = json.loads(result.stdout or "")
    except ValueError:
        raise RwError("internal", "the query helper did not return JSON") from None
    if not isinstance(doc, dict):
        raise RwError("internal", "the query helper did not return an object")
    return Results(doc)
