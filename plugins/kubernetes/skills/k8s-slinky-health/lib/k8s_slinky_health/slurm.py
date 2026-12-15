"""Slurm's own view, parsed (pure), and the Slinky custom resources as facts.

`scontrol show node|partition|job|reservation` prints each record as `Key=Value` pairs over one
or more lines, records separated by a blank line (slurm.schedmd.com/scontrol.html, Slurm 25.11);
a value with spaces (OS=, Reason=) continues over the tokens that have no `=`. Times have no zone:
slurmctld prints its local time, which Slinky's images run as UTC.
"""

import re
from datetime import datetime, timezone

from k8s_slinky_health.common import condition_of, is_true, nested, trunc

_RECORDS = re.compile(r"\n\s*\n")


def parse_records(text):
    """[{key: value}] of scontrol's show output; lines without any `Key=` (a 'No reservations in
    the system' message) give no record."""
    out = []
    for block in _RECORDS.split((text or "").strip()):
        rec, last = {}, None
        for token in block.split():
            key, sep, value = token.partition("=")
            if sep and key and not key.startswith(("#", "[")) and (last is None or re.match(r"^[A-Za-z][\w:/.]*$", key)):
                rec[key] = value
                last = key
            elif last is not None:
                rec[last] = f"{rec[last]} {token}"
        if rec:
            out.append(rec)
    return out


def null(value):
    return None if value in (None, "", "(null)", "N/A", "None", "Unknown") else value


def tres(text):
    """'cpu=96,node=1,gres/gpu=4' -> {'cpu': '96', 'node': '1', 'gres/gpu': '4'}."""
    out = {}
    for part in (null(text) or "").split(","):
        k, sep, v = part.partition("=")
        if sep:
            out[k.strip()] = v.strip()
    return out


def gpus(text):
    """GPUs in a TRES string: gres/gpu, else the sum of the typed gres/gpu:<type> entries."""
    t = tres(text)
    if "gres/gpu" in t:
        return _int(t["gres/gpu"])
    typed = [_int(v) for k, v in t.items() if k.startswith("gres/gpu:")]
    return sum(x for x in typed if x is not None) if typed else None


def _int(value):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def slurm_time(value):
    value = null(value)
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def hours(delta):
    return round(delta.total_seconds() / 3600, 2)


def duration_hours(text):
    """Slurm's [D-]HH:MM:SS (or MM:SS) as hours, None when not a duration."""
    text = null(text)
    if not text or text in ("UNLIMITED", "INFINITE"):
        return None
    days, _, rest = text.rpartition("-") if "-" in text else ("0", "", text)
    parts = [_int(p) for p in rest.split(":")]
    if None in parts or _int(days) is None:
        return None
    while len(parts) < 3:
        parts.insert(0, 0)
    h, m, s = parts[-3:]
    return round(_int(days) * 24 + h + m / 60 + s / 3600, 2)


# --------------------------------------------------------------- nodes ----


def node_view(rec, pods):
    state = rec.get("State") or ""
    flags = [f for f in state.split("+") if f]
    reason, cut = trunc(null(rec.get("Reason")))
    name = rec.get("NodeName")
    pod = pods.get(name)
    return {
        "name": name,
        "state": state or None,
        "baseState": (flags[0].rstrip("*").upper() if flags else None),
        "flags": flags[1:],
        "notResponding": "NOT_RESPONDING" in flags or state.endswith("*"),
        "reason": reason,
        "partitions": [p for p in (null(rec.get("Partitions")) or "").split(",") if p],
        "gres": null(rec.get("Gres")),
        "gpus": gpus(rec.get("CfgTRES")),
        "gpusAllocated": gpus(rec.get("AllocTRES")) or 0,
        "cpusAllocated": _int(rec.get("CPUAlloc")),
        "cpus": _int(rec.get("CPUTot")),
        "memoryAllocatedMB": _int(rec.get("AllocMem")),
        "memoryMB": _int(rec.get("RealMemory")),
        "version": null(rec.get("Version")),
        "bootTime": null(rec.get("BootTime")),
        "slurmdStartTime": null(rec.get("SlurmdStartTime")),
        "lastBusyTime": null(rec.get("LastBusyTime")),
        "pod": pod,
    }


def partition_view(rec):
    return {
        "name": rec.get("PartitionName"),
        "state": null(rec.get("State")),
        "default": rec.get("Default") == "YES",
        "nodes": null(rec.get("Nodes")),
        "totalNodes": _int(rec.get("TotalNodes")),
        "totalCpus": _int(rec.get("TotalCPUs")),
        "gpus": gpus(rec.get("TRES")),
        "maxTime": null(rec.get("MaxTime")),
    }


# ---------------------------------------------------------------- jobs ----

STATE_ORDER = {"PENDING": 0, "RUNNING": 1, "SUSPENDED": 2, "COMPLETING": 3}


