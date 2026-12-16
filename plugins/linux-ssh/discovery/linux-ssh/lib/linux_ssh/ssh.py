"""Running one read-only command on a host over SSH, and classifying what went wrong.

Every call goes through `ctx.run` with a static argv, so `rwtask test` replays it from a fixture:

    sh -c 'exec python3 -I "$LINUX_SSH_EXEC" "$@"' linux-ssh run <target> <user|root> <connect s> <command>

LINUX_SSH_EXEC (the path of this package's sshexec.py) is passed in the call's environment, never
argv; sshexec reads the host list, the account and the secret from the materialized credential
(see sshexec.py). The argv holds only the target host's name (the resource name, or "" for the
connection's only host), whether the command runs as root, the connect timeout and the remote
command: no address, port, user, key or password.

    res = run(ctx, quote("nvidia-smi", "-L"), target=target_of(ctx.resource))
    res.rc, res.stdout, res.stderr          # stderr without sshexec's own `linux-ssh:` lines
    res.host_key                            # {"verified": False, "fingerprints": [...]} or None
    require(res, "nvidia-smi -L")           # raises RwError(classify(...)) on a non-zero exit
"""

import re
import shlex
import subprocess
from pathlib import Path

from .errors import RwError
from .util import clip, timeouts

try:  # pragma: no cover - present in every SDK that has ctx.run
    from runwhen_capability.errors import OutputTooLargeError
except ImportError:  # pragma: no cover

    class OutputTooLargeError(ValueError):
        pass


PLATFORM = "linux-ssh"
STUB = 'exec python3 -I "$LINUX_SSH_EXEC" "$@"'
EXEC = str(Path(__file__).resolve().with_name("sshexec.py"))
EXIT_WRAPPER = 254
EXIT_SSH = 255
_SLACK = 5.0
_NOTE = re.compile(r"^linux-ssh: (.*)$")
_WRAPPER_ERROR = re.compile(
    r"^(permission_denied|not_found|unreachable|timeout|rate_limited|storage|invalid_input|dependency|internal): (.*)$"
)
_FINGERPRINT = re.compile(r"^host key not verified: (\S+) (SHA256:\S+)$")
_CONFIG = re.compile(r"^config (.*)$")

# ssh's own failures (exit 255), tried in order.
_SSH_FAILURES = (
    (
        "permission_denied",
        re.compile(
            r"Host key verification failed|REMOTE HOST IDENTIFICATION HAS CHANGED|"
            r"No \S+ host key is known for|host key for \S+ has changed",
            re.I,
        ),
        "the host's key does not match the connection's knownHosts",
    ),
    (
        "permission_denied",
        re.compile(r"Permission denied \(|Too many authentication failures|Authentication failed", re.I),
        "the host refused the connection's credential",
    ),
    (
        "unreachable",
        re.compile(
            r"Could not resolve hostname|Name or service not known|nodename nor servname|"
            r"Temporary failure in name resolution|Connection refused|No route to host|"
            r"Network is unreachable|Connection reset|Connection closed by|kex_exchange_identification|"
            r"banner exchange|Connection timed out|Operation timed out|Timeout, server .* not responding|"
            r"Connection to \S+ closed by remote host|Broken pipe",
            re.I,
        ),
        "the host could not be reached",
    ),
)

# A remote command's failure, tried in order on its stderr (and stdout, which some tools use).
_COMMAND_FAILURES = (
    (
        "permission_denied",
        re.compile(
            r"sudo: a password is required|sudo: a terminal is required|is not in the sudoers file|"
            r"is not allowed to execute|may not run sudo|Operation not permitted|Permission denied|"
            r"must be (?:run as )?root|requires root|Insufficient Permissions|access denied|"
            r"read kernel buffer failed|can't open UMAD port|Failed to open '[^']*' port",
            re.I,
        ),
    ),
    (
        "dependency",
        re.compile(
            r"command not found|: not found|No such file or directory.*(?:nvidia-smi|dcgmi|ovs-|ibstat|perfquery)|"
            r"rw-sut: \S+: not mocked|couldn't communicate with the NVIDIA driver|"
            r"Unable to connect to host engine|database connection failed|"
            r"cannot connect to .*ovs-vswitchd|cannot read pidfile|not running|Couldn't load device",
            re.I,
        ),
    ),
    (
        "not_found",
        re.compile(
            r"No such file or directory|does not exist|no row \"|no bridge named|No such device|"
            r"stat of IB device '.*' failed|Invalid port number",
            re.I,
        ),
    ),
    ("unreachable", re.compile(r"Failed to find an active local port|No active (?:local )?port", re.I)),
)


