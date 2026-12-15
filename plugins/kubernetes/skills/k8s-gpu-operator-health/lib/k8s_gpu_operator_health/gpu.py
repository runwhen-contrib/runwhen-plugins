"""Pure facts about the NVIDIA GPU Operator, GPU nodes, DCGM exporter metrics and nvidia-smi.

Sources: the GPU Operator docs (docs.nvidia.com/datacenter/cloud-native/gpu-operator: ClusterPolicy
and NVIDIADriver status, the operand DaemonSets, GPU Feature Discovery labels), dcgm-exporter's
default counters (github.com/NVIDIA/dcgm-exporter etc/default-counters.csv) and nvidia-smi's
--query-gpu fields (nvidia-smi --help-query-gpu).
"""

import re

from k8s_gpu_operator_health.common import condition_of, conditions, is_true, nested, trunc
from k8s_gpu_operator_health.pods import GPU, gpu_limit

# ClusterPolicy spec keys of the operands, in the order the operator deploys them.
COMPONENTS = (
    "driver",
    "toolkit",
    "devicePlugin",
    "dcgm",
    "dcgmExporter",
    "gfd",
    "migManager",
    "nodeStatusExporter",
    "validator",
    "sandboxWorkloads",
    "vgpuManager",
    "vgpuDeviceManager",
    "vfioManager",
    "kataManager",
    "ccManager",
    "cdi",
    "gds",
    "gdrcopy",
)
# Operand DaemonSet name (or name prefix ending in '-') -> ClusterPolicy component.
DAEMONSETS = (
    ("nvidia-driver-daemonset", "driver"),
    ("nvidia-gpu-driver-", "driver"),  # one per NVIDIADriver CR
    ("nvidia-container-toolkit-daemonset", "toolkit"),
    ("nvidia-device-plugin-daemonset", "devicePlugin"),
    ("nvidia-device-plugin-mps-control-daemon", "devicePlugin"),
    ("nvidia-dcgm-exporter", "dcgmExporter"),
    ("nvidia-dcgm", "dcgm"),
    ("gpu-feature-discovery", "gfd"),
    ("nvidia-mig-manager", "migManager"),
    ("nvidia-node-status-exporter", "nodeStatusExporter"),
    ("nvidia-operator-validator", "validator"),
    ("nvidia-sandbox-validator", "sandboxWorkloads"),
    ("nvidia-vgpu-manager-daemonset", "vgpuManager"),
    ("nvidia-vgpu-device-manager", "vgpuDeviceManager"),
    ("nvidia-vfio-manager", "vfioManager"),
    ("nvidia-kata-manager", "kataManager"),
    ("nvidia-cc-manager", "ccManager"),
    ("node-feature-discovery-worker", "nfd"),
)
LABEL = "nvidia.com/"


def component_of(name):
    for key, component in DAEMONSETS:
        if name == key or (key.endswith("-") and name.startswith(key)) or name.endswith(key):
            return component
    return None


# ------------------------------------------------------------ operator ----


def cluster_policy_view(obj):
    if obj is None:
        return None
    status = obj.get("status") or {}
    spec = obj.get("spec") or {}
    ready = condition_of(obj, "Ready")
    comps = []
    for key in COMPONENTS:
        part = spec.get(key)
        if not isinstance(part, dict):
            continue
        comps.append({"name": key, "enabled": part.get("enabled"), "version": part.get("version")})
    return {
        "name": (obj.get("metadata") or {}).get("name"),
        "state": status.get("state"),
        "namespace": status.get("namespace"),
        "ready": is_true(ready),
        "readyCondition": ready,
        "conditions": conditions(obj),
        "components": comps,
    }


def driver_view(obj):
    status = obj.get("status") or {}
    spec = obj.get("spec") or {}
    ready = condition_of(obj, "Ready")
    return {
        "name": (obj.get("metadata") or {}).get("name"),
        "driverType": spec.get("driverType"),
        "version": spec.get("version"),
        "state": status.get("state"),
        "ready": is_true(ready),
        "readyCondition": ready,
    }


def operand_sort_key(view):
    return (-(view.get("unavailable") or 0), (view.get("ready") or 0) >= (view.get("desired") or 0), view["name"])


# --------------------------------------------------------------- nodes ----


def _int(value):
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return None


def is_gpu_node(node, resource=GPU):
    labels = (node.get("metadata") or {}).get("labels") or {}
    cap = ((node.get("status") or {}).get("capacity") or {}).get(resource)
    return labels.get("nvidia.com/gpu.present") == "true" or (_int(cap) or 0) > 0


def driver_version(labels):
    parts = [labels.get(f"nvidia.com/cuda.driver.{k}") for k in ("major", "minor", "rev")]
    if not parts[0]:
        parts = [labels.get(f"nvidia.com/cuda.driver-version.{k}") for k in ("major", "minor", "revision")]
    return ".".join(p for p in parts if p) or None


