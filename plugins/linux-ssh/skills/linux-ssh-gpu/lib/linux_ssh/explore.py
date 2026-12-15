"""run-command: one allow-listed, read-only command on a host, for exploration and as a fallback.

The command line is split like a POSIX shell would (shlex), checked word by word against the
allow-list below, and sent with every word quoted, so the remote shell runs exactly that one
program: no pipes, redirection, command substitution, globbing, variables or a second command.
Each program has the flags, subcommands and arguments it may take; anything that writes,
loops forever or follows (tail -f, journalctl -f, nvidia-smi -l, dmesg -w), resets counters
(perfquery -R, mlxlink --pc) or changes state (mlxlink -a, --speeds or --fec, ovs-vsctl set,
ip link set, ethtool -s, sysctl -w, dcgmi health -s, dcgmi diag above level 1, systemctl restart)
is refused. Files are read only under
/proc, /sys, /var/log and a few /etc files, and never a path that looks like a secret (shadow,
sudoers, SSH keys, *.pem, *.key, /proc/<pid>/environ or cmdline, home directories). Programs
that print the environment (env, printenv, set) are not on the list, and neither is BSD-style
`ps e`. ibdiagnet is not on the list: it writes report files on the host and sweeps the whole fabric,
which the infiniband skill's run-ibdiagnet does in a private directory when an admin allows it.
"""

import posixpath
import re
import shlex

from . import ssh
from .errors import RwError

MAX_WORDS = 64
MAX_WORD = 256
MAX_LINE = 2048
FORBIDDEN = set(";|&$<>`\\\n\r\x00")
GLOB = set("*?")
SAFE = re.compile(r"^[A-Za-z0-9._:/@%+=,^-]{1,256}$")
SAFE_TEXT = re.compile(r"^[^\x00-\x1f]{1,256}$")

READ_PREFIXES = (
    "/proc/", "/sys/", "/var/log/",
    "/etc/os-release", "/etc/lsb-release", "/etc/hostname", "/etc/hosts", "/etc/resolv.conf",
    "/etc/mlnx-release", "/etc/machine-id", "/etc/fstab", "/etc/sysctl.conf", "/etc/sysctl.d/",
    "/etc/modprobe.d/", "/etc/modules-load.d/", "/etc/default/grub", "/etc/mellanox/",
    "/usr/lib/os-release",
)
SECRET_PATH = re.compile(
    r"environ|/cmdline$|/mem$|kcore|kmsg|pagemap|/fd/|/fdinfo/|/stack$|/syscall$|/auxv$|shadow|sudoers|"
    r"/\.ssh(/|$)|id_rsa|id_ed25519|id_ecdsa|id_dsa|ssh_host_|\.pem$|\.key$|\.p12$|\.pfx$|private|secret|"
    r"token|passw|credential|\.kube|kubeconfig|^/root(/|$)|^/home(/|$)|/sys/kernel/debug|efivars|"
    r"\.netrc|\.aws|\.docker/config",
    re.I,
)


class Spec:
    """What one program may take: flags (no value), valued flags (a value, as `-x v` or
    `--x=v`), short flags that combine (`-tlnp`), the subcommands its first word may be, and
    what its other positional words may be: none, words (SAFE), text (any printable), paths
    (READ_PREFIXES), anypaths (any absolute path that is not a secret)."""

    def __init__(self, flags="", valued="", combine=False, subcommands=None, positionals="none", max_positionals=8):
        self.flags = set(flags.split())
        self.valued = set(valued.split())
        self.combine = combine
        self.subcommands = set(subcommands.split()) if subcommands else None
        self.positionals = positionals
        self.max_positionals = max_positionals


