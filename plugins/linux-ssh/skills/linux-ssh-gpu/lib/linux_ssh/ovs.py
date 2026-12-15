"""Open vSwitch (OVS-DOCA on a BlueField DPU): configuration, interfaces and datapath flows.

Formats parsed here, from the Open vSwitch manuals and NVIDIA's OVS-DOCA guide:
- `ovs-vsctl show` (ovs-vsctl(8), "show"): the bridge / port / interface tree, by indentation.
- `ovs-vsctl get Open_vSwitch . other_config` and `ovs-vsctl list Interface` print OVSDB values
  (ovs-vsctl(8) "Database Values"): integers, strings (quoted when they need it), sets `[a, b]`
  and maps `{k=v, k2="v 2"}`; `list` prints one `column : value` line per column and a blank line
  between records.
- `ovs-appctl dpctl/show` (ovs-vswitchd(8), "DATAPATH COMMANDS"): `lookups: hit:N missed:N
  lost:N` and `flows: N` per datapath.
- `ovs-appctl dpctl/dump-flows type=offloaded|non-offloaded` (one flow per line), counted on
  the host with `wc -l` so thousands of flows never cross the SSH connection.
OVS-DOCA turns on hardware offload with other_config:hw-offload=true and other_config:doca-init=true
(NVIDIA DOCA "OVS-DOCA Hardware Offloads").
"""

import re

from . import ssh
from .errors import RwError
from .util import clip, to_int

MAX_MAP_ENTRIES = 100


# --------------------------------------------------------------------------- OVSDB values


def _split_top(text, sep=","):
    """Split on `sep` outside quotes, brackets and braces."""
    parts, depth, quoted, escape, cur = [], 0, False, False, []
    for ch in text:
        if quoted:
            cur.append(ch)
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                quoted = False
            continue
        if ch == '"':
            quoted = True
        elif ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
        elif ch == sep and depth == 0:
            parts.append("".join(cur))
            cur = []
            continue
        cur.append(ch)
    if cur or parts:
        parts.append("".join(cur))
    return [p.strip() for p in parts]


def atom(text):
    """An OVSDB atom: a quoted string unquoted, an integer as int, anything else as text."""
    text = text.strip()
    if len(text) >= 2 and text[0] == '"' and text[-1] == '"':
        body = text[1:-1]
        return re.sub(r"\\(.)", lambda m: {"n": "\n", "t": "\t"}.get(m.group(1), m.group(1)), body)
    if re.fullmatch(r"-?\d+", text):
        return int(text)
    return text


def value(text):
    """An OVSDB value: a map as dict, a set as list ([] is empty), else an atom."""
    text = (text or "").strip()
    if text.startswith("{") and text.endswith("}"):
        out = {}
        for item in _split_top(text[1:-1]):
            if not item:
                continue
            key, _, val = item.partition("=")
            out[str(atom(key))] = atom(val)
            if len(out) >= MAX_MAP_ENTRIES:
                break
        return out
    if text.startswith("[") and text.endswith("]"):
        return [atom(item) for item in _split_top(text[1:-1]) if item]
    return atom(text)


def parse_records(text):
    """The records of `ovs-vsctl list <table>`, each {column: value}."""
    records, current = [], {}
    for line in (text or "").splitlines():
        if not line.strip():
            if current:
                records.append(current)
                current = {}
            continue
        column, sep, rest = line.partition(":")
        if not sep:
            continue
        current[column.strip()] = value(rest)
    if current:
        records.append(current)
    return records


# --------------------------------------------------------------------------- ovs-vsctl show


