"""GPU health on a GPU server: nvidia-smi, DCGM (dcgmi) and the kernel's NVRM Xid events.

Output formats parsed here, from NVIDIA's documentation:
- `nvidia-smi --query-gpu=<fields> --format=csv,noheader,nounits` (nvidia-smi(1), "--query-gpu";
  `nvidia-smi --help-query-gpu` lists the fields). A GPU nvidia-smi cannot open prints
  `Unable to determine the device handle for GPU<bus id>: <reason>` in its place and nvidia-smi
  exits 15 (NVML_ERROR_GPU_IS_LOST) after Xid 79.
- `nvidia-smi -q -d ROW_REMAPPER` (the "Remapped Rows" section of nvidia-smi -q).
- `dcgmi discovery -l`, `dcgmi health -c`, `dcgmi diag -r 1` (DCGM User Guide: "Discovery",
  "Health and Diagnostics"); their tables are parsed by cell, not by column width.
- the kernel log: `NVRM: Xid (PCI:<domain:bus:device>): <code>, <details>` (NVIDIA "Xid Errors",
  https://docs.nvidia.com/deploy/xid-errors/), with the `NVRM: GPU at PCI:<bus>: <uuid>` and
  `NVRM: GPU Board Serial Number: <serial>` lines the driver prints before it, from
  `dmesg --time-format=iso` or `journalctl -k -o short-iso-precise`.
"""

import csv
import io
import re
from datetime import datetime, timedelta, timezone

from . import ssh
from .errors import RwError
from .util import bounded, clip, na, parse_duration, stamp, to_float, to_int

QUERY_FIELDS = (
    ("index", "index", "int"),
    ("pci.bus_id", "busId", "str"),
    ("uuid", "uuid", "str"),
    ("name", "name", "str"),
    ("serial", "serial", "str"),
    ("driver_version", "driverVersion", "str"),
    ("pstate", "pstate", "str"),
    ("temperature.gpu", "temperatureC", "int"),
    ("power.draw", "powerW", "float"),
    ("power.limit", "powerLimitW", "float"),
    ("utilization.gpu", "utilizationPct", "int"),
    ("memory.used", "memoryUsedMiB", "int"),
    ("memory.total", "memoryTotalMiB", "int"),
    ("ecc.errors.corrected.volatile.total", "eccCorrectedVolatile", "int"),
    ("ecc.errors.uncorrected.volatile.total", "eccUncorrectedVolatile", "int"),
    ("ecc.errors.uncorrected.aggregate.total", "eccUncorrectedAggregate", "int"),
    ("pcie.link.gen.current", "pcieGen", "int"),
    ("pcie.link.gen.max", "pcieGenMax", "int"),
    ("pcie.link.width.current", "pcieWidth", "int"),
    ("pcie.link.width.max", "pcieWidthMax", "int"),
)
MAP_FIELDS = (("index", "index", "int"), ("pci.bus_id", "busId", "str"), ("uuid", "uuid", "str"),
              ("serial", "serial", "str"))
EXIT_GPU_LOST = 15

_LOST = re.compile(
    r"^Unable to determine the device handle for (?:GPU|gpu) ?([0-9A-Fa-f]{4,8}:[0-9A-Fa-f]{2}:[0-9A-Fa-f]{2}(?:\.[0-7])?):?\s*(.*)$"
)
_BUS = re.compile(r"^(?:([0-9A-Fa-f]{1,8}):)?([0-9A-Fa-f]{2}):([0-9A-Fa-f]{2})(?:\.([0-7]))?$")

