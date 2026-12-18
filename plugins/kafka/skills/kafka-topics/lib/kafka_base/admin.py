"""The skills' work: run Kafka's CLIs in a broker of the target StatefulSet and shape what they print."""

import json
import re
from datetime import datetime, timezone

from kafka_base import parse
from kafka_base.errors import RwError
from kafka_base.kube import broker_pod, exec_tool, target
from kafka_base.text import cut, first

GROUPS = "kafka-consumer-groups.sh"
TOPICS = "kafka-topics.sh"
OFFSETS = "kafka-get-offsets.sh"
CONSOLE = "kafka-console-consumer.sh"
NAME = re.compile(r"^[A-Za-z0-9._-]{1,249}$")
SERVER = re.compile(r"^[A-Za-z0-9.\-\[\]:]+:\d{1,5}(,[A-Za-z0-9.\-\[\]:]+:\d{1,5})*$")
VALUE_LIMIT = 2048
CONSUMER_TIMEOUT_MS = 15000


class Broker:
    """The broker pod a task runs Kafka's CLIs in."""

    def __init__(self, ctx, pod="", container="", bootstrap_server="localhost:9092"):
        if not SERVER.match(bootstrap_server or ""):
            raise RwError("invalid_input", f"bootstrapServer must be host:port[,host:port], got {bootstrap_server!r}")
        self.ctx = ctx
        self.namespace, self.statefulset = target(ctx)
        self.pod, self.container, self.pods = broker_pod(ctx, self.namespace, self.statefulset, pod, container)
        self.bootstrap = bootstrap_server

    def run(self, tool, *args, ok_codes=(0,)):
        return exec_tool(self.ctx, self.namespace, self.pod["name"], self.container, tool,
                         ["--bootstrap-server", self.bootstrap, *args], ok_codes)

    def where(self):
        return {"namespace": self.namespace, "statefulset": self.statefulset, "pod": self.pod["name"],
                "container": self.container, "bootstrapServer": self.bootstrap,
                "brokerPods": [{"name": p["name"], "phase": p["phase"], "ready": p["ready"], "node": p["node"]}
                               for p in self.pods]}


def _check_name(kind, value):
    if value and not NAME.match(value):
        raise RwError("invalid_input", f"{kind} must be a Kafka {kind} name ([A-Za-z0-9._-]), got {value!r}")


def _iso(ms):
    if ms is None:
        return None
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + f"{ms % 1000:03d}Z"


# ---------------------------------------------------------------- consumer groups

def group_lag(ctx, group="", pod="", container="", bootstrap_server="localhost:9092", max_rows=200):
    """Per group: state, members, coordinator and lag (total, max, by partition), stale groups first."""
    _check_name("group", group)
    b = Broker(ctx, pod, container, bootstrap_server)
    scope = ["--group", group] if group else ["--all-groups"]
    st_out, st_err = b.run(GROUPS, "--describe", *scope, "--state")
    off_out, off_err = b.run(GROUPS, "--describe", *scope)
    errs = parse.errors(st_out) + parse.errors(off_out)
    notices = parse.group_notices(st_out + off_out, st_err + off_err)
    states = parse.group_states(st_out)
    rows = parse.group_offsets(off_out)
    if group and notices.get(group) == "does-not-exist":
        raise RwError("not_found", f"consumer group {group!r} does not exist")
    for e in errs:
        if "does not exist" not in e:
            ctx.error("dependency", cut(f"{GROUPS}: {e}"), scope=f"group/{group}" if group else None)
    names = sorted(set(states) | {r["group"] for r in rows})
    groups = []
    for name in names:
        mine = [r for r in rows if r["group"] == name]
        s = states.get(name) or {}
        lags = [r["lag"] for r in mine if r["lag"] is not None]
        detail, omitted = first(sorted(mine, key=lambda r: (r["topic"] or "", r["partition"] or 0)), max_rows)
        groups.append({
            "group": name, "state": s.get("state"), "members": s.get("members"),
            "coordinator": s.get("coordinator"), "coordinatorBrokerId": s.get("coordinatorId"),
            "assignmentStrategy": s.get("assignmentStrategy"),
            "noActiveMembers": notices.get(name) == "no-active-members" or s.get("state") == "Empty",
            "rebalancing": notices.get(name) == "rebalancing",
            "topics": sorted({r["topic"] for r in mine if r["topic"]}),
            "partitions": len(mine), "partitionsWithLag": sum(1 for x in lags if x > 0),
            "totalLag": sum(lags) if lags else None, "maxLag": max(lags) if lags else None,
            "consumers": sorted({r["consumerId"] for r in mine if r["consumerId"]}),
            "hosts": sorted({r["host"] for r in mine if r["host"]}),
            "byPartition": [{k: r[k] for k in ("topic", "partition", "currentOffset", "logEndOffset", "lag",
                                                "consumerId", "host")} for r in detail],
            "byPartitionOmitted": omitted})
    groups.sort(key=lambda g: (not g["noActiveMembers"], -(g["totalLag"] or 0), g["group"]))
    summary = {"groups": len(groups), "withoutActiveMembers": [g["group"] for g in groups if g["noActiveMembers"]],
               "rebalancing": [g["group"] for g in groups if g["rebalancing"]],
               "totalLag": sum(g["totalLag"] or 0 for g in groups)}
    return {"broker": b.where(), "summary": summary, "groups": groups}


