"""Parsers for the text Kafka 3.x's CLIs print (ConsumerGroupCommand, TopicCommand, GetOffsetShell, ConsoleConsumer).
Pure functions: text in, dicts out."""

import re

STATES = ("Stable", "Empty", "Dead", "PreparingRebalance", "CompletingRebalance", "Assigning", "Reconciling")
_STATE_ROW = re.compile(r"^(\S+)\s+(\S+) +\((\d+)\)\s+(?:(\S+)\s+)?(" + "|".join(STATES) + r")\s+(\d+)\s*$")
_NO_MEMBERS = re.compile(r"Consumer group '([^']+)' has no active members\.")
_REBALANCING = re.compile(r"Warning: Consumer group '([^']+)' is rebalancing\.")
_MISSING = re.compile(r"Error: (?:The )?[Cc]onsumer group '([^']+)' does not exist\.")


def _num(text):
    return None if text in (None, "-") else int(text)


def group_notices(stdout, stderr):
    """{group: notice}: no-active-members, rebalancing, does-not-exist (the tool's own notices)."""
    out = {}
    for rx, what in ((_NO_MEMBERS, "no-active-members"), (_REBALANCING, "rebalancing"), (_MISSING, "does-not-exist")):
        for m in rx.finditer((stdout or "") + "\n" + (stderr or "")):
            out[m.group(1)] = what
    return out


def errors(stdout):
    """`Error: ...` lines ConsumerGroupCommand prints on stdout (it exits 0 after them)."""
    return [line[len("Error: "):] for line in (stdout or "").splitlines() if line.startswith("Error: ")]


def group_offsets(stdout):
    """--describe [--offsets]: rows {group, topic, partition, currentOffset, logEndOffset, lag, consumerId, host,
    clientId}; "-" is None."""
    rows = []
    header = None
    for line in (stdout or "").splitlines():
        if line.startswith("GROUP ") and "CURRENT-OFFSET" in line:
            header = line.split()
            continue
        if header is None or not line.strip() or line.startswith("Error:"):
            continue
        cells = line.split(None, len(header) - 1)
        if len(cells) < len(header):
            continue
        r = dict(zip(header, cells))
        rows.append({"group": r["GROUP"], "topic": None if r["TOPIC"] == "-" else r["TOPIC"],
                     "partition": _num(r["PARTITION"]), "currentOffset": _num(r["CURRENT-OFFSET"]),
                     "logEndOffset": _num(r["LOG-END-OFFSET"]), "lag": _num(r["LAG"]),
                     "consumerId": None if r["CONSUMER-ID"] == "-" else r["CONSUMER-ID"],
                     "host": None if r["HOST"] == "-" else r["HOST"].lstrip("/"),
                     "clientId": None if r["CLIENT-ID"].strip() == "-" else r["CLIENT-ID"].strip()})
    return rows


def group_states(stdout):
    """--describe --state: {group: {coordinator, coordinatorId, assignmentStrategy, state, members}}."""
    out = {}
    for line in (stdout or "").splitlines():
        m = _STATE_ROW.match(line)
        if m and m.group(1) != "GROUP":
            out[m.group(1)] = {"coordinator": m.group(2), "coordinatorId": int(m.group(3)),
                               "assignmentStrategy": m.group(4) or None, "state": m.group(5),
                               "members": int(m.group(6))}
    return out


def group_list_states(stdout):
    """--list --state: {group: state}."""
    out = {}
    lines = (stdout or "").splitlines()
    for line in lines[1:] if lines and lines[0].split() == ["GROUP", "STATE"] else []:
        cells = line.split()
        if len(cells) == 2:
            out[cells[0]] = cells[1]
    return out


