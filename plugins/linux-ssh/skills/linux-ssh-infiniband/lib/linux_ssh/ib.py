"""InfiniBand ports on a GPU server: ibstat and perfquery (rdma-core infiniband-diags).

Formats parsed here:
- `ibstat` (ibstat(8)): one `CA '<name>'` block per HCA with `CA type`, `Firmware version`,
  `Node GUID`, and one `Port <n>:` block per port with `State`, `Physical state`, `Rate`,
  `Base lid`, `SM lid`, `Port GUID` and `Link layer`.
- `perfquery -C <ca> -P <port>` (perfquery(8)): the port's PortCounters, one
  `<Counter>:....<value>` line each, after a `# Port counters: Lid <lid> port <n>` header. The
  error counters are those of the IBA PortCounters attribute; their widths (SymbolErrorCounter 16
  bits, LinkDownedCounter and LinkErrorRecoveryCounter 8 bits, ...) make them saturate rather
  than wrap, so a counter at its maximum is reported as saturated. They count since the last
  reset (`perfquery -R`, which this plugin never runs).
"""

import re

from . import ssh
from .errors import RwError
from .util import to_int

# counter -> (width in bits, threshold setting name or None when it is not an error counter)
COUNTERS = {
    "SymbolErrorCounter": (16, "max_symbol_errors"),
    "LinkErrorRecoveryCounter": (8, "max_link_error_recovery"),
    "LinkDownedCounter": (8, "max_link_downed"),
    "PortRcvErrors": (16, "max_rcv_errors"),
    "PortRcvRemotePhysicalErrors": (16, "max_other_errors"),
    "PortRcvSwitchRelayErrors": (16, "max_other_errors"),
    "PortXmitDiscards": (16, "max_other_errors"),
    "PortXmitConstraintErrors": (8, "max_other_errors"),
    "PortRcvConstraintErrors": (8, "max_other_errors"),
    "LocalLinkIntegrityErrors": (4, "max_other_errors"),
    "ExcessiveBufferOverrunErrors": (4, "max_other_errors"),
    "VL15Dropped": (16, None),
    "PortXmitData": (32, None),
    "PortRcvData": (32, None),
    "PortXmitPkts": (32, None),
    "PortRcvPkts": (32, None),
    "PortXmitWait": (32, None),
}
THRESHOLD_DEFAULTS = {
    "max_symbol_errors": 10,
    "max_link_error_recovery": 0,
    "max_link_downed": 0,
    "max_rcv_errors": 10,
    "max_other_errors": 0,
}
_CA = re.compile(r"^CA '([^']+)'")
_PORT = re.compile(r"^Port (\d+):")
_HEADER = re.compile(r"#\s*Port (?:extended )?counters:\s*Lid (\d+) port (\d+)", re.I)
_COUNTER = re.compile(r"^([A-Za-z0-9]+):\.*\s*(\S+)\s*$")


def _camel(name):
    return re.sub(r"_([a-z])", lambda m: m.group(1).upper(), name)


def parse_ibstat(text):
    """[{ca, caType, firmware, nodeGuid, port, state, physicalState, rateGbps, baseLid, smLid,
    portGuid, linkLayer}] from `ibstat`, one entry per port."""
    ports, ca, port = [], None, None
    for line in (text or "").splitlines():
        body = line.strip()
        if not body:
            continue
        m = _CA.match(body)
        if m:
            ca = {"ca": m.group(1), "caType": None, "firmware": None, "nodeGuid": None}
            port = None
            continue
        m = _PORT.match(body)
        if m and ca is not None:
            port = {**ca, "port": int(m.group(1)), "state": None, "physicalState": None, "rateGbps": None,
                    "baseLid": None, "smLid": None, "portGuid": None, "linkLayer": None}
            ports.append(port)
            continue
        key, sep, val = body.partition(":")
        if not sep or ca is None:
            continue
        key, val = key.strip().lower(), val.strip()
        if port is None:
            if key == "ca type":
                ca["caType"] = val
            elif key == "firmware version":
                ca["firmware"] = val
            elif key == "node guid":
                ca["nodeGuid"] = val
            continue
        if key == "state":
            port["state"] = val
        elif key == "physical state":
            port["physicalState"] = val
        elif key == "rate":
            port["rateGbps"] = to_int(val.split()[0]) if val else None
        elif key == "base lid":
            port["baseLid"] = to_int(val)
        elif key == "sm lid":
            port["smLid"] = to_int(val)
        elif key == "port guid":
            port["portGuid"] = val
        elif key == "link layer":
            port["linkLayer"] = val
    return ports


