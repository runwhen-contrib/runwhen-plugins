"""replication-status: the server's role and how its replication looks from it: Group Replication members and their
queues (InnoDB Cluster), asynchronous channels, Aurora replicas, and InnoDB Cluster routers' last check-in."""

from .db import run_queries

QUERIES = {
    "server": "SELECT @@hostname AS hostname, @@port AS port, @@server_uuid AS serverUuid, @@read_only AS readOnly, "
              "@@super_read_only AS superReadOnly, @@version AS version",
    "aurora": "SELECT @@aurora_version AS auroraVersion, @@innodb_read_only AS innodbReadOnly",
    "group": "SELECT @@group_replication_group_name AS groupName, @@group_replication_single_primary_mode AS singlePrimary",
    "members": "SELECT MEMBER_ID AS memberId, MEMBER_HOST AS host, MEMBER_PORT AS port, MEMBER_STATE AS state, "
               "MEMBER_ROLE AS role, MEMBER_VERSION AS version FROM performance_schema.replication_group_members "
               "ORDER BY MEMBER_HOST",
    "memberStats": "SELECT MEMBER_ID AS memberId, COUNT_TRANSACTIONS_IN_QUEUE AS certifierQueue, "
                   "COUNT_TRANSACTIONS_REMOTE_IN_APPLIER_QUEUE AS applierQueue, COUNT_CONFLICTS_DETECTED AS conflicts "
                   "FROM performance_schema.replication_group_member_stats",
    "channels": "SELECT c.CHANNEL_NAME AS channel, c.SERVICE_STATE AS receiver, a.SERVICE_STATE AS applier, "
                "c.LAST_ERROR_NUMBER AS lastErrorNumber, c.LAST_ERROR_MESSAGE AS lastErrorMessage, "
                "c.LAST_HEARTBEAT_TIMESTAMP AS lastHeartbeat, c.SOURCE_UUID AS sourceUuid "
                "FROM performance_schema.replication_connection_status c LEFT JOIN "
                "performance_schema.replication_applier_status a ON a.CHANNEL_NAME = c.CHANNEL_NAME ORDER BY c.CHANNEL_NAME",
    "auroraReplicas": "SELECT SERVER_ID AS instance, SESSION_ID AS sessionId, REPLICA_LAG_IN_MILLISECONDS AS lagMs, "
                      "LAST_UPDATE_TIMESTAMP AS lastUpdate FROM information_schema.REPLICA_HOST_STATUS ORDER BY SERVER_ID",
    "routers": "SELECT address, version, last_check_in AS lastCheckIn, TIMESTAMPDIFF(SECOND, last_check_in, NOW()) AS "
               "sinceCheckInSeconds FROM mysql_innodb_cluster_metadata.routers ORDER BY address",
}
ABSENT = {1109, 1146, 1193, 1049}         # no such table/variable/schema here: not this kind of server


def _int(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def _optional(res, name, ctx):
    """Rows of a query that only some servers answer: None when the server has no such thing, a ctx.error when the
    account may not read it."""
    err = res.error(name)
    if err is not None and err.get("code") in ABSENT:
        return None
    return res.rows_or_none(name, ctx, scope=name)


def build(res, max_items, ctx):
    s = res.rows("server")[0]
    aurora = _optional(res, "aurora", ctx)
    group = _optional(res, "group", ctx)
    members = _optional(res, "members", ctx) or []
    stats = {r["memberId"]: r for r in (_optional(res, "memberStats", ctx) or [])}
    group_name = (group or [{}])[0].get("groupName") if group else None
    gr = None
    if group_name and members:
        items = []
        for m in members[:max_items]:
            st = stats.get(m["memberId"]) or {}
            items.append({"host": m["host"], "port": _int(m["port"]), "state": m["state"], "role": m["role"],
                          "version": m.get("version"), "self": m["memberId"] == s.get("serverUuid"),
                          "applierQueue": _int(st.get("applierQueue")), "certifierQueue": _int(st.get("certifierQueue"))})
        me = next((m for m in items if m["self"]), None)
        gr = {"groupName": group_name, "primary": [m["host"] for m in items if m["role"] == "PRIMARY"],
              "online": sum(1 for m in items if m["state"] == "ONLINE"), "total": len(members),
              "thisMember": {"role": me["role"], "state": me["state"]} if me else None, "members": items}
    channels = [c for c in (_optional(res, "channels", ctx) or []) if not str(c["channel"]).startswith("group_replication")]
    aurora_version = (aurora or [{}])[0].get("auroraVersion") if aurora else None
    replicas = None
    if aurora_version:
        rows = _optional(res, "auroraReplicas", ctx) or []
        replicas = [{"instance": r["instance"], "writer": r.get("sessionId") == "MASTER_SESSION_ID",
                     "lagMs": r.get("lagMs"), "lastUpdate": r.get("lastUpdate")} for r in rows[:max_items]]
    routers = _optional(res, "routers", ctx) if gr else None
    read_only = bool(_int(s.get("readOnly")))
    if gr and gr["thisMember"]:
        role = "primary" if gr["thisMember"]["role"] == "PRIMARY" else "secondary"
    elif aurora_version:
        role = "reader" if read_only else "writer"
    elif channels:
        role = "replica"
    else:
        role = "read-only" if read_only else "standalone"
    return {
        "server": {"hostname": s.get("hostname"), "port": _int(s.get("port")), "version": s.get("version"),
                   "serverUuid": s.get("serverUuid"), "role": role, "readOnly": read_only,
                   "superReadOnly": bool(_int(s.get("superReadOnly"))), "auroraVersion": aurora_version},
        "groupReplication": gr,
        "channels": [{"channel": c["channel"], "receiver": c.get("receiver"), "applier": c.get("applier"),
                      "lastErrorNumber": _int(c.get("lastErrorNumber")), "lastErrorMessage": c.get("lastErrorMessage") or None,
                      "lastHeartbeat": c.get("lastHeartbeat"), "sourceUuid": c.get("sourceUuid")} for c in channels],
        "auroraReplicas": replicas,
        "routers": None if routers is None else [
            {"address": r["address"], "version": r.get("version"), "lastCheckIn": r.get("lastCheckIn"),
             "sinceCheckInSeconds": _int(r.get("sinceCheckInSeconds"))} for r in routers],
    }


def replication_status(ctx, max_items):
    return build(run_queries(ctx, QUERIES), max_items, ctx)
