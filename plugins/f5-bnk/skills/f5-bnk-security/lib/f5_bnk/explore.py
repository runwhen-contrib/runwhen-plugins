"""The allow-list of read-only TMM debug commands (f5-bnk-explore).

Commands run with `kubectl exec` and no shell, so nothing is interpreted by a shell; the checks below
still refuse shell syntax so the command reads as what it does. Allowed, from the BNK 2.4
troubleshooting pages (spk-tmm-debug, BGP troubleshooting):
- `tmctl [-d blade|-d /var/tmstat/blade|-f <file under /var/tmstat>] [-w N] [-s cols] [-P] <table>`
  in the debug container: reads TMM statistics tables.
- `cmlsh -e "show ..."` in f5-tmm-routing: OcNOS show commands only.
- `configview uuid <id>` | `configview show all` | `configview <type> --name <name>` in debug.
- `bdt_cli [-u] [-s tmmN:PORT] route|arp|check|connection list [filters]` in debug.
Refused: anything else, including bdt_cli connection delete, logLevel, tcpdump, core-tmm and shells.
"""

import re
import shlex

from f5_bnk.errors import RwError
from f5_bnk.tmm import DEBUG_CONTAINER, ROUTING_CONTAINER

_SHELL = re.compile(r"[;&|`$<>\\\n\r]")
_NAME = re.compile(r"^[A-Za-z0-9_./:-]+$")
_TABLE = re.compile(r"^[a-z0-9_]+(/[a-z0-9_]+)*$")
_SHOW = re.compile(r"^show( [A-Za-z0-9_.:/-]+)+$")
_COLS = re.compile(r"^[A-Za-z0-9_.]+(,[A-Za-z0-9_.]+)*$")


def _refuse(why):
    raise RwError("invalid_input", f"command refused: {why}")


def _tmctl(args):
    out, i, table = ["tmctl"], 0, None
    while i < len(args):
        a = args[i]
        if a in ("-d", "-f", "-w", "-s") and i + 1 < len(args):
            v = args[i + 1]
            if a == "-d" and v not in ("blade", "/var/tmstat/blade", "/var/tmstat/blade/"):
                _refuse("tmctl -d takes blade or /var/tmstat/blade")
            if a == "-f" and not (v.startswith("/var/tmstat/") and ".." not in v and _NAME.match(v)):
                _refuse("tmctl -f takes a file under /var/tmstat/")
            if a == "-w" and not v.isdigit():
                _refuse("tmctl -w takes a number")
            if a == "-s" and not _COLS.match(v):
                _refuse("tmctl -s takes comma-separated column names")
            out += [a, v]
            i += 2
            continue
        if re.fullmatch(r"-dblade", a) or re.fullmatch(r"-w\d+", a):
            out.append(a)
        elif a == "-P":
            out.append(a)
        elif a.startswith("-"):
            _refuse(f"tmctl option {a} is not allowed")
        elif table is None and _TABLE.match(a):
            table = a
            out.append(a)
        else:
            _refuse(f"unexpected tmctl argument {a!r}")
        i += 1
    if table is None:
        _refuse("tmctl needs a table name")
    return DEBUG_CONTAINER, out


def _cmlsh(args):
    if len(args) != 2 or args[0] != "-e":
        _refuse('use cmlsh -e "show ..."')
    show = " ".join(args[1].split())
    if not _SHOW.match(show):
        _refuse("cmlsh runs OcNOS show commands only")
    return ROUTING_CONTAINER, ["cmlsh", "-e", show]


def _configview(args):
    if args == ["show", "all"]:
        return DEBUG_CONTAINER, ["configview", "show", "all"]
    if len(args) == 2 and args[0] == "uuid" and _NAME.match(args[1]):
        return DEBUG_CONTAINER, ["configview", "uuid", args[1]]
    if len(args) == 3 and _NAME.match(args[0]) and args[1] == "--name" and _NAME.match(args[2]):
        return DEBUG_CONTAINER, ["configview", *args]
    _refuse("configview takes: uuid <id> | show all | <type> --name <name>")


def _bdt_cli(args):
    out, i = ["bdt_cli"], 0
    while i < len(args) and args[i].startswith("-"):
        if args[i] == "-u":
            out.append("-u")
            i += 1
        elif args[i] == "-s" and i + 1 < len(args) and re.fullmatch(r"tmm\d+:\d+", args[i + 1]):
            out += ["-s", args[i + 1]]
            i += 2
        else:
            _refuse(f"bdt_cli option {args[i]} is not allowed")
    rest = args[i:]
    if rest[:1] in (["route"], ["arp"], ["check"]) and len(rest) == 1:
        return DEBUG_CONTAINER, out + rest
    if rest[:2] == ["connection", "list"] and all(_NAME.match(x) or re.fullmatch(r"\w+=[\w.:/-]+", x) for x in rest[2:]):
        return DEBUG_CONTAINER, out + rest
    _refuse("bdt_cli runs route, arp, check or connection list only")


def check_command(command):
    """(container, argv) for an allowed command line, else RwError invalid_input."""
    if not isinstance(command, str) or not command.strip():
        _refuse("empty command")
    if _SHELL.search(command.replace('"', "").replace("'", "")) and not command.strip().startswith("cmlsh"):
        _refuse("shell syntax is not allowed")
    try:
        parts = shlex.split(command)
    except ValueError as exc:
        _refuse(str(exc))
    tool, args = parts[0], parts[1:]
    if tool == "cmlsh" and any(_SHELL.search(a) for a in args):
        _refuse("shell syntax is not allowed")
    handlers = {"tmctl": _tmctl, "cmlsh": _cmlsh, "configview": _configview, "bdt_cli": _bdt_cli}
    if tool not in handlers:
        _refuse(f"{tool} is not on the allow-list (tmctl, cmlsh, configview, bdt_cli)")
    return handlers[tool](args)