# NVIDIA's Xid catalog (https://docs.nvidia.com/deploy/xid-errors/): the codes a GPU fleet sees most.
XID_NAMES = {
    13: "Graphics Engine Exception",
    31: "GPU memory page fault",
    32: "Invalid or corrupted push buffer stream",
    43: "GPU stopped processing",
    45: "Preemptive cleanup, due to previous errors",
    48: "Double Bit ECC Error",
    61: "Internal micro-controller breakpoint/warning",
    62: "Internal micro-controller halt",
    63: "ECC page retirement or row remapping recording event",
    64: "ECC page retirement or row remapper recording failure",
    74: "NVLink Error",
    79: "GPU has fallen off the bus",
    92: "High single-bit ECC error rate",
    94: "Contained ECC error",
    95: "Uncontained ECC error",
    119: "GSP RPC Timeout",
    120: "GSP Error",
    140: "Unrecovered ECC Error",
    154: "GPU Recovery Action Changed",
}


# --------------------------------------------------------------------------- bus ids


def bus_id(text):
    """nvidia-smi's form of a PCI address, `00000000:43:00.0`, from any of its spellings
    (`0000:43:00`, `00000000:43:00.0`, `43:00.0`); None when it is not one."""
    m = _BUS.match(str(text or "").strip())
    if not m:
        return None
    domain = int(m.group(1) or "0", 16)
    return f"{domain:08X}:{m.group(2).upper()}:{m.group(3).upper()}.{m.group(4) or '0'}"


def bus_key(text):
    """`0000:43:00`: domain, bus and device, the part an Xid line names (no function)."""
    full = bus_id(text)
    if full is None:
        return None
    domain, bus, rest = full.split(":")
    return f"{int(domain, 16):04x}:{bus.lower()}:{rest.split('.')[0].lower()}"


# --------------------------------------------------------------------------- nvidia-smi


def query_command(fields):
    return ssh.quote("nvidia-smi", "--query-gpu=" + ",".join(f for f, _, _ in fields), "--format=csv,noheader,nounits")


def _cast(value, kind):
    if kind == "int":
        return to_int(value)
    if kind == "float":
        return to_float(value)
    return na(value)


def parse_query(text, fields=QUERY_FIELDS):
    """The GPUs in a `--query-gpu ... --format=csv,noheader,nounits` answer, in order. A GPU
    nvidia-smi could not open is {index: its position, busId, state: lost, error}."""
    gpus = []
    for line in (text or "").splitlines():
        if not line.strip():
            continue
        m = _LOST.match(line.strip())
        if m:
            gpus.append({"index": len(gpus), "busId": bus_id(m.group(1)), "state": "lost",
                         "error": clip(m.group(2) or "unknown error", 200)})
            continue
        row = next(csv.reader(io.StringIO(line), skipinitialspace=True))
        if len(row) != len(fields):
            raise RwError(
                "internal", f"nvidia-smi printed a row with {len(row)} values for {len(fields)} fields: {clip(line, 200)}"
            )
        gpu = {key: _cast(value, kind) for (_, key, kind), value in zip(fields, row)}
        if gpu.get("busId"):
            gpu["busId"] = bus_id(gpu["busId"]) or gpu["busId"]
        gpu["state"] = "ok"
        gpus.append(gpu)
    return gpus


def parse_remapped_rows(text):
    """{busId: {correctable, uncorrectable, pending, failure}} from `nvidia-smi -q -d ROW_REMAPPER`
    (or the full `nvidia-smi -q`, whose Remapped Rows section is the same)."""
    out, bus, section_indent = {}, None, None
    keys = {
        "correctable error": ("correctable", to_int),
        "uncorrectable error": ("uncorrectable", to_int),
        "pending": ("pending", lambda v: None if na(v) is None else na(v).lower() == "yes"),
        "remapping failure occurred": ("failure", lambda v: None if na(v) is None else na(v).lower() == "yes"),
    }
    for line in (text or "").splitlines():
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(" "))
        head = re.match(r"^GPU\s+(\S+)\s*$", line)
        if head and indent == 0:
            bus = bus_id(head.group(1))
            section_indent = None
            continue
        label, sep, value = line.strip().partition(":")
        label = label.strip().lower()
        if bus and label == "remapped rows":
            section_indent = indent
            if sep and na(value) is None and value.strip():
                out[bus] = {"correctable": None, "uncorrectable": None, "pending": None, "failure": None}
            continue
        if section_indent is not None and indent <= section_indent:
            section_indent = None
        if bus and section_indent is not None and sep and label in keys:
            name, cast = keys[label]
            out.setdefault(bus, {})[name] = cast(value)
    return out