def parse_show(text):
    """{uuid, bridges: [{name, datapathType, failMode, ports: [{name, tag, interfaces: [{name, type,
    error}]}]}], ovsVersion} from `ovs-vsctl show`."""
    out = {"uuid": None, "bridges": [], "ovsVersion": None}
    bridge = port = iface = None
    for line in (text or "").splitlines():
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(" "))
        body = line.strip()
        if indent == 0:
            out["uuid"] = body
            continue
        key, _, rest = body.partition(" ")
        if body.startswith("ovs_version:"):
            out["ovsVersion"] = atom(body.partition(":")[2])
        elif indent == 4 and key == "Bridge":
            bridge = {"name": atom(rest), "datapathType": None, "failMode": None, "ports": []}
            out["bridges"].append(bridge)
            port = iface = None
        elif indent == 8 and bridge is not None and key == "Port":
            port = {"name": atom(rest), "tag": None, "interfaces": []}
            bridge["ports"].append(port)
            iface = None
        elif indent == 8 and bridge is not None and ":" in body:
            name, _, val = body.partition(":")
            if name == "datapath_type":
                bridge["datapathType"] = atom(val)
            elif name == "fail_mode":
                bridge["failMode"] = atom(val)
        elif indent == 12 and port is not None and key == "Interface":
            iface = {"name": atom(rest), "type": None, "error": None}
            port["interfaces"].append(iface)
        elif indent == 12 and port is not None and body.startswith("tag:"):
            port["tag"] = to_int(body.partition(":")[2])
        elif indent >= 16 and iface is not None and ":" in body:
            name, _, val = body.partition(":")
            if name == "type":
                iface["type"] = atom(val) or "system"
            elif name == "error":
                iface["error"] = clip(atom(val), 300)
    return out


def bridge_of(show):
    """{interface name: bridge name} from a parsed `show`."""
    return {i["name"]: b["name"] for b in show["bridges"] for p in b["ports"] for i in p["interfaces"]}


def _vsctl(ctx, target, *words):
    what = "ovs-vsctl " + " ".join(words)
    return ssh.require(ssh.run(ctx, ssh.quote("ovs-vsctl", *words), target=target, root=True, what=what), what)


# --------------------------------------------------------------------------- tasks


def get_ovs_config(ctx, target):
    """{ovsVersion, hwOffload, docaInit, otherConfig, bridges: [{name, datapathType, failMode,
    ports}]}: the switch-wide settings and the bridge tree."""
    show = parse_show(_vsctl(ctx, target, "show").stdout)
    raw = _vsctl(ctx, target, "get", "Open_vSwitch", ".", "other_config").stdout.strip()
    other = value(raw)
    if not isinstance(other, dict):
        raise RwError("internal", f"other_config is not an OVSDB map: {clip(raw, 200)}")
    other = {str(k): str(v) for k, v in other.items()}
    bridges = [
        {
            "name": b["name"],
            "datapathType": b["datapathType"],
            "failMode": b["failMode"],
            "ports": [p["name"] for p in b["ports"]],
            "interfaceErrors": [
                {"interface": i["name"], "error": i["error"]} for p in b["ports"] for i in p["interfaces"] if i["error"]
            ],
        }
        for b in show["bridges"]
    ]
    return {
        "ovsVersion": show["ovsVersion"],
        "hwOffload": other.get("hw-offload", "false").lower() == "true",
        "docaInit": other.get("doca-init", "false").lower() == "true",
        "otherConfig": other,
        "bridges": bridges,
    }


def _interface(record, bridges, expected_mtu):
    stats = record.get("statistics") if isinstance(record.get("statistics"), dict) else {}
    mtu = record.get("mtu")
    mtu = mtu if isinstance(mtu, int) else None
    req = record.get("mtu_request")
    req = req if isinstance(req, int) else None
    error = record.get("error")
    name = str(record.get("name"))
    return {
        "name": name,
        "bridge": bridges.get(name),
        "type": (record.get("type") or "system") if isinstance(record.get("type"), str) else "system",
        "adminState": record.get("admin_state") if isinstance(record.get("admin_state"), str) else None,
        "linkState": record.get("link_state") if isinstance(record.get("link_state"), str) else None,
        "linkSpeed": record.get("link_speed") if isinstance(record.get("link_speed"), int) else None,
        "mtu": mtu,
        "mtuRequest": req,
        "mtuBelowExpected": None if mtu is None or not expected_mtu else mtu < expected_mtu,
        "error": clip(error, 300) if isinstance(error, str) and error else None,
        "rxPackets": to_int(stats.get("rx_packets")),
        "txPackets": to_int(stats.get("tx_packets")),
        "rxDropped": to_int(stats.get("rx_dropped")),
        "txDropped": to_int(stats.get("tx_dropped")),
        "rxErrors": to_int(stats.get("rx_errors")),
        "txErrors": to_int(stats.get("tx_errors")),
    }