def group_members(ctx, group, pod="", container="", bootstrap_server="localhost:9092"):
    if not group:
        raise RwError("invalid_input", "group is required")
    _check_name("group", group)
    b = Broker(ctx, pod, container, bootstrap_server)
    out, err = b.run(GROUPS, "--describe", "--group", group, "--members", "--verbose")
    notices = parse.group_notices(out, err)
    if notices.get(group) == "does-not-exist":
        raise RwError("not_found", f"consumer group {group!r} does not exist")
    members = parse.group_members(out)
    return {"broker": b.where(), "group": group, "noActiveMembers": notices.get(group) == "no-active-members",
            "rebalancing": notices.get(group) == "rebalancing", "members": members}


# ---------------------------------------------------------------- topics

def topic_partitions(ctx, topic="", include_internal=False, pod="", container="", bootstrap_server="localhost:9092",
                     max_rows=500):
    """Topics with partition count, replication factor, overrides, and per partition leader, replicas and ISR,
    flagged where a partition is under-replicated, leaderless, or led by a broker other than its preferred one."""
    _check_name("topic", topic)
    b = Broker(ctx, pod, container, bootstrap_server)
    args = ["--describe"] + (["--topic", topic] if topic else []) + ([] if include_internal else ["--exclude-internal"])
    out, _ = b.run(TOPICS, *args)
    topics, parts = parse.topics_describe(out)
    if topic and topic not in topics:
        raise RwError("not_found", f"topic {topic!r} does not exist")
    leaders, flagged = {}, []
    for p in parts:
        p["underReplicated"] = len(p["isr"]) < len(p["replicas"])
        p["leaderless"] = p["leader"] is None
        p["preferredLeader"] = bool(p["replicas"]) and p["leader"] == p["replicas"][0]
        p["isrInReplicaOrder"] = p["isr"] == [r for r in p["replicas"] if r in p["isr"]]
        if p["leader"] is not None:
            leaders[str(p["leader"])] = leaders.get(str(p["leader"]), 0) + 1
        if p["underReplicated"] or p["leaderless"] or not p["preferredLeader"]:
            flagged.append(p)
    brokers = sorted({r for p in parts for r in p["replicas"]})
    out_topics = []
    for name in sorted(topics):
        mine = [p for p in parts if p["topic"] == name]
        shown, omitted = first(mine, max_rows)
        out_topics.append({"topic": name, **topics[name],
                           "underReplicated": sum(p["underReplicated"] for p in mine),
                           "leaderless": sum(p["leaderless"] for p in mine),
                           "notOnPreferredLeader": sum(not p["preferredLeader"] for p in mine),
                           "isrReordered": sum(not p["isrInReplicaOrder"] for p in mine),
                           "partitions": [{k: p[k] for k in ("partition", "leader", "replicas", "isr",
                                                             "underReplicated", "preferredLeader")} for p in shown],
                           "partitionsOmitted": omitted})
    summary = {"topics": len(out_topics), "partitions": len(parts),
               "underReplicated": sum(p["underReplicated"] for p in parts),
               "leaderless": sum(p["leaderless"] for p in parts),
               "notOnPreferredLeader": sum(not p["preferredLeader"] for p in parts),
               "brokersInReplicaSets": brokers,
               "brokersLeadingNothing": [x for x in brokers if str(x) not in leaders],
               "leadersPerBroker": dict(sorted(leaders.items(), key=lambda kv: int(kv[0])))}
    return {"broker": b.where(), "summary": summary, "topics": out_topics}