def list_gpus(ctx, target, max_temperature):
    """{gpus, summary}: every GPU's identity, temperature, power, memory, ECC, PCIe link and
    remapped rows, with the GPUs nvidia-smi could not open marked lost."""
    res = ssh.run(ctx, query_command(QUERY_FIELDS), target=target, what="nvidia-smi --query-gpu")
    if res.rc not in (0, EXIT_GPU_LOST):
        raise ssh.failure(res, "nvidia-smi --query-gpu")
    gpus = parse_query(res.stdout)
    if not gpus:
        raise ssh.failure(res, "nvidia-smi --query-gpu") if res.rc else RwError("not_found", "nvidia-smi lists no GPU on this host")
    remap = {}
    rr = ssh.run(ctx, ssh.quote("nvidia-smi", "-q", "-d", "ROW_REMAPPER"), target=target, what="nvidia-smi -q -d ROW_REMAPPER")
    if rr.rc in (0, EXIT_GPU_LOST):
        remap = parse_remapped_rows(rr.stdout)
    else:
        err = ssh.failure(rr, "nvidia-smi -q -d ROW_REMAPPER")
        ctx.error(err.code, err.message, scope="remappedRows")
    for gpu in gpus:
        rows = remap.get(gpu.get("busId"))
        gpu["remappedRows"] = rows if rows else None
        if gpu["state"] != "ok":
            continue
        temp = gpu.get("temperatureC")
        gpu["temperatureAboveMax"] = None if temp is None else temp > max_temperature
        unc = [gpu.get("eccUncorrectedVolatile"), gpu.get("eccUncorrectedAggregate")]
        gpu["uncorrectedEcc"] = None if all(v is None for v in unc) else any((v or 0) > 0 for v in unc)
        width, wmax = gpu.get("pcieWidth"), gpu.get("pcieWidthMax")
        gpu["pcieWidthBelowMax"] = None if width is None or wmax is None else width < wmax
    ok = [g for g in gpus if g["state"] == "ok"]
    summary = {
        "count": len(gpus),
        "lost": sum(1 for g in gpus if g["state"] == "lost"),
        "driverVersion": next((g.get("driverVersion") for g in ok if g.get("driverVersion")), None),
        "temperatureAboveMax": sum(1 for g in ok if g.get("temperatureAboveMax")),
        "uncorrectedEcc": sum(1 for g in ok if g.get("uncorrectedEcc")),
        "remapPending": sum(1 for g in gpus if (g.get("remappedRows") or {}).get("pending")),
        "remapFailure": sum(1 for g in gpus if (g.get("remappedRows") or {}).get("failure")),
        "pcieWidthBelowMax": sum(1 for g in ok if g.get("pcieWidthBelowMax")),
        "maxTemperatureC": max_temperature,
    }
    return {"gpus": gpus, "summary": summary}


# --------------------------------------------------------------------------- kernel Xid events

_ISO = re.compile(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:[,.](\d+))?(Z|[+-]\d{2}:?\d{2})\s+(.*)$")
_JOURNAL = re.compile(
    r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:[,.](\d+))?(Z|[+-]\d{2}:?\d{2})\s+\S+\s+kernel:\s+(.*)$"
)
_CTIME = re.compile(r"^\[([A-Z][a-z]{2} [A-Z][a-z]{2} [ \d]\d \d{2}:\d{2}:\d{2} \d{4})\]\s+(.*)$")
_MONO = re.compile(r"^\[\s*(\d+(?:\.\d+)?)\]\s+(.*)$")
_XID = re.compile(
    r"NVRM: Xid \((?:PCI:)?([0-9A-Fa-f]{4,8}:[0-9A-Fa-f]{2}:[0-9A-Fa-f]{2}(?:\.[0-7])?)\): (\d+),\s*(.*)$"
)
_GPU_AT = re.compile(r"NVRM: GPU at PCI:([0-9A-Fa-f]{4,8}:[0-9A-Fa-f]{2}:[0-9A-Fa-f]{2}(?:\.[0-7])?): (GPU-[0-9A-Fa-f-]+)")
_SERIAL = re.compile(r"NVRM: GPU Board Serial Number: (\S+)")
_PID = re.compile(r"pid='?([^',\s]+)'?")
_PNAME = re.compile(r"name=([^,]+)")


