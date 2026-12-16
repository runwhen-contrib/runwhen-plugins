"""Parsers for TMM debug CLI output: tmctl fixed-width tables and OcNOS `show bgp summary`.

tmctl (F5 BNK 2.4 troubleshooting__spk-tmm-debug, how-tos__traffic-offload, ...verify-monitor):
    name      requests_intercepted requests_passthrough
    --------- -------------------- --------------------
    inference                    2                    0
A header line, a line of dash groups whose spans give the columns, then rows until a blank line or
the next header. One command can print several such blocks (dos_stat). Cells may hold spaces
("DDOS RWL", "L3/4 BDoS"), so cells are cut by the dash spans, never split on whitespace.
"""

import re

from f5_bnk.text import to_number

_DASHES = re.compile(r"^\s*-+(\s+-+)*\s*$")


def _spans(dash_line):
    return [(m.start(), m.end()) for m in re.finditer(r"-+", dash_line)]


def _cells(line, spans):
    """Cell i runs from its dash span's start to the next span's start (the first from column 0,
    the last to the end of the line), so a left-aligned value wider than its dashes is kept."""
    cells = []
    for i, (start, _end) in enumerate(spans):
        lo = 0 if i == 0 else start
        hi = spans[i + 1][0] if i + 1 < len(spans) else len(line)
        cells.append(line[lo:hi].strip())
    return cells


def parse_tmctl(text, max_rows=500):
    """[{columns, rows, omitted}] for every table block in tmctl output."""
    lines = (text or "").splitlines()
    tables = []
    i = 0
    while i < len(lines):
        if i + 1 < len(lines) and _DASHES.match(lines[i + 1]) and lines[i].strip():
            spans = _spans(lines[i + 1])
            header = _cells(lines[i], spans)
            rows, omitted = [], 0
            j = i + 2
            while j < len(lines) and lines[j].strip():
                if j + 1 < len(lines) and _DASHES.match(lines[j + 1]):
                    break  # the next block's header
                cells = _cells(lines[j], spans)
                if len(rows) < max_rows:
                    rows.append({h: to_number(c) for h, c in zip(header, cells)})
                else:
                    omitted += 1
                j += 1
            tables.append({"columns": header, "rows": rows, "omitted": omitted})
            i = j
            continue
        i += 1
    return tables


_SUMMARY_ID = re.compile(r"BGP router identifier (\S+?),\s*local AS number (\d+)", re.I)
_TOTAL_NB = re.compile(r"Total number of neighbors\s+(\d+)", re.I)
_TOTAL_EST = re.compile(r"Total number of Established sessions\s+(\d+)", re.I)
_VRF = re.compile(r"^\s*(?:VRF|BGP VRF)\s+(\S+)", re.I)
_NEIGHBOR = re.compile(r"^(?P<nb>\S+)\s+(?P<v>[46])\s+(?P<as>\d+)\s+(?P<rcv>\d+)\s+(?P<sen>\d+)\s+"
                       r"(?P<tbl>\d+)\s+(?P<inq>\d+)\s+(?P<outq>\d+)\s+(?P<updown>\S+)\s+(?P<rest>.*)$")
_ADDR_IN_PARENS = re.compile(r"^(?P<name>[^()]+)\((?P<addr>[^)]+)\)$")


def parse_bgp_summary(text):
    """OcNOS `show bgp summary`: router id, local AS, neighbors with state, totals."""
    out = {"routerId": None, "localAs": None, "vrf": None, "neighbors": [],
           "totalNeighbors": None, "establishedSessions": None}
    for line in (text or "").splitlines():
        m = _SUMMARY_ID.search(line)
        if m:
            out["routerId"], out["localAs"] = m.group(1), int(m.group(2))
            continue
        m = _TOTAL_NB.search(line)
        if m:
            out["totalNeighbors"] = int(m.group(1))
            continue
        m = _TOTAL_EST.search(line)
        if m:
            out["establishedSessions"] = int(m.group(1))
            continue
        m = _VRF.match(line)
        if m and out["vrf"] is None:
            out["vrf"] = m.group(1).rstrip(",:")
            continue
        m = _NEIGHBOR.match(line.strip())
        if not m:
            continue
        rest = m.group("rest").split()
        state, prefixes, desc = None, None, None
        if rest and rest[0].isdigit():
            state, prefixes, desc = "Established", int(rest[0]), " ".join(rest[1:]) or None
        elif rest:
            state = rest[0]
            tail = rest[1:]
            if tail and tail[0].startswith("(") and tail[0].endswith(")"):  # Idle (Admin)
                state = f"{state} {tail[0]}"
                tail = tail[1:]
            desc = " ".join(tail) or None
        nb = m.group("nb")
        pm = _ADDR_IN_PARENS.match(nb)
        out["neighbors"].append(
            {
                "neighbor": nb,
                "interface": pm.group("name") if pm else None,
                "address": pm.group("addr") if pm else nb,
                "version": int(m.group("v")),
                "remoteAs": int(m.group("as")),
                "msgRcvd": int(m.group("rcv")),
                "msgSent": int(m.group("sen")),
                "inQ": int(m.group("inq")),
                "outQ": int(m.group("outq")),
                "upDown": m.group("updown"),
                "state": state,
                "established": state == "Established",
                "prefixesReceived": prefixes,
                "description": desc,
            }
        )
    return out
