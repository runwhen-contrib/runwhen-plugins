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
- `mlxlink -d <ca> -p <port> -c -m [-e]` (NVIDIA MFT "mlxlink Utility"): sections of `Key : value`
  lines under a title and a dashed underline: Operational Info (state, speed, width, FEC),
  Troubleshooting Info (status opcode and the tool's recommendation), Physical Counters and BER
  Info (effective and raw physical BER, raw errors per lane, link down and error recovery
  counters, symbol errors), Module Info (cable identity, temperature, per-lane RX/TX power and bias,
  each followed by its `[min..max]` range) and, with -e, EYE Opening Info per lane. mlxlink prints
  a BER as `<mantissa>E<exponent>`; `15E-255` is its notation for no errors.
- `ibdiagnet -o <dir> -P <counter>=<limit> ... [--get_cable_info]` (NVIDIA "ibdiagnet User Manual"):
  one block per stage after a dashed line (Discovery, Lids Check, Links Check, Subnet Manager,
  Port Counters, ...), with `-I-`, `-W-` and `-E-` lines (an -E-/-W- line's indented continuation
  lines belong to it), then `Summary`: one `-I- <stage> <warnings> <errors> [comment]` row per stage.
  Port counter findings name the port (`-E- lid=0x0015 dev=4129 <node> mlx5_3/U1/P1`) and
  `<counter> : <value> (threshold=<limit>)`.
"""

import re

from . import ssh
from .errors import RwError
from .util import bounded, clip, to_int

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


# --------------------------------------------------------------------------- mlxlink

PHY_THRESHOLD_DEFAULTS = {
    "max_effective_ber": 1e-12,
    "max_raw_ber": 1e-8,
    "min_rx_power_dbm": -5.0,
}
_BER = re.compile(r"^\s*(\d+(?:\.\d+)?)E([+-]?\d+)\s*$", re.I)
_RANGE = re.compile(r"\s*\[[^\]]*\]\s*$")


def parse_sections(text):
    """{title: {key: value}} from mlxlink's titled, dash-underlined `Key : value` sections."""
    sections, title, prev = {}, None, None
    for line in (text or "").splitlines():
        stripped = line.strip()
        if stripped and set(stripped) == {"-"} and prev:
            title = prev
            sections[title] = {}
            prev = None
            continue
        if title is not None and " : " in line:
            key, _, val = line.partition(" : ")
            sections[title][key.strip()] = val.strip()
        prev = stripped or None
    return sections


def ber(text):
    """A BER from mlxlink's `4E-9` notation; 0.0 for `15E-255` (no errors); None when absent."""
    m = _BER.match(str(text or ""))
    if not m:
        return None
    exponent = int(m.group(2))
    return 0.0 if exponent <= -200 else float(f"{m.group(1)}e{exponent}")


def lanes(text, cast=float):
    """Per-lane values from `0.700,0.660,-6.562,0.570 [-9.9..4]`."""
    body = _RANGE.sub("", str(text or "")).strip()
    if not body or body.upper() == "N/A":
        return []
    out = []
    for part in body.split(","):
        try:
            out.append(cast(part.strip()))
        except ValueError:
            out.append(None)
    return out


def _first_number(text):
    m = re.match(r"^\s*(-?\d+(?:\.\d+)?)", str(text or ""))
    return float(m.group(1)) if m else None


def link_phy(sections):
    """The PHY facts this plugin reads from parsed mlxlink sections."""
    op = sections.get("Operational Info", {})
    tr = sections.get("Troubleshooting Info", {})
    pc = sections.get("Physical Counters and BER Info", {})
    mod = sections.get("Module Info", {})
    eye = next((v for k, v in sections.items() if k.startswith("EYE Opening Info")), {})
    out = {
        "state": op.get("State"),
        "physicalState": op.get("Physical state"),
        "speed": op.get("Speed"),
        "width": op.get("Width"),
        "fec": op.get("FEC"),
        "statusOpcode": to_int(tr.get("Status Opcode")),
        "groupOpcode": tr.get("Group Opcode"),
        "recommendation": tr.get("Recommendation"),
        "counters": None,
        "module": None,
        "eye": None,
    }
    if pc:
        out["counters"] = {
            "timeSinceLastClearMin": _first_number(pc.get("Time Since Last Clear [Min]")),
            "effectivePhysicalErrors": to_int(pc.get("Effective Physical Errors")),
            "effectivePhysicalBer": ber(pc.get("Effective Physical BER")),
            "rawPhysicalErrorsPerLane": lanes(pc.get("Raw Physical Errors Per Lane"), int),
            "rawPhysicalBer": ber(pc.get("Raw Physical BER")),
            "linkDownCounter": to_int(pc.get("Link Down Counter")),
            "linkErrorRecoveryCounter": to_int(pc.get("Link Error Recovery Counter")),
            "symbolErrors": to_int(pc.get("Symbol Errors")),
            "symbolBer": ber(pc.get("Symbol BER")),
        }
    if mod:
        out["module"] = {
            "identifier": mod.get("Identifier"),
            "compliance": mod.get("Compliance"),
            "cableType": mod.get("Cable Type"),
            "vendorName": mod.get("Vendor Name"),
            "vendorPartNumber": mod.get("Vendor Part Number"),
            "vendorSerialNumber": mod.get("Vendor Serial Number"),
            "fwVersion": mod.get("FW Version"),
            "temperatureC": _first_number(mod.get("Temperature [C]")),
            "rxPowerDbm": lanes(mod.get("Rx Power Current [dBm]")),
            "txPowerDbm": lanes(mod.get("Tx Power Current [dBm]")),
            "biasCurrentMa": lanes(mod.get("Bias Current [mA]")),
        }
    if eye:
        out["eye"] = {
            "physicalGrade": lanes(eye.get("Physical Grade"), int),
            "heightMv": lanes(eye.get("Height Eye Opening [mV]"), int),
            "phasePsec": lanes(eye.get("Phase Eye Opening [psec]"), int),
        }
    return out


def phy_flags(phy, thresholds):
    """(aboveMax names, low-RX-power lane indexes) for one port's PHY facts."""
    above, low = [], []
    c = phy.get("counters") or {}
    checks = (
        ("effectivePhysicalBer", "max_effective_ber"),
        ("rawPhysicalBer", "max_raw_ber"),
        ("symbolErrors", "max_symbol_errors"),
        ("linkDownCounter", "max_link_downed"),
        ("linkErrorRecoveryCounter", "max_link_error_recovery"),
    )
    for key, setting in checks:
        value = c.get(key)
        if value is not None and value > thresholds[setting]:
            above.append(key)
    for i, power in enumerate((phy.get("module") or {}).get("rxPowerDbm") or []):
        if power is not None and power < thresholds["min_rx_power_dbm"]:
            low.append(i)
    return above, low


def mlxlink_command(ca, port, eye):
    return ssh.quote("mlxlink", "-d", ca, "-p", str(port), "-c", "-m", *(["-e"] if eye else []))


def get_ib_port_phy(ctx, target, ca, eye, thresholds):
    """{thresholds, ports: [{ca, port, ...PHY facts, aboveMax, lowRxPowerLanes}], aboveMax, lowRxPower}:
    mlxlink's view of every InfiniBand port (or one HCA's)."""
    ports = [p for p in ibstat(ctx, target, ca) if (p["linkLayer"] or "").lower() == "infiniband"]
    if not ports:
        raise RwError("not_found", "this host has no InfiniBand port" + (f" on {ca}" if ca else ""))
    out, failed, last = [], 0, None
    for p in ports:
        what = f"mlxlink -d {p['ca']} -p {p['port']}"
        res = ssh.run(ctx, mlxlink_command(p["ca"], p["port"], eye), target=target, root=True, what=what)
        sections = parse_sections(res.stdout)
        entry = {"ca": p["ca"], "port": p["port"]}
        if res.rc != 0 or "Operational Info" not in sections:
            err = ssh.failure(res, what)
            ctx.error(err.code, err.message, scope=f"{p['ca']}/{p['port']}")
            failed, last = failed + 1, err
            entry.update(state=p["state"], physicalState=p["physicalState"], counters=None, module=None, eye=None,
                         aboveMax=[], lowRxPowerLanes=[])
            out.append(entry)
            continue
        entry.update(link_phy(sections))
        entry["aboveMax"], entry["lowRxPowerLanes"] = phy_flags(entry, thresholds)
        out.append(entry)
    if failed == len(ports):
        raise RwError(last.code, f"mlxlink failed on all {failed} InfiniBand ports; the last: {last.message}")
    shown = {_camel(k): thresholds[k] for k in ("max_effective_ber", "max_raw_ber", "min_rx_power_dbm",
                                                 "max_symbol_errors", "max_link_downed", "max_link_error_recovery")}
    return {
        "thresholds": shown,
        "ports": out,
        "aboveMax": [f"{e['ca']}/{e['port']}" for e in out if e["aboveMax"]],
        "lowRxPower": [f"{e['ca']}/{e['port']}" for e in out if e["lowRxPowerLanes"]],
    }


# --------------------------------------------------------------------------- ibdiagnet

TMP_TEMPLATE = "/tmp/runwhen-ibdiagnet.XXXXXXXXXX"
_TMP = re.compile(r"^/tmp/runwhen-ibdiagnet\.[A-Za-z0-9]{6,}$")
PM_LIMITS = (
    ("symbol_error_counter", "max_symbol_errors"),
    ("link_error_recovery_counter", "max_link_error_recovery"),
    ("link_downed_counter", "max_link_downed"),
    ("port_rcv_errors", "max_rcv_errors"),
)
_SUMMARY_ROW = re.compile(r"^-I-\s+(.+?)\s+(\d+)\s+(\d+)\s*(.*)$")
_DISCOVERED = re.compile(r"Discovering \.\.\. (\d+) nodes \((\d+) Switches & (\d+) CA-s\) discovered")
_SM = re.compile(r"master SM: lid=(0x[0-9a-fA-F]+) ([^,]+?)(?:, priority (\d+))?\)")
_LOCAL = re.compile(r"Using port (\d+) as the local port(?: \(GUID (0x[0-9a-fA-F]+)(?:, ([^)]*))?\))?")
_PORT_HEAD = re.compile(r"^lid=(0x[0-9a-fA-F]+) dev=(\d+) (.+)$")
_COUNTER_LINE = re.compile(r"^(\w+)\s*:\s*(\d+)\s*\(threshold=(\d+)\)")
_BER_WARN = re.compile(r"Effective BER = ([0-9.]+E[+-]?\d+), Raw BER = ([0-9.]+E[+-]?\d+)")
_LOG = re.compile(r"detailed errors/warnings in: (\S+)")


def ibdiagnet_command(path, thresholds, cable_info):
    words = ["ibdiagnet", "-o", path]
    for name, setting in PM_LIMITS:
        words += ["-P", f"{name}={int(thresholds[setting])}"]
    if cable_info:
        words.append("--get_cable_info")
    return ssh.quote(*words)


def _issue(stage, severity, lines):
    head = lines[0]
    issue = {"stage": stage, "severity": severity, "node": None, "lid": None, "check": None, "counter": None,
             "value": None, "threshold": None, "effectiveBer": None, "rawBer": None, "message": clip(" ".join(lines), 500)}
    m = _PORT_HEAD.match(head)
    if m:
        issue["lid"] = int(m.group(1), 16)
        issue["node"] = m.group(3).strip()
    elif " - " in head:
        issue["node"] = head.split(" - ", 1)[0].strip()
    for line in lines[1:]:
        text = line.strip()
        if text.startswith("Performance Monitor counter"):
            issue["check"] = text.partition(":")[2].strip() or None
            continue
        c = _COUNTER_LINE.match(text)
        if c:
            issue.update(counter=c.group(1), value=int(c.group(2)), threshold=int(c.group(3)))
    b = _BER_WARN.search(head)
    if b:
        issue.update(effectiveBer=ber(b.group(1)), rawBer=ber(b.group(2)))
    return issue


def parse_ibdiagnet(text):
    """{localPort, nodes, masterSm, stages, issues, logFile} from ibdiagnet's standard output."""
    out = {"localPort": None, "nodes": None, "masterSm": None, "stages": [], "issues": [], "logFile": None}
    stage, current, in_summary, after_rule = None, None, False, False
    for raw in (text or "").splitlines():
        line = raw.rstrip()
        if line.startswith("-----") and set(line) == {"-"}:
            after_rule, current = True, None
            continue
        if after_rule:
            after_rule = False
            stage = line.strip()
            in_summary = stage == "Summary"
            continue
        if in_summary:
            m = _SUMMARY_ROW.match(line)
            if m and m.group(1).strip() != "Stage":
                out["stages"].append({"name": m.group(1).strip(), "warnings": int(m.group(2)),
                                      "errors": int(m.group(3)), "comment": m.group(4).strip() or None})
            m = _LOG.search(line)
            if m:
                out["logFile"] = m.group(1)
            continue
        m = _LOCAL.search(line)
        if m and out["localPort"] is None:
            out["localPort"] = {"port": int(m.group(1)), "guid": m.group(2), "node": (m.group(3) or None)}
        m = _DISCOVERED.search(line)
        if m:
            out["nodes"] = {"total": int(m.group(1)), "switches": int(m.group(2)), "cas": int(m.group(3))}
        m = _SM.search(line)
        if m:
            out["masterSm"] = {"lid": int(m.group(1), 16), "node": m.group(2).strip(),
                               "priority": int(m.group(3)) if m.group(3) else None}
        if line.startswith(("-E- ", "-W- ")):
            body = line[4:].strip()
            if re.search(r"finished with (?:errors|warnings)$", body):
                current = None
                continue
            current = [body]
            out["issues"].append((stage, "error" if line.startswith("-E-") else "warning", current))
            continue
        if current is not None and raw[:1] in (" ", "\t") and line.strip():
            current.append(line.strip())
            continue
        current = None
    out["issues"] = [_issue(s, sev, lines) for s, sev, lines in out["issues"]]
    return out


def run_ibdiagnet(ctx, target, enabled, cable_info, thresholds, timeout_seconds, max_items):
    """{outputDir, removed, exitCode, localPort, nodes, masterSm, stages, totals, issues}: one ibdiagnet
    sweep of the fabric from this host, its report written to a private temporary directory that is
    removed afterwards."""
    if not enabled:
        raise RwError(
            "invalid_input",
            "ibdiagnet sweeps the whole fabric and is off for this workspace: an admin turns on the "
            "linux-ssh-infiniband setting fabricSweep",
        )
    made = ssh.require(ssh.run(ctx, ssh.quote("mktemp", "-d", TMP_TEMPLATE), target=target, what="mktemp -d"),
                       "mktemp -d")
    path = made.stdout.strip()
    if not _TMP.match(path):
        raise RwError("internal", f"mktemp printed {clip(path, 120)!r}, not a /tmp/runwhen-ibdiagnet.* directory")
    removed = False
    try:
        res = ssh.run(ctx, ibdiagnet_command(path, thresholds, cable_info), target=target, root=True,
                      what="ibdiagnet", command_timeout=timeout_seconds)
    finally:
        try:
            rm = ssh.run(ctx, ssh.quote("rm", "-rf", "--", path), target=target, what="rm -rf <ibdiagnet output>")
            removed = rm.rc == 0
            if not removed:
                err = ssh.failure(rm, f"rm -rf {path}")
                ctx.error(err.code, f"ibdiagnet's report was left on the host in {path}: {err.message}", scope="cleanup")
        except RwError as exc:
            ctx.error(exc.code, f"ibdiagnet's report may be left on the host in {path}: {exc.message}", scope="cleanup")
    report = parse_ibdiagnet(res.stdout)
    if not report["stages"]:
        raise ssh.failure(res, "ibdiagnet") if res.rc else RwError("internal", "ibdiagnet printed no summary")
    issues = report.pop("issues")
    report.pop("logFile")
    return {
        "outputDir": path,
        "removed": removed,
        "exitCode": res.rc,
        **report,
        "totals": {"warnings": sum(s["warnings"] for s in report["stages"]),
                   "errors": sum(s["errors"] for s in report["stages"])},
        "issues": bounded(issues, max_items),
    }