def _offset(text):
    if text == "Z":
        return timezone.utc
    sign = 1 if text[0] == "+" else -1
    digits = text[1:].replace(":", "")
    return timezone(sign * timedelta(hours=int(digits[:2]), minutes=int(digits[2:4])))


def parse_line_time(line):
    """(datetime or None, seconds since boot or None, message) for one kernel log line in
    dmesg --time-format=iso, journalctl -o short-iso-precise, dmesg -T or plain dmesg form."""
    for pattern in (_JOURNAL, _ISO):
        m = pattern.match(line)
        if m:
            frac = (m.group(2) or "0")[:6].ljust(6, "0")
            moment = datetime.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S").replace(
                microsecond=int(frac), tzinfo=_offset(m.group(3))
            )
            return moment.astimezone(timezone.utc), None, m.group(4)
    m = _CTIME.match(line)
    if m:
        moment = datetime.strptime(" ".join(m.group(1).split()), "%a %b %d %H:%M:%S %Y")
        return moment.replace(tzinfo=timezone.utc), None, m.group(2)
    m = _MONO.match(line)
    if m:
        return None, float(m.group(1)), m.group(2)
    return None, None, line


def parse_xids(text):
    """Xid events from kernel log text, oldest first, each with the GPU uuid and serial the
    driver printed for that PCI address before it (when it did)."""
    events, uuids, serials, last_bus = [], {}, {}, None
    for line in (text or "").splitlines():
        if not line.strip():
            continue
        moment, uptime, message = parse_line_time(line.rstrip())
        m = _GPU_AT.search(message)
        if m:
            last_bus = bus_key(m.group(1))
            uuids[last_bus] = m.group(2)
            continue
        m = _SERIAL.search(message)
        if m and last_bus:
            serials[last_bus] = m.group(1)
            continue
        m = _XID.search(message)
        if not m:
            continue
        key = bus_key(m.group(1))
        code = int(m.group(2))
        detail = m.group(3).strip()
        pid = _PID.search(detail)
        pname = _PNAME.search(detail)
        events.append(
            {
                "time": stamp(moment) if moment else None,
                "uptimeSeconds": uptime,
                "xid": code,
                "name": XID_NAMES.get(code),
                "pci": key,
                "busId": bus_id(m.group(1)),
                "pid": None if not pid or pid.group(1) in ("<unknown>", "0") else pid.group(1),
                "process": None if not pname or pname.group(1).strip() == "<unknown>" else pname.group(1).strip(),
                "message": clip(message, 500),
                "gpuUuid": uuids.get(key),
                "gpuSerial": serials.get(key),
                "gpuIndex": None,
            }
        )
    return events


def xid_command(source, lookback_seconds):
    if source == "journal":
        since = ["--since", f"-{int(lookback_seconds)}s"] if lookback_seconds else ["-b"]
        return ssh.quote("journalctl", "-k", "--no-pager", "-q", "-o", "short-iso-precise", *since)
    return ssh.quote("dmesg", "--time-format=iso")