def parse_perfquery(text):
    """({counter: int}, lid or None) from `perfquery` output."""
    counters, lid = {}, None
    for line in (text or "").splitlines():
        m = _HEADER.search(line)
        if m:
            lid = int(m.group(1))
            continue
        m = _COUNTER.match(line.strip())
        if m and m.group(1) in COUNTERS:
            counters[m.group(1)] = to_int(m.group(2))
    return counters, lid


def ibstat(ctx, target, ca=""):
    what = "ibstat" + (f" {ca}" if ca else "")
    words = ["ibstat", ca] if ca else ["ibstat"]
    res = ssh.run(ctx, ssh.quote(*words), target=target, what=what)
    if res.rc != 0:
        err = ssh.failure(res, what)
        if ca and err.code in ("not_found", "internal"):
            raise RwError("not_found", f"this host has no InfiniBand device {ca}")
        raise err
    return parse_ibstat(res.stdout)


def list_ib_ports(ctx, target, ca, expected_rate):
    """{ports, notActive, rateBelowExpected}: every HCA port's state, rate, LIDs and link layer."""
    ports = ibstat(ctx, target, ca)
    for p in ports:
        p["active"] = (p["state"] or "").lower() == "active" and (p["physicalState"] or "").lower() == "linkup"
        rate = p["rateGbps"]
        p["rateBelowExpected"] = None if not expected_rate or rate is None or not p["active"] else rate < expected_rate
    ib = [p for p in ports if (p["linkLayer"] or "").lower() == "infiniband"]
    return {
        "expectedRateGbps": expected_rate,
        "ports": ports,
        "infinibandPorts": len(ib),
        "notActive": [f"{p['ca']}/{p['port']}" for p in ib if not p["active"]],
        "rateBelowExpected": [f"{p['ca']}/{p['port']}" for p in ib if p["rateBelowExpected"]],
    }


def counter_flags(counters, thresholds):
    """(aboveMax, saturated): the error counters above their threshold, and those at their width's maximum."""
    above, saturated = [], []
    for name, count in counters.items():
        if count is None:
            continue
        width, setting = COUNTERS[name]
        if setting is not None and count > thresholds[setting]:
            above.append(name)
        if width < 32 and count >= (1 << width) - 1:
            saturated.append(name)
    return above, saturated


def get_ib_port_counters(ctx, target, ca, thresholds):
    """{ports: [{ca, port, state, physicalState, lid, counters, aboveMax, saturated}], aboveMax}:
    the PortCounters of every InfiniBand port (or one HCA's), with the error counters above
    their thresholds."""
    ports = [p for p in ibstat(ctx, target, ca) if (p["linkLayer"] or "").lower() == "infiniband"]
    if not ports:
        raise RwError("not_found", "this host has no InfiniBand port" + (f" on {ca}" if ca else ""))
    out, failed, last = [], 0, None
    for p in ports:
        what = f"perfquery -C {p['ca']} -P {p['port']}"
        entry = {"ca": p["ca"], "port": p["port"], "state": p["state"], "physicalState": p["physicalState"],
                 "lid": p["baseLid"], "counters": None, "aboveMax": [], "saturated": []}
        res = ssh.run(ctx, ssh.quote("perfquery", "-C", p["ca"], "-P", str(p["port"])), target=target, root=True,
                      what=what)
        counters, lid = parse_perfquery(res.stdout)
        if res.rc != 0 or not counters:
            err = ssh.failure(res, what)
            ctx.error(err.code, err.message, scope=f"{p['ca']}/{p['port']}")
            failed, last = failed + 1, err
        else:
            entry["counters"] = counters
            entry["lid"] = lid if lid is not None else entry["lid"]
            entry["aboveMax"], entry["saturated"] = counter_flags(counters, thresholds)
        out.append(entry)
    if failed == len(ports):
        raise RwError(last.code, f"perfquery failed on all {failed} InfiniBand ports; the last: {last.message}")
    return {
        "thresholds": {_camel(k): thresholds[k] for k in THRESHOLD_DEFAULTS},
        "ports": out,
        "aboveMax": [f"{e['ca']}/{e['port']}" for e in out if e["aboveMax"]],
    }
