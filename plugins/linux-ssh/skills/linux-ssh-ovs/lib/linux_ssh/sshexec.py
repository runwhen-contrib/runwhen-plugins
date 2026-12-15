"""Run one command on one of the connection's hosts with the OpenSSH client.

This file is a standalone program (standard library only). Tasks never put a connection value
in argv: they run it through a static argv (linux_ssh.ssh.argv) and pass its path in the
environment, so a recorded fixture replays without a credential:

    python3 sshexec.py hosts
    python3 sshexec.py run|probe <target> <user|root> <connect seconds> <remote command>

`hosts` prints the name of each configured host, one per line, and connects to nothing.
`run` runs <remote command> (one string, already quoted for a POSIX shell) on the host named
<target>, or on the connection's only host when <target> is empty. `root` runs it with
`sudo -n --` in front when the connection says the account uses sudo (SSH_SUDO=true); an account
that logs in as root needs nothing. `probe` is `run` that first writes one line describing the
connection's settings to stderr, for the permission check.

The credential (connectors/linux-ssh/auth/ssh_login.py writes it):

    SSH_HOSTS        name=host:port entries joined by commas ([v6]:port for IPv6)
    SSH_USER         the account
    SSH_AUTH_METHOD  password | private-key
    SSH_SECRET       the password, or the private key file base64-encoded
    SSH_KNOWN_HOSTS  optional: the known_hosts lines base64-encoded
    SSH_SUDO         true | false

Host keys: with SSH_KNOWN_HOSTS the key must match (StrictHostKeyChecking=yes). Without it the
key is accepted into a throwaway file (accept-new) and its fingerprint is written to stderr as
`linux-ssh: host key not verified: <type> SHA256:<fingerprint>`. A password reaches ssh through
an askpass helper written to a private temporary directory; the password itself stays in the
environment and is never written to a file or argv. A private key is written to a 0600 file in
that directory for the run and removed after it.

ssh's exit status is passed through (the remote command's status, or 255 for an ssh failure).
A failure of this program itself is one stderr line `linux-ssh: <D64 code>: <message>` and exit
status 254.

Fixtures. `rwtask test` records and replays only the CLI tools it shims on PATH (kubectl, curl,
psql, ...); ssh is not one of them, and ssh's own argv holds the host, the user and temporary
paths. So this program speaks the SDK's fixture protocol itself, the way the SDK's k8s proxy
helper does (runwhen_capability/plugin/shims.py): under RW_SHIM_MODE=record it runs for real
and appends `{argv: [linux-ssh, <its own arguments>], rc, stdout, stderr}` to $RW_SHIM_LOG;
under RW_SHIM_MODE=replay it reads nothing from the credential and answers from $RW_SHIM_CALLS
(the next index from $RW_SHIM_STATE under a lock; a different argv is a mismatch, appended to
$RW_SHIM_MISMATCH, exit 97). The recorded argv is this program's arguments: the host's name in
the connection, user or root, the connect timeout and the remote command, never a credential.
RW_* variables never reach a task outside `rwtask test` (the runner strips them).
"""

import base64
import binascii
import fcntl
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

EXIT_WRAPPER = 254
MISMATCH_EXIT = 97
TOOL = "linux-ssh"
_NAME = re.compile(r"^[A-Za-z0-9\[][A-Za-z0-9._:\[\]-]{0,127}$")
_ENTRY = re.compile(r"^(?P<name>[^=,\s]+)=(?P<host>\[[0-9A-Fa-f:.%]+\]|[A-Za-z0-9._-]+):(?P<port>[0-9]{1,5})$")
_USER = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.@+-]{0,127}$")


class WrapperError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def parse_hosts(text):
    """[(name, host, port)] from SSH_HOSTS (`name=host:port,...`)."""
    out = []
    for raw in (text or "").split(","):
        entry = raw.strip()
        if not entry:
            continue
        m = _ENTRY.match(entry)
        if not m or not _NAME.match(m.group("name")):
            raise WrapperError("invalid_input", "SSH_HOSTS holds an entry that is not name=host:port")
        port = int(m.group("port"))
        if not 1 <= port <= 65535:
            raise WrapperError("invalid_input", "SSH_HOSTS holds a port outside 1-65535")
        host = m.group("host")
        if host.startswith("["):
            host = host[1:-1]
        out.append((m.group("name"), host, port))
    return out


def pick(hosts, target):
    """(name, host, port) of the target host, or of the only host when target is empty."""
    if not hosts:
        raise WrapperError("invalid_input", "the connection lists no hosts (SSH_HOSTS is empty)")
    if not target:
        if len(hosts) != 1:
            raise WrapperError(
                "invalid_input",
                f"the connection has {len(hosts)} hosts: run the task on one of its host resources",
            )
        return hosts[0]
    for entry in hosts:
        if entry[0] == target:
            return entry
    raise WrapperError("not_found", f"the connection has no host named {target}")