def group_members(stdout):
    """--describe --members [--verbose]: rows {group, consumerId, groupInstanceId, host, clientId, partitions,
    assignment}."""
    rows = []
    header = None
    for line in (stdout or "").splitlines():
        if line.startswith("GROUP ") and "CONSUMER-ID" in line and "#PARTITIONS" in line:
            header = line.split()
            continue
        if header is None or not line.strip() or line.startswith("Error:"):
            continue
        n = len(header) - (1 if "ASSIGNMENT" in header else 0)
        cells = line.split(None, n)
        if len(cells) < n:
            continue
        r = dict(zip(header[:n], cells[:n]))
        assignment = cells[n].strip() if len(cells) > n else ""
        topics = {}
        for m in re.finditer(r"([^\s(,]+)\(([\d,]*)\)", assignment):
            topics[m.group(1)] = [int(x) for x in m.group(2).split(",") if x]
        rows.append({"group": r["GROUP"], "consumerId": r["CONSUMER-ID"],
                     "groupInstanceId": r.get("GROUP-INSTANCE-ID"), "host": r["HOST"].lstrip("/"),
                     "clientId": r["CLIENT-ID"], "partitions": int(r["#PARTITIONS"]),
                     "assignment": topics if "ASSIGNMENT" in header else None})
    return rows


def topics_describe(stdout):
    """kafka-topics.sh --describe: ({topic: {topicId, partitionCount, replicationFactor, configs}}, [partitions])."""
    topics, parts = {}, []
    for line in (stdout or "").splitlines():
        if not line.strip():
            continue
        fields = {}
        for cell in line.strip().split("\t"):
            key, sep, value = cell.partition(": ")
            if not sep and cell.endswith(":"):
                key, value = cell[:-1], ""
            fields[key.strip()] = value.strip()
        if line.startswith("\t") and "Partition" in fields:
            leader = fields.get("Leader")
            parts.append({"topic": fields.get("Topic"), "partition": int(fields["Partition"]),
                          "leader": None if leader in (None, "none", "-1") else int(leader),
                          "replicas": [int(x) for x in fields.get("Replicas", "").split(",") if x],
                          "isr": [int(x) for x in fields.get("Isr", "").split(",") if x]})
        elif line.startswith("Topic:"):
            configs = {}
            for kv in fields.get("Configs", "").split(","):
                k, sep, v = kv.partition("=")
                if sep:
                    configs[k] = v
            topics[fields["Topic"]] = {"topicId": fields.get("TopicId"),
                                       "partitionCount": int(fields.get("PartitionCount", 0)),
                                       "replicationFactor": int(fields.get("ReplicationFactor", 0)),
                                       "configs": configs}
    return topics, parts


def offsets(stdout, topic=None):
    """kafka-get-offsets.sh: {(topic, partition): offset}, optionally for one topic."""
    out = {}
    for line in (stdout or "").splitlines():
        cells = line.strip().rsplit(":", 2)
        if len(cells) != 3 or not cells[1].isdigit():
            continue
        try:
            off = int(cells[2])
        except ValueError:
            continue
        if topic is None or cells[0] == topic:
            out[(cells[0], int(cells[1]))] = off
    return out


def console_records(stdout):
    """kafka-console-consumer.sh with print.timestamp, print.partition, print.offset and print.key: records
    {timestamp (ms or None), partition, offset, key, value}."""
    out = []
    for line in (stdout or "").splitlines():
        cells = line.split("\t", 4)
        if len(cells) < 5 or not cells[1].startswith("Partition:") or not cells[2].startswith("Offset:"):
            continue
        stamp = cells[0].split(":", 1)[1] if ":" in cells[0] else ""
        out.append({"timestamp": int(stamp) if stamp.lstrip("-").isdigit() else None,
                    "partition": int(cells[1].split(":", 1)[1]), "offset": int(cells[2].split(":", 1)[1]),
                    "key": None if cells[3] == "null" else cells[3], "value": cells[4]})
    return out


def processed(stderr):
    """The count in ConsoleConsumer's "Processed a total of N messages", or None."""
    m = re.search(r"Processed a total of (\d+) messages", stderr or "")
    return int(m.group(1)) if m else None