def node_ready(node):
    for c in (node.get("status") or {}).get("conditions") or []:
        if c.get("type") == "Ready":
            return c.get("status") == "True"
    return None


def taint_text(t):
    value = f"={t['value']}" if t.get("value") else ""
    return f"{t.get('key')}{value}:{t.get('effect')}"


def gpu_node_view(node, pods, resource=GPU):
    """Capacity, allocatable and what GFD labelled, against what the node's pods ask for."""
    meta = node.get("metadata") or {}
    labels = meta.get("labels") or {}
    status = node.get("status") or {}
    cap = _int((status.get("capacity") or {}).get(resource))
    alloc = _int((status.get("allocatable") or {}).get(resource))
    label_count = _int(labels.get("nvidia.com/gpu.count"))
    on_node = [p for p in pods if (p.get("spec") or {}).get("nodeName") == meta.get("name")]
    users = sorted(
        ((f"{p['metadata'].get('namespace')}/{p['metadata']['name']}", gpu_limit(p, resource)) for p in on_node),
        key=lambda x: x[0],
    )
    users = [{"pod": name, "gpus": n} for name, n in users if n]
    requested = sum(u["gpus"] for u in users)
    return {
        "name": meta.get("name"),
        "ready": node_ready(node),
        "unschedulable": bool((node.get("spec") or {}).get("unschedulable")),
        "taints": nested(taint_text(t) for t in (node.get("spec") or {}).get("taints") or []),
        "gpuCapacity": cap,
        "gpuAllocatable": alloc,
        "allocatableBelowCapacity": None if cap is None or alloc is None else alloc < cap,
        "labelGpuCount": label_count,
        "product": labels.get("nvidia.com/gpu.product"),
        "family": labels.get("nvidia.com/gpu.family"),
        "memoryMiB": _int(labels.get("nvidia.com/gpu.memory")),
        "driverVersion": driver_version(labels),
        "cudaRuntime": ".".join(
            p for p in (labels.get("nvidia.com/cuda.runtime.major"), labels.get("nvidia.com/cuda.runtime.minor")) if p
        )
        or None,
        "migCapable": labels.get("nvidia.com/mig.capable"),
        "migConfig": labels.get("nvidia.com/mig.config"),
        "migConfigState": labels.get("nvidia.com/mig.config.state"),
        "gpusRequested": requested,
        "gpusFree": None if alloc is None else alloc - requested,
        "gpuPods": nested(users),
    }


def pending_gpu_pods(pods, resource=GPU):
    """Pods that ask for GPUs and are not scheduled, with the scheduler's reason."""
    out = []
    for p in pods:
        if (p.get("status") or {}).get("phase") != "Pending" or (p.get("spec") or {}).get("nodeName"):
            continue
        gpus = gpu_limit(p, resource)
        if not gpus:
            continue
        sched = next((c for c in (p.get("status") or {}).get("conditions") or [] if c.get("type") == "PodScheduled"), {})
        message, _ = trunc(sched.get("message"))
        out.append(
            {
                "namespace": p["metadata"].get("namespace"),
                "name": p["metadata"]["name"],
                "gpus": gpus,
                "reason": sched.get("reason"),
                "message": message,
                "insufficientGpu": f"Insufficient {resource}" in (sched.get("message") or ""),
            }
        )
    return sorted(out, key=lambda x: (x["namespace"] or "", x["name"]))


# ---------------------------------------------------------------- DCGM ----

_SAMPLE = re.compile(r"^([a-zA-Z_:][a-zA-Z0-9_:]*)(\{(.*)\})?\s+(\S+)(\s+\d+)?\s*$")
_LABEL = re.compile(r'([a-zA-Z_][a-zA-Z0-9_]*)="((?:[^"\\]|\\.)*)"')
# dcgm-exporter metric -> output field (default-counters.csv names; the XID field is the last Xid)
FIELDS = {
    "DCGM_FI_DEV_XID_ERRORS": "xid",
    "DCGM_FI_DEV_GPU_TEMP": "temperatureC",
    "DCGM_FI_DEV_MEMORY_TEMP": "memoryTemperatureC",
    "DCGM_FI_DEV_POWER_USAGE": "powerW",
    "DCGM_FI_DEV_GPU_UTIL": "utilizationPercent",
    "DCGM_FI_DEV_FB_USED": "fbUsedMiB",
    "DCGM_FI_DEV_FB_FREE": "fbFreeMiB",
    "DCGM_FI_DEV_ECC_DBE_VOL_TOTAL": "eccDbeVolatile",
    "DCGM_FI_DEV_ECC_SBE_VOL_TOTAL": "eccSbeVolatile",
    "DCGM_FI_DEV_UNCORRECTABLE_REMAPPED_ROWS": "uncorrectableRemappedRows",
    "DCGM_FI_DEV_ROW_REMAP_FAILURE": "rowRemapFailure",
    "DCGM_FI_DEV_PCIE_REPLAY_COUNTER": "pcieReplayCounter",
    "DCGM_FI_DEV_SM_CLOCK": "smClockMHz",
    "DCGM_FI_DEV_POWER_VIOLATION": "powerViolationUs",
    "DCGM_FI_DEV_THERMAL_VIOLATION": "thermalViolationUs",
}


