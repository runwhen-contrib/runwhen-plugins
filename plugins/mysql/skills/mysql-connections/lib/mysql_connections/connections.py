"""connections: who is connected and doing what, against max_connections."""

from .db import run_queries
from .sqltext import normalize

STATUS = ("Threads_connected", "Threads_running", "Max_used_connections", "Max_used_connections_time",
          "Aborted_connects", "Aborted_clients", "Connections", "Uptime")
VARIABLES = ("max_connections", "max_user_connections", "wait_timeout", "hostname", "read_only")
VISIBILITY_MESSAGE = ("information_schema.PROCESSLIST shows only this account's own sessions: grant PROCESS to see "
                      "every session")


def queries(max_items):
    names = ", ".join(f"'{n}'" for n in STATUS)
    var_names = ", ".join(f"'{n}'" for n in VARIABLES)
    return {
        "status": f"SELECT VARIABLE_NAME AS name, VARIABLE_VALUE AS value FROM performance_schema.global_status "
                  f"WHERE VARIABLE_NAME IN ({names})",
        "variables": f"SELECT VARIABLE_NAME AS name, VARIABLE_VALUE AS value FROM performance_schema.global_variables "
                     f"WHERE VARIABLE_NAME IN ({var_names})",
        "byAccount": "SELECT USER AS user, SUBSTRING_INDEX(HOST, ':', 1) AS host, COUNT(*) AS sessions, "
                     "SUM(CASE WHEN COMMAND NOT IN ('Sleep', 'Daemon') THEN 1 ELSE 0 END) AS active, "
                     "MAX(CASE WHEN COMMAND NOT IN ('Sleep', 'Daemon') THEN TIME END) AS longestActiveSeconds, "
                     "MAX(CASE WHEN COMMAND = 'Sleep' THEN TIME END) AS longestIdleSeconds "
                     "FROM information_schema.PROCESSLIST WHERE ID <> CONNECTION_ID() "
                     "GROUP BY USER, SUBSTRING_INDEX(HOST, ':', 1) ORDER BY sessions DESC, user, host "
                     f"LIMIT {int(max_items) + 1}",
        "accounts": "SELECT COUNT(*) AS n FROM (SELECT 1 FROM information_schema.PROCESSLIST WHERE ID <> CONNECTION_ID() "
                    "GROUP BY USER, SUBSTRING_INDEX(HOST, ':', 1)) a",
        "byCommand": "SELECT COMMAND AS command, COALESCE(STATE, '') AS state, COUNT(*) AS sessions, MAX(TIME) AS "
                     "longestSeconds FROM information_schema.PROCESSLIST WHERE ID <> CONNECTION_ID() "
                     "GROUP BY COMMAND, COALESCE(STATE, '') ORDER BY sessions DESC, command, state LIMIT 50",
        "byDatabase": "SELECT COALESCE(DB, '') AS db, COUNT(*) AS sessions FROM information_schema.PROCESSLIST "
                      "WHERE ID <> CONNECTION_ID() GROUP BY COALESCE(DB, '') ORDER BY sessions DESC, db LIMIT 50",
        "longest": "SELECT ID AS pid, USER AS user, SUBSTRING_INDEX(HOST, ':', 1) AS host, DB AS db, COMMAND AS command, "
                   "TIME AS seconds, STATE AS state, INFO AS info FROM information_schema.PROCESSLIST "
                   "WHERE ID <> CONNECTION_ID() AND COMMAND NOT IN ('Sleep', 'Daemon', 'Binlog Dump', 'Binlog Dump GTID') "
                   "AND USER NOT IN ('system user', 'event_scheduler') ORDER BY TIME DESC, ID LIMIT 10",
    }


def _int(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def build(res, max_items, ctx):
    status = {r["name"]: r["value"] for r in res.rows("status")}
    variables = {r["name"]: r["value"] for r in res.rows("variables")}
    accounts = res.rows("byAccount")
    total_accounts = _int((res.rows("accounts") or [{}])[0].get("n")) or 0
    connected = _int(status.get("Threads_connected"))
    max_conn = _int(variables.get("max_connections"))
    seen = sum(_int(a.get("sessions")) or 0 for a in accounts)
    visibility = "full"
    if connected and seen + 1 < connected * 0.5 and len(accounts) <= 1:
        visibility = "own"
        ctx.error("permission_denied", VISIBILITY_MESSAGE, scope="PROCESSLIST")
    items = [{"user": a["user"], "host": a["host"], "sessions": _int(a["sessions"]), "active": _int(a["active"]),
              "longestActiveSeconds": _int(a.get("longestActiveSeconds")),
              "longestIdleSeconds": _int(a.get("longestIdleSeconds"))} for a in accounts[:max_items]]
    return {
        "server": {"hostname": variables.get("hostname"), "readOnly": variables.get("read_only") in ("ON", "1")},
        "totals": {
            "connected": connected, "running": _int(status.get("Threads_running")), "maxConnections": max_conn,
            "utilization": round(connected / max_conn, 4) if connected is not None and max_conn else None,
            "maxUsed": _int(status.get("Max_used_connections")), "maxUsedAt": status.get("Max_used_connections_time"),
            "maxUserConnections": _int(variables.get("max_user_connections")),
            "waitTimeoutSeconds": _int(variables.get("wait_timeout")),
            "abortedConnects": _int(status.get("Aborted_connects")), "abortedClients": _int(status.get("Aborted_clients")),
            "connectionsSinceStart": _int(status.get("Connections")), "uptimeSeconds": _int(status.get("Uptime")),
        },
        "byAccount": {"items": items, "total": total_accounts, "omitted": max(0, total_accounts - len(items)),
                      "truncated": total_accounts > len(items)},
        "byCommand": [{"command": r["command"], "state": r["state"], "sessions": _int(r["sessions"]),
                       "longestSeconds": _int(r.get("longestSeconds"))} for r in res.rows("byCommand")],
        "byDatabase": [{"db": r["db"] or None, "sessions": _int(r["sessions"])} for r in res.rows("byDatabase")],
        "longestRunning": [{"pid": _int(r["pid"]), "user": r["user"], "host": r["host"], "db": r.get("db"),
                            "command": r["command"], "seconds": _int(r["seconds"]), "state": r.get("state"),
                            "statement": normalize(r.get("info"))} for r in res.rows("longest")],
        "visibility": visibility,
    }


def connections(ctx, max_items):
    return build(run_queries(ctx, queries(max_items)), max_items, ctx)