def fingerprints(known_hosts_text):
    """[(key type, SHA256 fingerprint)] of the keys in known_hosts text, as ssh-keygen -l prints them."""
    out = []
    for line in known_hosts_text.splitlines():
        parts = line.split()
        if len(parts) < 3 or line.lstrip().startswith("#"):
            continue
        try:
            blob = base64.b64decode(parts[2], validate=True)
        except (binascii.Error, ValueError):
            continue
        digest = base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip("=")
        kind = parts[1].removeprefix("ssh-").removeprefix("ecdsa-sha2-").upper()
        out.append((kind, f"SHA256:{digest}"))
    return out


def _decode(name, value):
    try:
        return base64.b64decode(value.encode(), validate=True)
    except (binascii.Error, ValueError):
        raise WrapperError("invalid_input", f"{name} is not base64") from None


def ssh_argv(env, target, root, connect, command, workdir):
    """(argv, child environment, known_hosts path or None when the key is not verified)."""
    name, host, port = pick(parse_hosts(env.get("SSH_HOSTS")), target)
    user = env.get("SSH_USER") or ""
    if not _USER.match(user):
        raise WrapperError("invalid_input", "SSH_USER is missing or not a user name")
    method = env.get("SSH_AUTH_METHOD") or ""
    secret = env.get("SSH_SECRET") or ""
    if not secret:
        raise WrapperError("invalid_input", "the credential holds no secret (SSH_SECRET is empty)")
    known = env.get("SSH_KNOWN_HOSTS") or ""
    known_path = os.path.join(workdir, "known_hosts")
    with open(known_path, "wb") as handle:
        if known:
            handle.write(_decode("SSH_KNOWN_HOSTS", known))
    options = [
        "-F", "/dev/null", "-T", "-n", "-p", str(port), "-l", user,
        "-o", f"ConnectTimeout={connect}",
        "-o", "ServerAliveInterval=15",
        "-o", "ServerAliveCountMax=3",
        "-o", "StrictHostKeyChecking=" + ("yes" if known else "accept-new"),
        "-o", f"UserKnownHostsFile={known_path}",
        "-o", "GlobalKnownHostsFile=/dev/null",
        "-o", "UpdateHostKeys=no",
        "-o", "HashKnownHosts=no",
        "-o", "CheckHostIP=no",
        "-o", "LogLevel=ERROR",
        "-o", "ControlMaster=no",
        "-o", "ControlPath=none",
        "-o", "ForwardAgent=no",
        "-o", "ForwardX11=no",
        "-o", "ClearAllForwardings=yes",
        "-o", "IdentityAgent=none",
    ]
    child = dict(env)
    if method == "password":
        askpass = os.path.join(workdir, "askpass")
        with open(askpass, "w", encoding="utf-8") as handle:
            handle.write("#!/bin/sh\nprintf '%s\\n' \"$SSH_SECRET\"\n")
        os.chmod(askpass, 0o700)
        options += [
            "-o", "BatchMode=no",
            "-o", "PreferredAuthentications=password,keyboard-interactive",
            "-o", "PubkeyAuthentication=no",
            "-o", "NumberOfPasswordPrompts=1",
        ]
        child.update(SSH_ASKPASS=askpass, SSH_ASKPASS_REQUIRE="force")
    elif method == "private-key":
        key_path = os.path.join(workdir, "id")
        fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as handle:
            key = _decode("SSH_SECRET", secret)
            handle.write(key if key.endswith(b"\n") else key + b"\n")
        options += [
            "-i", key_path,
            "-o", "IdentitiesOnly=yes",
            "-o", "BatchMode=yes",
            "-o", "PreferredAuthentications=publickey",
            "-o", "PasswordAuthentication=no",
            "-o", "KbdInteractiveAuthentication=no",
        ]
        child.pop("SSH_ASKPASS", None)
    else:
        raise WrapperError("invalid_input", "SSH_AUTH_METHOD must be password or private-key")
    remote = command
    if root and (env.get("SSH_SUDO") or "").lower() == "true":
        remote = "sudo -n -- " + command
    return ["ssh", *options, "--", host, remote], child, (None if known else known_path)


