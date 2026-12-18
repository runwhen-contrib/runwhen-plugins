"""long-running: InnoDB transactions open longer than minDuration, and statements running that long."""

from .db import run_queries
from .errors import RwError
from .sqltext import normalize

MAX_MIN_DURATION = 7 * 86400


def queries(min_seconds, max_items):
    s = int(min_seconds)
    return {
        "trx": (
            "SELECT t.trx_id AS trxId, t.trx_state AS state, t.trx_started AS started, "
            "TIMESTAMPDIFF(SECOND, t.trx_started, NOW()) AS ageSeconds, t.trx_mysql_thread_id AS pid, "
            "t.trx_rows_locked AS rowsLocked, t.trx_rows_modified AS rowsModified, t.trx_lock_structs AS lockStructs, "
            "t.trx_tables_locked AS tablesLocked, t.trx_isolation_level AS isolation, t.trx_is_read_only AS readOnly, "
            "t.trx_operation_state AS operation, t.trx_query AS query, "
            "TIMESTAMPDIFF(SECOND, t.trx_wait_started, NOW()) AS waitSeconds, p.USER AS user, "
            "SUBSTRING_INDEX(p.HOST, ':', 1) AS host, p.DB AS db, p.COMMAND AS command, p.TIME AS commandSeconds, "
            "p.STATE AS threadState "
            "FROM information_schema.INNODB_TRX t LEFT JOIN information_schema.PROCESSLIST p ON p.ID = t.trx_mysql_thread_id "
            f"WHERE t.trx_mysql_thread_id <> CONNECTION_ID() AND TIMESTAMPDIFF(SECOND, t.trx_started, NOW()) >= {s} "
            f"ORDER BY t.trx_started, t.trx_id LIMIT {int(max_items)}"),
        "trxCount": ("SELECT COUNT(*) AS n FROM information_schema.INNODB_TRX WHERE trx_mysql_thread_id <> CONNECTION_ID() "
                     f"AND TIMESTAMPDIFF(SECOND, trx_started, NOW()) >= {s}"),
        "blocking": ("SELECT BLOCKING_ENGINE_TRANSACTION_ID AS trxId, COUNT(*) AS waiters "
                     "FROM performance_schema.data_lock_waits GROUP BY BLOCKING_ENGINE_TRANSACTION_ID"),
        "statements": (
            "SELECT ID AS pid, USER AS user, SUBSTRING_INDEX(HOST, ':', 1) AS host, DB AS db, TIME AS seconds, "
            "STATE AS state, INFO AS info FROM information_schema.PROCESSLIST WHERE ID <> CONNECTION_ID() "
            "AND COMMAND = 'Query' AND USER NOT IN ('system user', 'event_scheduler') "
            f"AND TIME >= {s} ORDER BY TIME DESC, ID LIMIT {int(max_items)}"),
    }


def _int(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def build(res, max_items, ctx):
    blocking = {}
    rows = res.rows_or_none("blocking", ctx, scope="data_lock_waits")
    for r in rows or []:
        blocking[str(r["trxId"])] = _int(r["waiters"]) or 0
    trx = []
    for r in res.rows("trx"):
        trx.append({
            "trxId": str(r["trxId"]), "state": r["state"], "started": r["started"], "ageSeconds": _int(r["ageSeconds"]),
            "pid": _int(r["pid"]), "user": r.get("user"), "host": r.get("host"), "db": r.get("db"),
            "command": r.get("command"), "idleInTransaction": r.get("command") == "Sleep",
            "threadState": r.get("threadState"), "operation": r.get("operation"),
            "rowsLocked": _int(r["rowsLocked"]), "rowsModified": _int(r["rowsModified"]),
            "tablesLocked": _int(r["tablesLocked"]), "isolation": r.get("isolation"),
            "readOnly": bool(_int(r.get("readOnly"))), "waitingSeconds": _int(r.get("waitSeconds")),
            "blockingWaiters": blocking.get(str(r["trxId"]), 0) if rows is not None else None,
            "statement": normalize(r.get("query")),
        })
    total = _int((res.rows("trxCount") or [{}])[0].get("n")) or len(trx)
    stmts = [{"pid": _int(r["pid"]), "user": r["user"], "host": r["host"], "db": r.get("db"), "seconds": _int(r["seconds"]),
              "state": r.get("state"), "statement": normalize(r.get("info"))} for r in res.rows("statements")]
    return {"transactions": {"items": trx, "total": total, "omitted": max(0, total - len(trx)), "truncated": total > len(trx)},
            "statements": {"items": stmts, "total": len(stmts), "truncated": len(stmts) >= max_items}}


def long_running(ctx, min_seconds, max_items):
    if isinstance(min_seconds, bool) or not 0 <= int(min_seconds) <= MAX_MIN_DURATION:
        raise RwError("invalid_input", f"minDuration must be from 0s to {MAX_MIN_DURATION}s")
    return build(run_queries(ctx, queries(min_seconds, max_items)), max_items, ctx)