class Result:
    """One remote command's exit status, stdout and stderr, and what sshexec noted about it."""

    def __init__(self, rc, stdout, stderr):
        self.rc = rc
        self.stdout = stdout or ""
        notes, rest = [], []
        for line in (stderr or "").splitlines():
            m = _NOTE.match(line)
            if m:
                notes.append(m.group(1))
            else:
                rest.append(line)
        self.stderr = "\n".join(rest)
        self.notes = notes

    @property
    def wrapper_error(self):
        """(code, message) when sshexec itself failed, else None."""
        if self.rc != EXIT_WRAPPER:
            return None
        for note in self.notes:
            m = _WRAPPER_ERROR.match(note)
            if m:
                return m.group(1), m.group(2)
        return None

    @property
    def host_key(self):
        """{"verified": False, "fingerprints": [...]} when the host key was accepted without a
        knownHosts entry, {"verified": True} when sshexec reported knownHosts in use, else None."""
        prints = []
        for note in self.notes:
            m = _FINGERPRINT.match(note)
            if m:
                prints.append(f"{m.group(1)} {m.group(2)}")
        if prints:
            return {"verified": False, "fingerprints": prints}
        if (self.config or {}).get("hostkeys") == "pinned":
            return {"verified": True, "fingerprints": []}
        return None

    @property
    def config(self):
        """The settings `probe` reported ({"auth", "sudo", "hostkeys"}), or None."""
        for note in self.notes:
            m = _CONFIG.match(note)
            if m:
                return dict(part.partition("=")[::2] for part in m.group(1).split())
        return None


def quote(*words):
    """A command line for the remote POSIX shell: every word quoted as needed."""
    return " ".join(shlex.quote(str(w)) for w in words)


def pipe(*commands):
    return " | ".join(commands)


def argv(op, target, root, connect, command):
    return ["sh", "-c", STUB, PLATFORM, op, target, "root" if root else "user", str(int(connect)), command]


def hosts_argv():
    return ["sh", "-c", STUB, PLATFORM, "hosts"]


def target_of(resource):
    """The host a task runs on: "" for the connection (its only host), else the host's name."""
    resource = resource or {}
    kind = str(resource.get("type") or "")
    if kind in (f"{PLATFORM}/connection", PLATFORM):
        return ""
    if kind == f"{PLATFORM}/host":
        name = str(resource.get("name") or "")
        if not name or any(c.isspace() for c in name) or "/" in name:
            raise RwError("invalid_input", f"{name!r} is not a host name of this connection")
        return name
    raise RwError("invalid_input", f"this task runs on a {PLATFORM} connection or host, got {kind or 'nothing'}")


def _call(ctx, cmd, timeout, what):
    try:
        result = ctx.run(cmd, env={"LINUX_SSH_EXEC": EXEC}, timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        raise RwError("timeout", f"{what} did not finish within {timeout:.0f}s") from None
    except OutputTooLargeError:
        raise RwError("invalid_input", f"{what} printed more than the task can hold; narrow it") from None
    except FileNotFoundError:
        raise RwError("dependency", "sh or python3 is missing from this runtime") from None
    return Result(result.returncode, result.stdout, result.stderr)


def ssh_failure(res):
    """(code, message) when ssh itself failed (exit 255 with ssh's wording), else None."""
    if res.rc != EXIT_SSH:
        return None
    for code, pattern, meaning in _SSH_FAILURES:
        if pattern.search(res.stderr):
            # ssh's host key warning is a banner of @ lines and advice; keep the lines that say what failed
            lines = [l.strip() for l in res.stderr.splitlines() if l.strip() and not l.lstrip().startswith("@")]
            said = [l for l in lines if pattern.search(l)] or lines
            return code, f"{meaning}: {clip(' '.join(said), 400)}"
    return None


def hosts(ctx):
    """The names of the connection's hosts, as the credential lists them."""
    res = _call(ctx, hosts_argv(), 30.0, "listing the connection's hosts")
    failed = res.wrapper_error
    if failed:
        raise RwError(*failed)
    if res.rc != 0:
        raise RwError("internal", clip(res.stderr) or f"listing the hosts exited {res.rc}")
    names = [line.strip() for line in res.stdout.splitlines() if line.strip()]
    if not names:
        raise RwError("invalid_input", "the connection lists no hosts")
    return names


def run(ctx, command, *, target, root=False, op="run", what=None, command_timeout=None):
    """Run `command` (a string from quote()/pipe()) on the target host. Raises RwError when sshexec
    or ssh failed (the host was not reached or refused the credential); otherwise returns the
    Result, whatever the command's own exit status (see require()). `command_timeout` (seconds)
    overrides the commandTimeout setting for a command known to run long."""
    what = what or command
    connect, default_timeout = timeouts(getattr(ctx, "settings", None))
    command_timeout = command_timeout or default_timeout
    res = _call(ctx, argv(op, target, root, connect, command), connect + command_timeout + _SLACK, what)
    failed = res.wrapper_error
    if failed:
        raise RwError(*failed)
    failed = ssh_failure(res)
    if failed:
        raise RwError(*failed)
    return res


def classify(rc, stderr, stdout=""):
    """The D64 code for a remote command that exited non-zero."""
    if rc == 127:
        return "dependency"
    if rc == 126:
        return "permission_denied"
    text = f"{stderr}\n{stdout}"
    for code, pattern in _COMMAND_FAILURES:
        if pattern.search(text):
            return code
    if rc == 124:
        return "timeout"
    return "internal"


def failure(res, what):
    """RwError for a Result whose command failed."""
    text = res.stderr.strip() or res.stdout.strip()
    message = f"{what} exited {res.rc}" + (f": {clip(text, 600)}" if text else "")
    return RwError(classify(res.rc, res.stderr, res.stdout), message)


def require(res, what, ok=(0,)):
    """`res` when its exit status is in `ok`, else raises failure(res, what)."""
    if res.rc not in ok:
        raise failure(res, what)
    return res