PATHS = "paths"
PROGRAMS = {
    "uname": Spec("-a -s -n -r -v -m -p -i -o --all --kernel-name --nodename --kernel-release --kernel-version "
                  "--machine --processor --hardware-platform --operating-system", combine=True),
    "hostname": Spec("-f -s -d -i -I -A --fqdn --short --domain --ip-address --all-ip-addresses --all-fqdns"),
    "uptime": Spec("-p -s --pretty --since"),
    "id": Spec("-u -g -G -n -r", combine=True, positionals="words", max_positionals=1),
    "whoami": Spec(),
    "date": Spec("-u -R --utc --universal --rfc-email -I -Idate -Ihours -Iminutes -Iseconds -Ins --iso-8601 "
                 "--iso-8601=date --iso-8601=hours --iso-8601=minutes --iso-8601=seconds --iso-8601=ns "
                 "--rfc-3339=date --rfc-3339=seconds --rfc-3339=ns", positionals="format", max_positionals=1),
    "nproc": Spec("--all"),
    "free": Spec("-b -k -m -g -h -w -t -l --bytes --kilo --mega --giga --human --wide --total --lohi --kibi --mebi --gibi",
                 combine=True),
    "df": Spec("-h -H -T -i -l -k -m -a -P --human-readable --print-type --inodes --local --all --portability",
               "-t -x --type --exclude-type --output", combine=True, positionals="anypaths"),
    "lsblk": Spec("-a -b -d -f -J -l -m -n -p -P -S -t -O --all --bytes --nodeps --fs --json --list --perms --noheadings "
                  "--paths --pairs --scsi --topology --output-all", "-o --output -e --exclude", combine=True,
                  positionals="words"),
    "lscpu": Spec("-a -b -c -e -p -J -x -y --all --online --offline --json --extended --parse --hex"),
    "lspci": Spec("-v -vv -vvv -n -nn -k -t -D -mm -m -q -x", "-s -d", positionals="none"),
    "lsmod": Spec(),
    "lsb_release": Spec("-a -d -r -c -i -s --all --description --release --codename --id --short", combine=True),
    "bfver": Spec(),
    "dmidecode": Spec("-q --quiet", "-t --type -s --string"),
    "ss": Spec("-t -u -l -n -p -a -s -x -4 -6 -i -m -e -o -w -r -H --tcp --udp --listening --numeric --processes --all "
               "--summary --info --memory --extended --options --no-header --raw --unix", combine=True,
               positionals="words", max_positionals=12),
    "sysctl": Spec("-a -n -e -N -b --all --values --ignore --names", combine=True, positionals="sysctl"),
    "cat": Spec("-A -n -v -e -t", combine=True, positionals=PATHS),
    "head": Spec("-q -v", "-n -c --lines --bytes", positionals=PATHS),
    "tail": Spec("-q -v", "-n -c --lines --bytes", positionals=PATHS),
    "wc": Spec("-l -c -w -m -L", combine=True, positionals=PATHS),
    "stat": Spec("-L -t", "-c --format", positionals=PATHS),
    "ls": Spec("-l -a -A -h -d -1 -t -r -S -i -n -F -L --full-time --color=never", combine=True, positionals="anypaths"),
    "dmesg": Spec("-T -t -x -k -r -S -P -u --ctime --notime --decode --kernel --raw --syslog --nopager --userspace",
                  "-l --level -f --facility --time-format --since --until", combine=True),
    "journalctl": Spec("-k -r -q -a -x -m --dmesg --no-pager --reverse --quiet --utc --no-hostname --all --catalog "
                       "--merge --list-boots --disk-usage",
                       "-b --boot -u --unit -t --identifier -p --priority -g --grep -S --since -U --until -n --lines "
                       "-o --output -F --field", positionals="words", max_positionals=4),
    "systemctl": Spec("--no-pager --all -a --failed -l --full --plain --no-legend -q --quiet", "-t --type --state -n --lines",
                      subcommands="status is-active is-enabled is-failed list-units list-unit-files list-timers "
                                  "list-sockets list-dependencies", positionals="words"),
    "timedatectl": Spec("--no-pager", subcommands="status timesync-status show-timesync"),
    "chronyc": Spec("-n", subcommands="tracking sources sourcestats activity"),
    "ip": Spec("-s -d -j -p -c -o -4 -6 -br -brief -details -stats -json -pretty -oneline -statistics",
               subcommands="link l addr a address route r neigh n rule ru maddress netns",
               positionals="ipargs", max_positionals=6),
    "ethtool": Spec("-i -S -k -a -g -l -c -m -T -P --driver --statistics --show-features --show-pause --show-ring "
                    "--show-channels --show-coalesce --module-info --show-time-stamping --show-permaddr --show-fec "
                    "--show-eee --phy-statistics --show-priv-flags --show-tunnels", positionals="words",
                    max_positionals=1),
    "ps": None,  # custom: see _ps
    "nvidia-smi": None,  # custom: see _nvidia_smi
    "dcgmi": None,  # custom: see _dcgmi
    "ibstat": Spec("-l -s -p -d -v --list_of_cas --short --port_list", positionals="words", max_positionals=2),
    "ibstatus": Spec(positionals="words", max_positionals=2),
    "ibv_devinfo": Spec("-v -l --verbose --list", "-d --ib-dev -i --ib-port"),
    "ibv_devices": Spec(),
    "ibdev2netdev": Spec("-v"),
    "iblinkinfo": Spec("-l -p -d --line --ports-only --down --switches-only --cas-only", "-C -P -S -G --Ca --Port"),
    "perfquery": Spec("-x -X -S -D -E -T -l -a --extended --xmtsl --rcvsl --xmtdisc --rcverr --extended_speeds "
                      "--loop_ports --all_ports", "-C -P --Ca --Port", positionals="words", max_positionals=3),
    "mlxlink": Spec("-c -m -e --show_counters --show_module --show_eye --show_ber_monitor --show_fec --show_device "
                    "--show_serdes_tx --show_external_phy --show_links --rx_fec_histogram --show_histogram --json",
                    "-d --device -p --port --pcie_index --depth --pnat"),
    "ovs-vsctl": None,  # custom: see _ovs_vsctl
    "ovs-ofctl": Spec("--names --no-names --stats --no-stats --sort --rsort --version -V", "-O --protocols",
                      subcommands="show dump-flows dump-aggregate dump-ports dump-ports-desc dump-tables "
                                  "dump-table-features dump-groups dump-group-features dump-meters meter-stats "
                                  "queue-stats queue-get-config get-frags dump-tlv-map dump-desc",
                      positionals="words", max_positionals=3),
    "ovs-appctl": None,  # custom: see _ovs_appctl
    "ovs-dpctl": Spec("-m -s --more --statistics", subcommands="show dump-dps dump-flows", positionals="words",
                      max_positionals=3),
}
NO_ARG_DEFAULTS = {"journalctl": ["--no-pager"], "systemctl": ["--no-pager"], "timedatectl": ["--no-pager"]}