def execute(argv, env):
    """(exit status, stdout bytes, stderr bytes) of one invocation, for real."""
    out, err = [], []
    workdir = None
    try:
        if argv[:1] == ["hosts"]:
            names = [name for name, _, _ in parse_hosts(env.get("SSH_HOSTS"))]
            return 0, "".join(f"{n}\n" for n in names).encode(), b""
        if len(argv) != 5 or argv[0] not in ("run", "probe") or argv[2] not in ("user", "root"):
            raise WrapperError("internal", "usage: sshexec.py run|probe <target> <user|root> <seconds> <command>")
        op, target, who, connect, command = argv
        if not connect.isdigit() or not 1 <= int(connect) <= 3600:
            raise WrapperError("internal", "the connect timeout must be 1 to 3600 seconds")
        if not command.strip() or "\x00" in command:
            raise WrapperError("internal", "the remote command is empty")
        if shutil.which("ssh", path=env.get("PATH")) is None:
            raise WrapperError(
                "dependency",
                "the OpenSSH client (ssh) is not installed in this runtime; the task needs an image with openssh-client",
            )
        workdir = tempfile.mkdtemp(prefix="linux-ssh-")
        os.chmod(workdir, 0o700)
        cmd, child, unverified = ssh_argv(env, target, who == "root", int(connect), command, workdir)
        if op == "probe":
            sudo = "on" if (env.get("SSH_SUDO") or "").lower() == "true" else "off"
            keys = "unverified" if unverified else "pinned"
            err.append(f"linux-ssh: config auth={env.get('SSH_AUTH_METHOD')} sudo={sudo} hostkeys={keys}\n".encode())
        done = subprocess.run(cmd, env=child, stdin=subprocess.DEVNULL, capture_output=True, check=False)
        out.append(done.stdout)
        err.append(done.stderr)
        if unverified:
            with open(unverified, encoding="utf-8", errors="replace") as handle:
                for kind, fp in fingerprints(handle.read()):
                    err.append(f"linux-ssh: host key not verified: {kind} {fp}\n".encode())
        rc = done.returncode if done.returncode >= 0 else 128 - done.returncode
        return rc, b"".join(out), b"".join(err)
    except WrapperError as exc:
        return EXIT_WRAPPER, b"".join(out), b"".join(err) + f"linux-ssh: {exc.code}: {exc.message}\n".encode()
    except OSError as exc:
        return EXIT_WRAPPER, b"".join(out), b"".join(err) + f"linux-ssh: internal: {exc.strerror or exc}\n".encode()
    finally:
        if workdir:
            shutil.rmtree(workdir, ignore_errors=True)


def _append(path, obj):
    if not path:
        return
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.write(fd, (json.dumps(obj) + "\n").encode())
    finally:
        os.close(fd)


def replay(call_argv, env):
    """(exit status, stdout, stderr) from the scenario's next recorded call (SDK shim protocol)."""
    with open(env["RW_SHIM_CALLS"], encoding="utf-8") as handle:
        calls = json.load(handle)
    with open(env["RW_SHIM_STATE"], "a+", encoding="utf-8") as state:
        fcntl.flock(state, fcntl.LOCK_EX)
        state.seek(0)
        index = int(state.read() or 0)
        expected = calls[index] if index < len(calls) else None
        problem = None
        if expected is None:
            problem = "expected no further call got " + shlex.join(call_argv)
        elif expected.get("argv") != call_argv:
            shown = shlex.join(expected["argv"]) if "argv" in expected else str(expected.get("type"))
            problem = f"expected {shown} got {shlex.join(call_argv)}"
        if problem is None:
            state.seek(0)
            state.truncate()
            state.write(str(index + 1))
    if problem is not None:
        _append(env.get("RW_SHIM_MISMATCH"), {
            "index": index,
            "expected": (expected.get("argv") or expected.get("type")) if expected else None,
            "got": call_argv,
            "message": problem,
        })
        return MISMATCH_EXIT, b"", f"E_FIXTURE_MISMATCH: {problem}\n".encode()
    return int(expected.get("rc", 0)), expected.get("stdout", "").encode(), expected.get("stderr", "").encode()


def main(argv=None, env=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    env = dict(os.environ if env is None else env)
    call_argv = [TOOL, *argv]
    mode = env.get("RW_SHIM_MODE")
    if mode == "replay" and env.get("RW_SHIM_CALLS") and env.get("RW_SHIM_STATE"):
        rc, out, err = replay(call_argv, env)
    else:
        rc, out, err = execute(argv, env)
        if mode == "record":
            _append(env.get("RW_SHIM_LOG"), {
                "argv": call_argv,
                "rc": rc,
                "stdout": out.decode("utf-8", "replace"),
                "stderr": err.decode("utf-8", "replace"),
            })
    for stream, data in ((sys.stdout, out), (sys.stderr, err)):
        if data:
            stream.buffer.write(data)
        stream.buffer.flush()
    return rc & 0xFF


if __name__ == "__main__":
    sys.exit(main())