def job_view(rec, now):
    end = slurm_time(rec.get("EndTime"))
    reason, _ = trunc(null(rec.get("Reason")))
    state = rec.get("JobState")
    return {
        "id": _int(rec.get("JobId")),
        "name": rec.get("JobName"),
        "user": (rec.get("UserId") or "").split("(")[0] or None,
        "account": null(rec.get("Account")),
        "partition": null(rec.get("Partition")),
        "state": state,
        "reason": reason,
        "nodes": null(rec.get("NodeList")),
        "gpus": gpus(rec.get("AllocTRES")) if null(rec.get("AllocTRES")) else gpus(rec.get("ReqTRES")),
        "cpus": _int(rec.get("NumCPUs")),
        "submitTime": null(rec.get("SubmitTime")),
        "startTime": null(rec.get("StartTime")),
        "endTime": null(rec.get("EndTime")),
        "endsInHours": hours(end - now) if end and state == "RUNNING" else None,
        "runTime": null(rec.get("RunTime")),
        "runHours": duration_hours(rec.get("RunTime")),
        "timeLimit": null(rec.get("TimeLimit")),
        "reservation": null(rec.get("Reservation")),
        "exitCode": null(rec.get("ExitCode")),
    }


def job_sort_key(job):
    return (STATE_ORDER.get(job["state"], 9), -(job["id"] or 0))


# -------------------------------------------------------- reservations ----


def reservation_view(rec, now, jobs, pods, threshold_hours):
    start, end = slurm_time(rec.get("StartTime")), slurm_time(rec.get("EndTime"))
    names = expand_nodes(rec.get("Nodes"))
    running = [j for j in jobs if j["reservation"] == rec.get("ReservationName") and j["state"] == "RUNNING"]
    dur = hours(end - start) if start and end else duration_hours(rec.get("Duration"))
    return {
        "name": rec.get("ReservationName"),
        "state": null(rec.get("State")),
        "startTime": null(rec.get("StartTime")),
        "endTime": null(rec.get("EndTime")),
        "duration": null(rec.get("Duration")),
        "durationHours": dur,
        "durationAtOrAboveThreshold": None if dur is None else dur >= float(threshold_hours),
        "startedHoursAgo": hours(now - start) if start and start <= now else None,
        "endsInHours": hours(end - now) if end else None,
        "nodes": null(rec.get("Nodes")),
        "nodeCount": _int(rec.get("NodeCnt")),
        "gpus": gpus(rec.get("TRES")),
        "users": null(rec.get("Users")),
        "accounts": null(rec.get("Accounts")),
        "flags": [f for f in (null(rec.get("Flags")) or "").split(",") if f],
        "partition": null(rec.get("PartitionName")),
        "runningJobs": nested(
            {"id": j["id"], "name": j["name"], "user": j["user"], "gpus": j["gpus"], "endTime": j["endTime"]}
            for j in running
        ),
        "pods": nested(pods[n] | {"slurmNode": n} if pods.get(n) else {"slurmNode": n, "pod": None} for n in names),
    }


def expand_nodes(text):
    """A Slurm hostlist ('a-[0-2],b-0') as names; ranges are expanded, at most 200 names."""
    text = null(text) or ""
    out = []
    for part in re.findall(r"[^,\[]+(?:\[[^\]]*\])?[^,]*", text):
        m = re.match(r"^(.*)\[([^\]]*)\](.*)$", part)
        if not m:
            out.append(part)
            continue
        prefix, body, suffix = m.groups()
        for item in body.split(","):
            lo, sep, hi = item.partition("-")
            if sep and lo.isdigit() and hi.isdigit():
                out += [f"{prefix}{str(i).zfill(len(lo))}{suffix}" for i in range(int(lo), int(hi) + 1)][:200]
            else:
                out.append(f"{prefix}{item}{suffix}")
    return out[:200]


# --------------------------------------------------------- Slinky CRs ----

ROLES = {"slurmctld": "controller", "slurmd": "worker", "slurmdbd": "accounting", "slurmrestd": "restapi",
         "login": "login", "sackd": "login", "mariadb": "database", "mysql": "database"}


def role_of(workload):
    names = [c.get("name") for c in (((workload.get("spec") or {}).get("template") or {}).get("spec") or {}).get("containers") or []]
    for n in names:
        if n in ROLES:
            return ROLES[n]
    return None


def nodeset_for(workload, nodesets):
    meta = workload.get("metadata") or {}
    uids = {(n.get("metadata") or {}).get("uid"): n["metadata"]["name"] for n in nodesets}
    for ref in meta.get("ownerReferences") or []:
        if ref.get("uid") in uids:
            return uids[ref["uid"]]
    name = meta.get("name") or ""
    for n in sorted(nodesets, key=lambda x: -len(x["metadata"]["name"])):
        nn = n["metadata"]["name"]
        if name == nn or name.endswith(f"-{nn}"):
            return nn
    return None


def cr_view(obj):
    status = obj.get("status") or {}
    spec = obj.get("spec") or {}
    ready = condition_of(obj, "Ready")
    out = {
        "name": (obj.get("metadata") or {}).get("name"),
        "ready": is_true(ready),
        "readyCondition": ready,
        "controller": ((spec.get("controllerRef") or {}).get("name")),
        "replicas": spec.get("replicas"),
        "status": {k: v for k, v in status.items() if k != "conditions" and not isinstance(v, (dict, list))} or None,
    }
    if spec.get("clusterName"):
        out["clusterName"] = spec["clusterName"]
    return out