NVIDIA_SMI_FLAGS = {"-L", "--list-gpus", "-q", "--query", "-x", "--xml-format", "-h", "--help", "--help-query-gpu",
                    "--help-query-remapped-rows", "--help-query-compute-apps", "--help-query-retired-pages"}
NVIDIA_SMI_VALUED = {"-d", "--display", "-i", "--id", "--query-gpu", "--query-remapped-rows", "--query-compute-apps",
                     "--query-retired-pages", "--query-accounted-apps", "--format"}
DCGMI = {
    "discovery": (Spec("-l -c -v --list --compute --verbose -j --json", "-i -g --info --group"), None),
    "health": (Spec("-c --check -j --json -f --fetch", "-g --group"), None),
    "diag": (Spec("-j --json -v --verbose", "-r --run -g --group -i --gpuList"), "diag"),
    "group": (Spec("-l --list -j --json", "-i --info -g --group"), None),
    "fieldgroup": (Spec("-l --list -j --json", "-i --info -g --fieldgroup"), None),
    "nvlink": (Spec("-s --link-status -e --errors -j --json", "-g --gpuid"), None),
    "topo": (Spec("-j --json", "--gpuid -g --group"), None),
}
OVS_VSCTL_READ = {"show", "list-br", "list-ports", "list-ifaces", "br-exists", "iface-to-br", "port-to-br", "br-to-vlan",
                  "br-to-parent", "get", "list", "find", "get-controller", "get-manager", "get-fail-mode", "get-ssl"}