# ---------------------------------------------------------------- records

def last_events(ctx, topic, count=5, partition=-1, group="", pod="", container="", bootstrap_server="localhost:9092",
                max_partitions=12, limit=20):
    """The newest records on a topic (count per partition, newest first overall), read with the console consumer
    from fixed offsets, never by joining a group. With `group`, each record says whether that group has consumed it
    (its offset is below the group's committed offset)."""
    if not topic:
        raise RwError("invalid_input", "topic is required")
    _check_name("topic", topic)
    _check_name("group", group)
    if not 1 <= int(count) <= 50:
        raise RwError("invalid_input", f"count must be 1 to 50, got {count}")
    b = Broker(ctx, pod, container, bootstrap_server)
    end_out, end_err = b.run(OFFSETS, "--topic", topic, ok_codes=(0, 1))
    ends = parse.offsets(end_out, topic)
    if not ends:
        if "Could not match any topic-partitions" in end_err:
            raise RwError("not_found", f"topic {topic!r} does not exist (kafka-get-offsets.sh matched no partition)")
        raise RwError("dependency", cut(f"{OFFSETS} --topic {topic} printed no offsets: {end_err.strip()}"))
    start_out, _ = b.run(OFFSETS, "--topic", topic, "--time", "earliest")
    starts = parse.offsets(start_out, topic)
    committed, group_state = {}, None
    if group:
        g_out, g_err = b.run(GROUPS, "--describe", "--group", group)
        notices = parse.group_notices(g_out, g_err)
        if notices.get(group) == "does-not-exist":
            raise RwError("not_found", f"consumer group {group!r} does not exist")
        group_state = "no-active-members" if notices.get(group) == "no-active-members" else "active"
        committed = {r["partition"]: r["currentOffset"] for r in parse.group_offsets(g_out) if r["topic"] == topic}
    wanted = sorted(p for (_, p) in ends)
    if int(partition) >= 0:
        if int(partition) not in wanted:
            raise RwError("not_found", f"topic {topic!r} has no partition {partition}")
        wanted = [int(partition)]
    nonempty = [p for p in wanted if ends[(topic, p)] > starts.get((topic, p), 0)]
    nonempty.sort(key=lambda p: -ends[(topic, p)])
    read, skipped = nonempty[:max_partitions], nonempty[max_partitions:]
    records = []
    for p in sorted(read):
        end, start = ends[(topic, p)], starts.get((topic, p), 0)
        offset = max(start, end - int(count))
        n = end - offset
        out, err = b.run(CONSOLE, "--topic", topic, "--partition", str(p), "--offset", str(offset), "--max-messages",
                         str(n), "--timeout-ms", str(CONSUMER_TIMEOUT_MS), "--property", "print.timestamp=true",
                         "--property", "print.partition=true", "--property", "print.offset=true", "--property",
                         "print.key=true")
        got = parse.console_records(out)
        if len(got) < n:
            ctx.error("timeout", f"partition {p}: read {len(got)} of {n} records before the consumer timed out",
                      scope=f"topic/{topic}/{p}")
        records += got
    records.sort(key=lambda r: (r["timestamp"] or 0, r["partition"], r["offset"]), reverse=True)
    shown, omitted = first(records, limit)
    events = []
    for r in shown:
        value = r["value"]
        try:
            parsed = json.loads(value)
        except ValueError:
            parsed = None
        ev = {"partition": r["partition"], "offset": r["offset"], "timestamp": _iso(r["timestamp"]), "key": r["key"],
              "value": cut(value, VALUE_LIMIT), "json": parsed if isinstance(parsed, dict) else None}
        if group:
            c = committed.get(r["partition"])
            ev["consumedByGroup"] = None if c is None else r["offset"] < c
        events.append(ev)
    parts = []
    for p in wanted:
        row = {"partition": p, "logStartOffset": starts.get((topic, p)), "logEndOffset": ends[(topic, p)]}
        if group:
            c = committed.get(p)
            row["groupCommittedOffset"] = c
            row["groupLag"] = None if c is None else ends[(topic, p)] - c
        parts.append(row)
    out = {"broker": b.where(), "topic": topic, "events": events, "eventsOmitted": omitted, "partitions": parts,
           "partitionsNotRead": skipped}
    if group:
        out["group"] = {"group": group, "state": group_state,
                        "unconsumedShown": sum(1 for e in events if e.get("consumedByGroup") is False)}
    return out