def list_xid_events(ctx, target, source, lookback, max_items):
    """{events (newest first, bounded), byXid, byGpu}: the NVRM Xid events in the kernel log."""
    if source not in ("dmesg", "journal"):
        raise RwError("invalid_input", "source must be dmesg or journal")
    seconds = parse_duration(lookback, "lookback", allow_zero=True)
    what = "journalctl -k" if source == "journal" else "dmesg"
    res = ssh.require(ssh.run(ctx, xid_command(source, seconds), target=target, root=True, what=what), what)
    events = parse_xids(res.stdout)
    if seconds:
        floor = ctx.now() - timedelta(seconds=seconds)
        events = [e for e in events if e["time"] is None or e["time"] >= stamp(floor)]
    if events:
        gm = ssh.run(ctx, query_command(MAP_FIELDS), target=target, what="nvidia-smi --query-gpu=index,pci.bus_id")
        if gm.rc in (0, EXIT_GPU_LOST):
            gpus = {bus_key(g["busId"]): g for g in parse_query(gm.stdout, MAP_FIELDS) if g.get("busId")}
            for e in events:
                gpu = gpus.get(e["pci"])
                if gpu:
                    e["gpuIndex"] = gpu.get("index")
                    e["gpuUuid"] = e["gpuUuid"] or gpu.get("uuid")
                    e["gpuSerial"] = e["gpuSerial"] or gpu.get("serial")
                    e["gpuState"] = gpu.get("state")
        else:
            err = ssh.failure(gm, "nvidia-smi --query-gpu=index,pci.bus_id")
            ctx.error(err.code, err.message, scope="gpuMapping")
    by_xid, by_gpu = {}, {}
    for e in events:
        by_xid[str(e["xid"])] = by_xid.get(str(e["xid"]), 0) + 1
        key = e["busId"] or e["pci"]
        entry = by_gpu.setdefault(key, {"busId": e["busId"], "gpuIndex": e.get("gpuIndex"), "gpuUuid": e["gpuUuid"],
                                        "count": 0, "xids": []})
        entry["count"] += 1
        if e["xid"] not in entry["xids"]:
            entry["xids"].append(e["xid"])
    newest = list(reversed(events))
    return {
        "source": source,
        "events": bounded(newest, max_items),
        "byXid": by_xid,
        "byGpu": list(by_gpu.values()),
    }


# --------------------------------------------------------------------------- DCGM


def _cells(line):
    """The cells of a `| a | b |` table row, stripped; [] for a border line."""
    text = line.strip()
    if not text.startswith("|"):
        return []
    return [c.strip() for c in text.strip("|").split("|")]


def parse_discovery(text):
    """[{gpuId, name, busId, uuid}] from `dcgmi discovery -l`."""
    gpus, current = [], None
    in_gpus = False
    for line in (text or "").splitlines():
        if re.match(r"^\s*\d+ GPUs? found", line):
            in_gpus = True
            continue
        if re.match(r"^\s*\d+ (NvSwitch|ConnectX|CPU)", line, re.I):
            in_gpus = False
            current = None
            continue
        cells = _cells(line)
        if not in_gpus or len(cells) < 2:
            continue
        if cells[0].isdigit():
            current = {"gpuId": int(cells[0]), "name": None, "busId": None, "uuid": None}
            gpus.append(current)
        if current is None:
            continue
        label, _, value = cells[1].partition(":")
        label = label.strip().lower()
        if label == "name":
            current["name"] = value.strip()
        elif label == "pci bus id":
            current["busId"] = bus_id(value.strip()) or value.strip()
        elif label == "device uuid":
            current["uuid"] = value.strip()
    return gpus


_INCIDENT = re.compile(r"([A-Za-z][A-Za-z0-9 /]*?) system: (Pass|Healthy|Warning|Failure|Fail|Unknown)\s*-\s*")


