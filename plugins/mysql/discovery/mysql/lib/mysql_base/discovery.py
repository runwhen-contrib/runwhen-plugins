"""discover: the server the connection lands on and the application schemas it serves, as facts and as an
rw.discovery.v1 sync.

A monitoring account usually has no privilege on the application schemas, so SHOW DATABASES does not list them. The
schemas are found where such an account can see them: information_schema.SCHEMATA (what it may see),
performance_schema's statement digests (SCHEMA_NAME, the default schema statements ran in since the digests were last
reset) and the default schema of the sessions connected now (PROCESSLIST, which PROCESS shows in full). MySQL's own
schemas are left out. Tables, users and grants are not resources."""

import time

from .db import run_queries
from .errors import RwError

PLATFORM = "mysql"
SOURCE = "mysql-base/discover"
BATCH = 500
SYSTEM_SCHEMAS = {"information_schema", "performance_schema", "sys", "mysql", "mysql_innodb_cluster_metadata"}

QUERIES = {
    "server": "SELECT @@hostname AS hostname, @@port AS port, @@version AS version, @@version_comment AS versionComment, "
              "@@server_uuid AS serverUuid, @@read_only AS readOnly, @@super_read_only AS superReadOnly, "
              "CURRENT_USER() AS currentUser",
    "aurora": "SELECT @@aurora_version AS auroraVersion",
    "group": "SELECT MEMBER_ROLE AS role, MEMBER_STATE AS state, @@group_replication_group_name AS groupName "
             "FROM performance_schema.replication_group_members WHERE MEMBER_ID = @@server_uuid",
    "schemata": "SELECT SCHEMA_NAME AS name FROM information_schema.SCHEMATA ORDER BY SCHEMA_NAME",
    "digests": "SELECT SCHEMA_NAME AS name, SUM(COUNT_STAR) AS statements FROM "
               "performance_schema.events_statements_summary_by_digest WHERE SCHEMA_NAME IS NOT NULL "
               "GROUP BY SCHEMA_NAME ORDER BY SCHEMA_NAME",
    "sessions": "SELECT DB AS name, COUNT(*) AS sessions FROM information_schema.PROCESSLIST WHERE DB IS NOT NULL "
                "GROUP BY DB ORDER BY DB",
}


def target_name(resource):
    resource = resource or {}
    if resource.get("type") != f"{PLATFORM}/connection" or not resource.get("name"):
        raise RwError("invalid_input", f"discover runs on a mysql/connection, got {resource.get('type')!r}")
    return str(resource["name"])


def role_of(server, aurora, group):
    """primary | secondary (Group Replication), writer | reader (Aurora), read-only | standalone (anything else)."""
    if group:
        return "primary" if group[0].get("role") == "PRIMARY" else "secondary"
    if aurora:
        return "reader" if int(server.get("readOnly") or 0) else "writer"
    return "read-only" if int(server.get("readOnly") or 0) else "standalone"


def instance_facts(res, ctx):
    rows = res.rows("server")
    if not rows:
        raise RwError("internal", "the server returned no identity")
    s = rows[0]
    aurora_rows = None if res.error("aurora") else res.rows("aurora")      # 1193 off Aurora: not an error
    group = None
    if res.error("group") is None:
        group = res.rows("group") or None
    elif res.error("group").get("code") not in (1146, 1109, 1193):      # no Group Replication here
        res.rows_or_none("group", ctx, scope="replication_group_members")
    aurora = (aurora_rows or [{}])[0].get("auroraVersion") if aurora_rows else None
    return {
        "hostname": s.get("hostname"),
        "port": int(s.get("port") or 0),
        "version": str(s.get("version")),
        "versionComment": s.get("versionComment"),
        "flavor": "aurora" if aurora else ("group-replication" if group else "mysql"),
        "auroraVersion": aurora,
        "groupName": (group or [{}])[0].get("groupName") if group else None,
        "role": role_of(s, aurora, group),
        "readOnly": bool(int(s.get("readOnly") or 0)),
        "superReadOnly": bool(int(s.get("superReadOnly") or 0)),
        "serverUuid": s.get("serverUuid"),
        "currentUser": s.get("currentUser"),
    }


def schema_facts(res, ctx):
    """[{name, seenIn, statements, sessions}] sorted by name; a source the account may not read is a ctx.error."""
    found = {}
    for source in ("schemata", "digests", "sessions"):
        rows = res.rows_or_none(source, ctx, scope=source)
        for r in rows or []:
            name = r.get("name")
            if not name or str(name).lower() in SYSTEM_SCHEMAS:
                continue
            item = found.setdefault(name, {"name": name, "seenIn": [], "statements": 0, "sessions": 0})
            item["seenIn"].append(source)
            if source == "digests":
                item["statements"] = int(r.get("statements") or 0)
            if source == "sessions":
                item["sessions"] = int(r.get("sessions") or 0)
    return [found[k] for k in sorted(found)]


def summarize(counts, partitions, errors, duration_ms):
    totals = {"complete": 0, "failed": 0, "forbidden": 0, "excluded": 0}
    for p in partitions:
        totals[p["status"]] += 1
    summary = {"counts": dict(counts), "partitions": totals, "durationMs": duration_ms}
    if errors:
        summary["errors"] = list(errors)
    return summary


def schema_partitions(path, count):
    return [{"type": "schema", "parentPath": path, "status": "complete", "count": count}]


def build_sync(path, schemas, summary):
    items = [{"identity": {"platform": PLATFORM, "chain": [{"type": "schema", "name": s["name"]}]},
              "displayName": s["name"], "document": dict(s)} for s in schemas]
    batches = [{"seq": i // BATCH + 1, "items": items[i: i + BATCH]} for i in range(0, len(items), BATCH)]
    return {"apiVersion": "rw.discovery.v1", "open": {"source": SOURCE, "scopePath": path, "mode": "full"},
            "batches": batches, "commit": {"partitions": schema_partitions(path, len(schemas)), "summary": summary}}


def discover(ctx, max_items):
    started = time.monotonic()
    resource = ctx.resource
    target_name(resource)
    path = resource["path"]
    res = run_queries(ctx, QUERIES)
    instance = instance_facts(res, ctx)
    schemas = schema_facts(res, ctx)
    errors = [{"code": e["code"], "message": e["message"], "scope": e.get("scope")} for e in ctx.errors]
    summary = summarize({"schema": len(schemas)}, schema_partitions(path, len(schemas)), errors,
                        int((time.monotonic() - started) * 1000))
    sync = build_sync(path, schemas, summary)
    items = schemas[:max_items]
    return {"summary": summary, "instance": instance,
            "schemas": {"items": items, "total": len(schemas), "omitted": max(0, len(schemas) - max_items)}}, sync