def list_ovs_interfaces(ctx, target, expected_mtu, bridge=""):
    """{interfaces, expectedMtu, belowExpected}: every OVS interface with its bridge, type, MTU,
    requested MTU, link state, error and drop counters."""
    show = parse_show(_vsctl(ctx, target, "show").stdout)
    bridges = bridge_of(show)
    if bridge and bridge not in {b["name"] for b in show["bridges"]}:
        raise RwError("not_found", f"OVS has no bridge named {bridge}")
    records = parse_records(_vsctl(ctx, target, "list", "Interface").stdout)
    items = [_interface(r, bridges, expected_mtu) for r in records if r.get("name") is not None]
    if bridge:
        items = [i for i in items if i["bridge"] == bridge]
    items.sort(key=lambda i: (i["bridge"] or "~", i["name"]))
    return {
        "expectedMtu": expected_mtu,
        "interfaces": items,
        "belowExpected": [i["name"] for i in items if i["mtuBelowExpected"]],
    }


_LOOKUPS = re.compile(r"lookups:\s*hit:(\d+)\s+missed:(\d+)\s+lost:(\d+)")
_FLOWS = re.compile(r"^\s*flows:\s*(\d+)")


def parse_dpctl_show(text):
    """[{datapath, hit, missed, lost, flows}] from `ovs-appctl dpctl/show`."""
    out, current = [], None
    for line in (text or "").splitlines():
        if line and not line[0].isspace() and line.rstrip().endswith(":"):
            current = {"datapath": line.rstrip()[:-1], "hit": None, "missed": None, "lost": None, "flows": None}
            out.append(current)
            continue
        if current is None:
            continue
        m = _LOOKUPS.search(line)
        if m:
            current.update(hit=int(m.group(1)), missed=int(m.group(2)), lost=int(m.group(3)))
        m = _FLOWS.match(line)
        if m:
            current["flows"] = int(m.group(1))
    return out


def _count(ctx, target, kind):
    what = f"ovs-appctl dpctl/dump-flows type={kind} | wc -l"
    command = ssh.pipe(ssh.quote("ovs-appctl", "dpctl/dump-flows", f"type={kind}"), ssh.quote("wc", "-l"))
    res = ssh.run(ctx, command, target=target, root=True, what=what)
    text = res.stdout.strip()
    # the pipeline's status is wc's: a failed dump shows up as stderr and a count of 0
    if res.rc != 0 or not text.isdigit() or (res.stderr.strip() and int(text) == 0):
        raise ssh.failure(res, what) if (res.rc or res.stderr.strip()) else RwError("internal", f"{what} printed {clip(text, 100)!r}")
    return int(text)


def count_datapath_flows(ctx, target):
    """{datapaths, offloaded, nonOffloaded, offloadedShare}: how many datapath flows the hardware
    holds and how many the software datapath handles."""
    show = ssh.require(
        ssh.run(ctx, ssh.quote("ovs-appctl", "dpctl/show"), target=target, root=True, what="ovs-appctl dpctl/show"),
        "ovs-appctl dpctl/show",
    )
    offloaded = _count(ctx, target, "offloaded")
    software = _count(ctx, target, "non-offloaded")
    total = offloaded + software
    return {
        "datapaths": parse_dpctl_show(show.stdout),
        "offloaded": offloaded,
        "nonOffloaded": software,
        "offloadedShare": round(offloaded / total, 4) if total else None,
    }
