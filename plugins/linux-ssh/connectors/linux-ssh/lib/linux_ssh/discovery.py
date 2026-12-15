"""discover: the connection's hosts, as an rw.discovery.v1 sync.

Every host the connection lists (its `hosts` input) is one `host` resource directly under the
connection, named by the name the connection gives it (`alias=` in the hosts input, else the
host as written there): stable, one path segment, and the name tasks pass back to reach it.
Per host, three read-only commands:

    uname -n -r -m          hostname, kernel release, machine (x86_64, aarch64)
    cat /etc/os-release     the distribution (os-release(5): ID, VERSION_ID, PRETTY_NAME)
    nvidia-smi -L           the GPUs (`GPU <i>: <model> (UUID: ...)`), when nvidia-smi is installed

The role is `dpu` for a BlueField kernel (Ubuntu's BFB images run `<version>-bluefield`), else
`gpu-server` when nvidia-smi lists GPUs, else `server`. A host that does not answer is left out
of the sync and its partition is not marked complete, so the platform keeps what it knew.
"""

import re
import time

from . import ssh
from .errors import RwError
from .util import clip

SOURCE = "linux-ssh/discover"
TYPE = "host"
BATCH = 500
_GPU_LINE = re.compile(r"^GPU (\d+): (.+?) \(UUID: (GPU-[0-9A-Fa-f-]+)\)")
_LOST_LINE = re.compile(r"^Unable to determine the device handle for", re.I)


def connection_path(resource):
    resource = resource or {}
    if resource.get("type") != f"{ssh.PLATFORM}/connection" or not resource.get("path"):
        raise RwError("invalid_input", f"discover runs on a {ssh.PLATFORM}/connection, got {resource.get('type')!r}")
    return str(resource["path"])


def parse_os_release(text):
    """{id, versionId, prettyName} from /etc/os-release (shell-style KEY=value lines)."""
    values = {}
    for line in (text or "").splitlines():
        key, sep, val = line.strip().partition("=")
        if not sep or not re.fullmatch(r"[A-Z_][A-Z0-9_]*", key):
            continue
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
            val = val[1:-1]
        values[key] = val
    if not values:
        return None
    return {"id": values.get("ID"), "versionId": values.get("VERSION_ID"), "prettyName": values.get("PRETTY_NAME")}


def parse_uname(text):
    """(hostname, kernel, arch) from `uname -n -r -m`."""
    words = (text or "").split()
    if len(words) != 3:
        raise RwError("internal", f"uname -n -r -m printed {clip(text, 200)!r}")
    return tuple(words)


def parse_gpu_list(text):
    """(GPU count, model) from `nvidia-smi -L`; a GPU nvidia-smi cannot open still counts."""
    count, model = 0, None
    for line in (text or "").splitlines():
        m = _GPU_LINE.match(line.strip())
        if m:
            count += 1
            model = model or m.group(2)
        elif _LOST_LINE.match(line.strip()):
            count += 1
    return count, model


def role_of(kernel, gpu_count):
    if kernel and kernel.endswith("-bluefield"):
        return "dpu"
    if gpu_count:
        return "gpu-server"
    return "server"


def host_document(ctx, name):
    """The stored document for one host; RwError when the host does not answer."""
    res = ssh.require(ssh.run(ctx, ssh.quote("uname", "-n", "-r", "-m"), target=name, what=f"uname on {name}"),
                      f"uname on {name}")
    hostname, kernel, arch = parse_uname(res.stdout)
    missing = []
    osr = ssh.run(ctx, ssh.quote("cat", "/etc/os-release"), target=name, what=f"cat /etc/os-release on {name}")
    os_info = parse_os_release(osr.stdout) if osr.rc == 0 else None
    if os_info is None:
        missing.append("os-release")
    gl = ssh.run(ctx, ssh.quote("nvidia-smi", "-L"), target=name, what=f"nvidia-smi -L on {name}")
    gpu_count, gpu_model = parse_gpu_list(gl.stdout) if gl.rc in (0, 15) else (0, None)
    if gl.rc not in (0, 15, 127) and not gpu_count:
        missing.append("nvidia-smi")
    return {
        "name": name,
        "hostname": hostname,
        "kernel": kernel,
        "arch": arch,
        "os": os_info or {"id": None, "versionId": None, "prettyName": None},
        "role": role_of(kernel, gpu_count),
        "gpuCount": gpu_count,
        "gpuModel": gpu_model,
        "missing": missing,
    }


def discover(ctx):
    """(outputs, sync document)."""
    started = time.monotonic()
    path = connection_path(ctx.resource)
    names = ssh.hosts(ctx)
    items, listing, errors = [], [], []
    for name in names:
        try:
            doc = host_document(ctx, name)
        except RwError as exc:
            message = f"{name}: {exc.message}"
            errors.append({"code": exc.code, "message": clip(message, 1000), "scope": name})
            ctx.error(exc.code, message, scope=name)
            continue
        items.append(
            {
                "identity": {"platform": ssh.PLATFORM, "chain": [{"type": TYPE, "name": name}]},
                "displayName": (doc["hostname"] or name)[:255],
                "labels": {"role": doc["role"]},
                "document": doc,
            }
        )
        listing.append({"name": name, "hostname": doc["hostname"], "role": doc["role"], "os": doc["os"]["prettyName"],
                        "kernel": doc["kernel"], "arch": doc["arch"], "gpuCount": doc["gpuCount"]})
    if not items:
        first = errors[0]
        raise RwError(first["code"], f"no host of the connection answered; {first['message']}")
    complete = not errors
    partition = {"type": TYPE, "parentPath": path, "status": "complete" if complete else "failed", "count": len(items)}
    if not complete:
        partition["reason"] = f"{len(errors)} of {len(names)} hosts did not answer, so nothing is swept"
    summary = {
        "counts": {TYPE: len(items)},
        "partitions": {"complete": int(complete), "failed": int(not complete), "forbidden": 0, "excluded": 0},
        "durationMs": int((time.monotonic() - started) * 1000),
    }
    if errors:
        summary["errors"] = errors
    sync = {
        "apiVersion": "rw.discovery.v1",
        "open": {"source": SOURCE, "scopePath": path, "mode": "full"},
        "batches": [{"seq": i // BATCH + 1, "items": items[i: i + BATCH]} for i in range(0, len(items), BATCH)],
        "commit": {"partitions": [partition], "summary": summary},
    }
    return {"summary": summary, "hosts": listing}, sync