OVS_VSCTL_OPTS = Spec("--no-headings --pretty --bare --oneline --version -V", "-f --format --columns -d --data -t --timeout")
OVS_APPCTL_TARGETS = {
    "dpctl/show", "dpctl/dump-flows", "dpctl/dump-dps", "dpctl/dump-conntrack", "dpctl/ct-stats-show",
    "dpctl/offload-stats-show", "dpif/show", "dpif/dump-flows", "dpif/show-dp-features", "dpif-netdev/pmd-stats-show",
    "dpif-netdev/pmd-rxq-show", "dpif-netdev/pmd-perf-show", "coverage/show", "memory/show", "upcall/show",
    "bond/show", "lacp/show", "cfm/show", "bfd/show", "fdb/show", "fdb/stats-show", "mdb/show", "ofproto/list",
    "ofproto/trace", "ovs/route/show", "tnl/ports/show", "tnl/neigh/show", "dpdk/log-list", "vlog/list",
    "list-commands", "version",
}
IP_WRITE = {"add", "del", "delete", "set", "change", "replace", "flush", "save", "restore", "monitor", "append",
            "prepend", "exec", "attach", "detach", "identify", "pids"}


def refuse(message):
    return RwError("invalid_input", message)


def _check_value(program, flag, value):
    if not value or not SAFE_TEXT.match(value) or set(value) & (FORBIDDEN | GLOB):
        raise refuse(f"{program} {flag} needs a plain value")


def check_path(program, path, anywhere=False):
    if not path.startswith("/") or "/../" in path + "/" or "/./" in path + "/" or "//" in path:
        raise refuse(f"{program} reads absolute paths only, without . or .. (got {path!r})")
    norm = posixpath.normpath(path)
    if SECRET_PATH.search(norm):
        raise refuse(f"{program} may not read {norm}: it can hold secrets")
    if not anywhere and not any(norm == p.rstrip("/") or norm.startswith(p) for p in READ_PREFIXES):
        raise refuse(f"{program} reads only under {', '.join(READ_PREFIXES[:3])} and a few /etc files, not {norm}")


def check_flags(program, args, spec):
    """The positional words of `args` after every flag passed spec's rules."""
    positionals, i = [], 0
    while i < len(args):
        word = args[i]
        if word == "--":
            raise refuse(f"{program}: -- is not accepted")
        if word.startswith("-") and len(word) > 1:
            name, eq, val = word.partition("=")
            if name in spec.valued:
                if not eq:
                    if i + 1 >= len(args):
                        raise refuse(f"{program} {name} needs a value")
                    val = args[i + 1]
                    i += 1
                _check_value(program, name, val)
            elif word in spec.flags:
                pass
            elif spec.combine and not word.startswith("--") and all(f"-{c}" in spec.flags for c in word[1:]):
                pass
            elif (spec.combine and not word.startswith("--") and not eq and f"-{word[-1]}" in spec.valued
                  and all(f"-{c}" in spec.flags for c in word[1:-1])):
                if i + 1 >= len(args):  # -eo pid,args: flags, then one that takes the next word
                    raise refuse(f"{program} -{word[-1]} needs a value")
                _check_value(program, f"-{word[-1]}", args[i + 1])
                i += 1
            else:
                raise refuse(f"{program} does not accept {name} here (read-only flags only)")
        else:
            positionals.append(word)
        i += 1
    return positionals


def check_positionals(program, words, spec):
    if spec.subcommands is not None:
        if not words or words[0] not in spec.subcommands:
            raise refuse(f"{program} needs one of: {', '.join(sorted(spec.subcommands))}")
        words = words[1:]
    if len(words) > spec.max_positionals:
        raise refuse(f"{program} takes at most {spec.max_positionals} arguments here")
    kind = spec.positionals
    for word in words:
        if kind == "none":
            raise refuse(f"{program} takes no argument {word!r} here")
        if kind in (PATHS, "anypaths"):
            check_path(program, word, anywhere=kind == "anypaths")
        elif kind == "format":
            if not word.startswith("+"):
                raise refuse("date takes only a +FORMAT argument (a date argument would set the clock)")
        elif kind == "sysctl":
            if "=" in word or not SAFE.match(word):
                raise refuse("sysctl reads names only (name=value would write)")
        elif kind == "ipargs":
            if word in IP_WRITE or not SAFE.match(word):
                raise refuse(f"ip {word} is not a read-only argument")
        elif not SAFE.match(word) and not (kind == "words" and program in ("ss", "journalctl") and SAFE_TEXT.match(word)):
            raise refuse(f"{program}: {word!r} is not a plain argument")


