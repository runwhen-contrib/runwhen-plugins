"""lock-waits: InnoDB row-lock waits as blocking chains (performance_schema.data_lock_waits, data_locks, INNODB_TRX)."""

from .db import run_queries
from .sqltext import normalize

STATUS = ("Innodb_row_lock_current_waits", "Innodb_row_lock_waits", "Innodb_row_lock_time_max", "Innodb_deadlocks")


def queries(max_items):
    names = ", ".join(f"'{n}'" for n in STATUS)
    return {
        "waits": (
            "SELECT w.REQUESTING_ENGINE_TRANSACTION_ID AS waitingTrx, w.BLOCKING_ENGINE_TRANSACTION_ID AS blockingTrx, "
            "rl.OBJECT_SCHEMA AS lockSchema, rl.OBJECT_NAME AS lockTable, rl.INDEX_NAME AS lockIndex, "
            "rl.LOCK_TYPE AS lockType, rl.LOCK_MODE AS waitingMode, bl.LOCK_MODE AS blockingMode, "
            "rt.trx_mysql_thread_id AS waitingPid, TIMESTAMPDIFF(SECOND, rt.trx_wait_started, NOW()) AS waitSeconds, "
            "rt.trx_query AS waitingQuery, rp.USER AS waitingUser, SUBSTRING_INDEX(rp.HOST, ':', 1) AS waitingHost, "
            "bt.trx_mysql_thread_id AS blockingPid, bt.trx_state AS blockingTrxState, "
            "TIMESTAMPDIFF(SECOND, bt.trx_started, NOW()) AS blockingTrxAgeSeconds, bt.trx_rows_locked AS blockingRowsLocked, "
            "bt.trx_rows_modified AS blockingRowsModified, bt.trx_query AS blockingQuery, bp.USER AS blockingUser, "
            "SUBSTRING_INDEX(bp.HOST, ':', 1) AS blockingHost, bp.DB AS blockingDb, bp.COMMAND AS blockingCommand, "
            "bp.TIME AS blockingTime "
            "FROM performance_schema.data_lock_waits w "
            "JOIN performance_schema.data_locks rl ON rl.ENGINE_LOCK_ID = w.REQUESTING_ENGINE_LOCK_ID "
            "JOIN performance_schema.data_locks bl ON bl.ENGINE_LOCK_ID = w.BLOCKING_ENGINE_LOCK_ID "
            "LEFT JOIN information_schema.INNODB_TRX rt ON rt.trx_id = w.REQUESTING_ENGINE_TRANSACTION_ID "
            "LEFT JOIN information_schema.INNODB_TRX bt ON bt.trx_id = w.BLOCKING_ENGINE_TRANSACTION_ID "
            "LEFT JOIN information_schema.PROCESSLIST rp ON rp.ID = rt.trx_mysql_thread_id "
            "LEFT JOIN information_schema.PROCESSLIST bp ON bp.ID = bt.trx_mysql_thread_id "
            "ORDER BY waitSeconds DESC LIMIT 5000"),
        "status": f"SELECT VARIABLE_NAME AS name, VARIABLE_VALUE AS value FROM performance_schema.global_status "
                  f"WHERE VARIABLE_NAME IN ({names})",
        "timeout": "SELECT @@innodb_lock_wait_timeout AS lockWaitTimeout",
    }


def _int(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def build(res, max_items):
    rows = res.rows("waits")
    status = {r["name"]: r["value"] for r in res.rows("status")}
    timeout = _int((res.rows("timeout") or [{}])[0].get("lockWaitTimeout"))
    waiting = {str(r["waitingTrx"]) for r in rows}
    edges = {}
    for r in rows:
        edges.setdefault(str(r["waitingTrx"]), set()).add(str(r["blockingTrx"]))

    def roots_of(trx, seen=None):
        seen = seen or set()
        if trx in seen:
            return set(), 0
        seen.add(trx)
        out, depth = set(), 0
        for b in edges.get(trx, ()):
            if b in waiting:
                r, d = roots_of(b, seen)
                out |= r
                depth = max(depth, d + 1)
            else:
                out.add(b)
                depth = max(depth, 1)
        return out, depth

    waiters, blockers = {}, {}
    for r in rows:
        w = str(r["waitingTrx"])
        roots, depth = roots_of(w)
        item = waiters.setdefault(w, {
            "trxId": w, "pid": _int(r["waitingPid"]), "user": r.get("waitingUser"), "host": r.get("waitingHost"),
            "waitSeconds": _int(r["waitSeconds"]), "lockTable": f"{r['lockSchema']}.{r['lockTable']}",
            "lockIndex": r.get("lockIndex"), "lockType": r.get("lockType"), "lockMode": r.get("waitingMode"),
            "statement": normalize(r.get("waitingQuery")), "blockedBy": [], "rootBlockers": sorted(roots),
            "depth": depth})
        if str(r["blockingTrx"]) not in item["blockedBy"]:
            item["blockedBy"].append(str(r["blockingTrx"]))
        b = str(r["blockingTrx"])
        if b not in waiting:
            blk = blockers.setdefault(b, {
                "trxId": b, "pid": _int(r["blockingPid"]), "user": r.get("blockingUser"), "host": r.get("blockingHost"),
                "db": r.get("blockingDb"), "command": r.get("blockingCommand"), "trxState": r.get("blockingTrxState"),
                "trxAgeSeconds": _int(r["blockingTrxAgeSeconds"]), "rowsLocked": _int(r["blockingRowsLocked"]),
                "rowsModified": _int(r["blockingRowsModified"]), "lockMode": r.get("blockingMode"),
                "statement": normalize(r.get("blockingQuery")), "waiters": 0, "tables": []})
            blk["waiters"] += 1
            t = f"{r['lockSchema']}.{r['lockTable']}"
            if t not in blk["tables"]:
                blk["tables"].append(t)
    for blk in blockers.values():
        blk["waitersIncludingChains"] = sum(1 for w in waiters.values() if blk["trxId"] in w["rootBlockers"])
    wl = sorted(waiters.values(), key=lambda x: (-(x["waitSeconds"] or 0), x["trxId"]))
    bl = sorted(blockers.values(), key=lambda x: (-x["waitersIncludingChains"], -(x["trxAgeSeconds"] or 0), x["trxId"]))
    return {
        "waiters": {"items": wl[:max_items], "total": len(wl), "omitted": max(0, len(wl) - max_items),
                    "truncated": len(wl) > max_items},
        "rootBlockers": {"items": bl[:max_items], "total": len(bl), "omitted": max(0, len(bl) - max_items),
                         "truncated": len(bl) > max_items},
        "maxDepth": max([w["depth"] for w in wl] or [0]),
        "status": {"currentWaits": _int(status.get("Innodb_row_lock_current_waits")),
                   "waitsSinceStart": _int(status.get("Innodb_row_lock_waits")),
                   "longestWaitMs": _int(status.get("Innodb_row_lock_time_max")),
                   "deadlocksSinceStart": _int(status.get("Innodb_deadlocks")),
                   "lockWaitTimeoutSeconds": timeout},
    }


def lock_waits(ctx, max_items):
    return build(run_queries(ctx, queries(max_items)), max_items)