def parse_exposition(text):
    """Prometheus text exposition -> [(metric, {label: value}, float value)]; comments skipped."""
    out = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        m = _SAMPLE.match(line)
        if not m:
            continue
        try:
            value = float(m.group(4))
        except ValueError:
            continue
        labels = {k: v.replace('\\"', '"').replace("\\\\", "\\") for k, v in _LABEL.findall(m.group(3) or "")}
        out.append((m.group(1), labels, value))
    return out


def _num(value):
    return int(value) if float(value).is_integer() else round(value, 3)


def gpu_rows(samples, node):
    """One row per GPU (by its gpu label) with the DCGM fields it reports; a field it does not
    report is null."""
    rows = {}
    for metric, labels, value in samples:
        field = FIELDS.get(metric)
        if field is None or "gpu" not in labels:
            continue
        row = rows.setdefault(
            labels["gpu"],
            {
                "node": node or labels.get("Hostname"),
                "gpu": _int(labels["gpu"]),
                "uuid": labels.get("UUID"),
                "pciBusId": labels.get("pci_bus_id"),
                "model": labels.get("modelName"),
                "driverVersion": labels.get("DCGM_FI_DRIVER_VERSION"),
                "pod": f"{labels['namespace']}/{labels['pod']}" if labels.get("pod") and labels.get("namespace") else None,
                **{f: None for f in FIELDS.values()},
            },
        )
        row[field] = _num(value)
        if not row["pod"] and labels.get("pod") and labels.get("namespace"):
            row["pod"] = f"{labels['namespace']}/{labels['pod']}"
    return sorted(rows.values(), key=lambda r: (r["gpu"] is None, r["gpu"] or 0))


def flag_rows(rows, temperature_c):
    for r in rows:
        r["xidNonZero"] = None if r["xid"] is None else r["xid"] != 0
        r["atOrAboveTemperature"] = None if r["temperatureC"] is None else r["temperatureC"] >= temperature_c
        r["uncorrectableErrors"] = (
            None
            if r["eccDbeVolatile"] is None and r["uncorrectableRemappedRows"] is None
            else bool((r["eccDbeVolatile"] or 0) or (r["uncorrectableRemappedRows"] or 0) or (r["rowRemapFailure"] or 0))
        )
    return rows


def missing_indices(expected, rows):
    if expected is None:
        return None
    seen = {r["gpu"] for r in rows if r["gpu"] is not None}
    return [i for i in range(expected) if i not in seen]


# ---------------------------------------------------------- nvidia-smi ----

SMI_FIELDS = (
    "index",
    "pci.bus_id",
    "uuid",
    "name",
    "temperature.gpu",
    "power.draw",
    "utilization.gpu",
    "memory.used",
    "memory.total",
    "ecc.errors.uncorrected.volatile.total",
)
_KEYS = (
    "index",
    "pciBusId",
    "uuid",
    "name",
    "temperatureC",
    "powerW",
    "utilizationPercent",
    "memoryUsedMiB",
    "memoryTotalMiB",
    "eccUncorrectedVolatile",
)
_HANDLE = re.compile(r"Unable to determine the device handle for (?:GPU|gpu )?\s*([0-9A-Fa-f:.]+)\s*:\s*(.*)")


def _cell(value, key):
    value = value.strip()
    if value in ("", "[N/A]", "N/A", "[Not Supported]", "[Unknown Error]"):
        return None
    if key in ("pciBusId", "uuid", "name"):
        return value
    try:
        num = float(value)
    except ValueError:
        return None
    return int(num) if num.is_integer() else num


def parse_smi(text):
    """(gpus, unreachable, other lines) of `nvidia-smi --query-gpu=... --format=csv,noheader,nounits`.
    A GPU the driver lost prints 'Unable to determine the device handle for GPU<bus>: <error>'
    instead of its row."""
    gpus, unreachable, other = [], [], []
    for line in (text or "").splitlines():
        if not line.strip():
            continue
        m = _HANDLE.search(line)
        if m:
            message, _ = trunc(line.strip())
            unreachable.append({"pciBusId": m.group(1), "error": m.group(2).strip() or None, "message": message})
            continue
        cells = line.split(",")
        if len(cells) != len(SMI_FIELDS):
            other.append(trunc(line.strip())[0])
            continue
        gpus.append({k: _cell(v, k) for k, v in zip(_KEYS, cells)})
    return gpus, unreachable, nested(other, 10)