def _ps(args):
    for word in args:
        if word.startswith("-"):
            continue
        if re.fullmatch(r"[auxfwlj]+", word):
            continue
        if not SAFE.match(word):
            raise refuse(f"ps: {word!r} is not a plain argument")
    spec = Spec("-e -A -a -f -F -l -y -H -L -T -w -ww --forest --no-headers --headers",
                "-o -O -p -q -C -u -U -g -G -t --sort --ppid --pid -s", combine=True)
    flags = [w for w in args if w.startswith("-") or not re.fullmatch(r"[auxfwlj]+", w)]
    rest = check_flags("ps", flags, spec)
    if rest:
        raise refuse(f"ps: unexpected argument {rest[0]!r} (BSD letters a, u, x, f, w, l, j only; never e)")


def _nvidia_smi(args):
    if args[:1] == ["topo"]:
        if args[1:] not in (["-m"], ["--matrix"]):
            raise refuse("nvidia-smi topo takes -m only")
        return
    if args[:1] == ["nvlink"]:
        rest = check_flags("nvidia-smi nvlink", args[1:], Spec("-s -e --status --error-counters -c --capabilities", "-i --id"))
        if rest:
            raise refuse("nvidia-smi nvlink takes flags only")
        return
    rest = check_flags("nvidia-smi", args, Spec(" ".join(NVIDIA_SMI_FLAGS), " ".join(NVIDIA_SMI_VALUED)))
    if rest:
        raise refuse(f"nvidia-smi: {rest[0]!r} is not accepted (queries only; no -l, -r, -pm, -pl, -e, -c, mig)")


def _dcgmi(args):
    if not args or args[0] not in DCGMI:
        raise refuse(f"dcgmi needs one of: {', '.join(sorted(DCGMI))}")
    spec, special = DCGMI[args[0]]
    rest = check_flags(f"dcgmi {args[0]}", args[1:], spec)
    if rest:
        raise refuse(f"dcgmi {args[0]} takes flags only")
    if args[0] == "health" and not any(a in ("-c", "--check", "-f", "--fetch") for a in args[1:]):
        raise refuse("dcgmi health is read with -c (or -f); -s would change the watches")
    if special == "diag":
        level = None
        for i, a in enumerate(args):
            if a in ("-r", "--run") and i + 1 < len(args):
                level = args[i + 1]
            elif a.startswith("--run="):
                level = a.split("=", 1)[1]
        if level not in ("1", "short"):
            raise refuse("dcgmi diag runs at level 1 (-r 1) only; levels 2 to 4 load the GPUs for minutes")


def _ovs_vsctl(args):
    words = check_flags("ovs-vsctl", args, Spec(" ".join(OVS_VSCTL_OPTS.flags), " ".join(OVS_VSCTL_OPTS.valued)))
    if any(a in ("--version", "-V") for a in args) and not words:
        return
    if not words or words[0] not in OVS_VSCTL_READ:
        raise refuse(f"ovs-vsctl reads only: {', '.join(sorted(OVS_VSCTL_READ))}")
    for word in words[1:]:
        if not SAFE_TEXT.match(word) or set(word) & (FORBIDDEN | GLOB) or word.startswith("-"):
            raise refuse(f"ovs-vsctl: {word!r} is not a plain argument")
    if words[0] == "get-ssl" or any("private_key" in w.lower() for w in words):
        raise refuse("ovs-vsctl SSL settings are not read here")


def _ovs_appctl(args):
    words, i = [], 0
    while i < len(args):
        a = args[i]
        if a in ("-t", "--target"):
            if i + 1 >= len(args) or args[i + 1] not in ("ovs-vswitchd", "ovsdb-server"):
                raise refuse("ovs-appctl -t takes ovs-vswitchd or ovsdb-server")
            i += 2
            continue
        if a.startswith("--timeout="):
            i += 1
            continue
        words.append(a)
        i += 1
    if not words or words[0] not in OVS_APPCTL_TARGETS:
        raise refuse(f"ovs-appctl runs read-only commands only, such as {', '.join(sorted(OVS_APPCTL_TARGETS)[:6])}...")
    for word in words[1:]:
        if not SAFE.match(word) and not (word.startswith("-") and SAFE.match(word)):
            raise refuse(f"ovs-appctl: {word!r} is not a plain argument")