def parse_health(text):
    """{overall, entities: [{entity, id, status, incidents: [{system, status, message}]}]} from
    `dcgmi health -c`."""
    overall, entities, current = None, [], None
    for line in (text or "").splitlines():
        cells = _cells(line)
        if not cells:
            continue
        joined = " ".join(c for c in cells if c)
        m = re.search(r"Overall Health:\s*(\w+)", joined)
        if m:
            overall = m.group(1)
            continue
        m = re.match(r"^(GPU|NvSwitch|CPU|CPU Core|Switch|Link) ID:\s*(\d+)$", cells[0])
        if m:
            current = {"entity": m.group(1), "id": int(m.group(2)),
                       "status": cells[1] if len(cells) > 1 else None, "text": []}
            entities.append(current)
            continue
        if current is not None and not cells[0] and len(cells) > 1 and cells[1]:
            current["text"].append(cells[1])
    for entity in entities:
        text_ = " ".join(entity.pop("text"))
        marks = list(_INCIDENT.finditer(text_))
        incidents = []
        for i, m in enumerate(marks):
            end = marks[i + 1].start() if i + 1 < len(marks) else len(text_)
            incidents.append({"system": m.group(1).strip(), "status": m.group(2),
                              "message": clip(text_[m.end():end].strip(" ;"), 500)})
        if not incidents and text_:
            incidents.append({"system": None, "status": entity["status"], "message": clip(text_, 500)})
        entity["incidents"] = incidents
    return {"overall": overall, "entities": entities}


def parse_diag(text):
    """{metadata, tests: [{section, name, result, gpus: {index: result}, warnings}], failed}
    from `dcgmi diag -r 1`."""
    metadata, tests, section, last = {}, [], None, None
    for line in (text or "").splitlines():
        m = re.match(r"^\s*[|+]-{3,}\s+(.+?)\s+-+[+|]", line)
        if m:
            section = m.group(1).strip()
            last = None
            continue
        cells = _cells(line)
        if len(cells) < 2 or (cells[0] == "Diagnostic" and cells[1] == "Result"):
            continue
        name, result = cells[0], cells[1]
        if section and section.lower() == "metadata":
            if name:
                metadata[name] = result
            continue
        if not name and last is not None:
            g = re.match(r"^GPU\s*(\d+)\s*:\s*(\w+)", result)
            if g:
                last["gpus"][g.group(1)] = g.group(2)
            elif result:
                last["warnings"].append(clip(result, 300))
            continue
        if name.lower() in ("warning", "info", "error") and last is not None:
            last["warnings"].append(clip(result, 300))
            continue
        if name:
            last = {"section": section, "name": name, "result": result.split(" - ")[0].strip() or None,
                    "detail": result.split(" - ", 1)[1].strip() if " - " in result else None,
                    "gpus": {}, "warnings": []}
            tests.append(last)
    failed = [t["name"] for t in tests if (t["result"] or "").lower().startswith("fail")
              or any(v.lower().startswith("fail") for v in t["gpus"].values())]
    return {"metadata": metadata, "tests": tests, "failed": failed}


def check_dcgm_health(ctx, target):
    """{gpus: DCGM's inventory, health: dcgmi health -c}."""
    disc = ssh.require(ssh.run(ctx, ssh.quote("dcgmi", "discovery", "-l"), target=target, what="dcgmi discovery -l"),
                       "dcgmi discovery -l")
    gpus = parse_discovery(disc.stdout)
    health = ssh.require(ssh.run(ctx, ssh.quote("dcgmi", "health", "-c"), target=target, what="dcgmi health -c"),
                         "dcgmi health -c")
    report = parse_health(health.stdout)
    if report["overall"] is None:
        raise RwError(
            "internal",
            "dcgmi health -c printed no health report (are health watches set, e.g. by dcgm-exporter?): "
            + clip(health.stdout or health.stderr, 300),
        )
    report["unhealthy"] = [e for e in report["entities"] if (e.get("status") or "").lower() not in ("healthy", "pass")]
    return {"gpus": gpus, "health": report}


def run_dcgm_diag(ctx, target, timeout_seconds):
    """dcgmi diag -r 1 (the quick, non-invasive level)."""
    res = ssh.run(ctx, ssh.quote("dcgmi", "diag", "-r", "1"), target=target, what="dcgmi diag -r 1",
                  command_timeout=timeout_seconds)
    report = parse_diag(res.stdout)
    if res.rc != 0 and not report["tests"]:
        raise ssh.failure(res, "dcgmi diag -r 1")
    report["level"] = 1
    report["exitCode"] = res.rc
    return report