CUSTOM = {"ps": _ps, "nvidia-smi": _nvidia_smi, "dcgmi": _dcgmi, "ovs-vsctl": _ovs_vsctl, "ovs-appctl": _ovs_appctl}


def parse_command(command):
    """The command as a list of words after the allow-list check; RwError(invalid_input) when refused."""
    if not isinstance(command, str) or not command.strip():
        raise refuse("command is required, e.g. nvidia-smi -L")
    if len(command) > MAX_LINE:
        raise refuse(f"command is longer than {MAX_LINE} characters")
    bad = set(command) & FORBIDDEN
    if bad:
        raise refuse("one command only: no ; | & $ < > ` \\ or newline (no pipes, redirection or substitution)")
    try:
        words = shlex.split(command, posix=True)
    except ValueError as exc:
        raise refuse(f"command cannot be split into words: {exc}") from None
    if not words or len(words) > MAX_WORDS or any(len(w) > MAX_WORD or not w for w in words):
        raise refuse(f"command must have 1 to {MAX_WORDS} non-empty words of at most {MAX_WORD} characters")
    if any(set(w) & GLOB for w in words):
        raise refuse("no globbing: name each file (* and ? are not expanded)")
    program, args = words[0], words[1:]
    if "/" in program:
        raise refuse("name the program, not a path (it is looked up on the account's PATH)")
    if program in ("sudo", "su", "env", "printenv", "set", "export", "declare", "sh", "bash", "dash", "zsh", "eval",
                   "exec", "xargs", "nohup", "timeout", "watch"):
        raise refuse(f"{program} is not allowed: run the program itself (use asRoot for sudo)")
    if program not in PROGRAMS:
        raise refuse(f"{program} is not on the read-only allow-list: {', '.join(sorted(PROGRAMS))}")
    if program in CUSTOM:
        CUSTOM[program](args)
    else:
        spec = PROGRAMS[program]
        if program == "tail" and any(a in ("-f", "-F", "--follow") or a.startswith("--follow") for a in args):
            raise refuse("tail -f never ends: read with -n instead")
        check_positionals(program, check_flags(program, args, spec), spec)
    return [program, *args]


def finalize(words, max_lines):
    """The words to send: journalctl and systemctl get --no-pager, journalctl a line cap."""
    program = words[0]
    out = list(words)
    for extra in NO_ARG_DEFAULTS.get(program, []):
        if extra not in out:
            out.append(extra)
    if program == "journalctl" and not any(w in ("-n", "--lines") or w.startswith("--lines=") for w in out):
        out += ["-n", str(max_lines)]
    return out


def cut(text, max_lines, max_bytes):
    """(text, lines in the original, cut?) with at most max_lines lines and max_bytes bytes."""
    lines = (text or "").splitlines()
    kept = lines[:max_lines]
    out = "\n".join(kept)
    cut_ = len(lines) > max_lines
    if len(out.encode("utf-8")) > max_bytes:
        out = out.encode("utf-8")[:max_bytes].decode("utf-8", "ignore")
        cut_ = True
    return out, len(lines), cut_


def run_command(ctx, target, command, as_root, max_lines, max_bytes):
    """{command, root, exitCode, lines, truncated, stdout, stderr}; a non-zero exit is also a task error."""
    words = finalize(parse_command(command), max_lines)
    line = ssh.quote(*words)
    res = ssh.run(ctx, line, target=target, root=bool(as_root), what=words[0])
    stdout, lines, truncated = cut(res.stdout, max_lines, max_bytes)
    stderr, _, _ = cut(res.stderr, 50, 8000)
    out = {"command": line, "root": bool(as_root), "exitCode": res.rc, "lines": lines, "truncated": truncated,
           "stdout": stdout, "stderr": stderr}
    if res.rc != 0:
        err = ssh.failure(res, words[0])
        ctx.error(err.code, err.message, scope=words[0])
    return out
