"""The auth script and sshexec.py: parsing, the ssh command line, secrets kept out of argv and
files, and the fixture protocol sshexec speaks. Synthetic values only."""

import base64
import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import ROOT, load_auth
from linux_ssh import sshexec

auth = load_auth()
SECRET = "s3cret-Pa55word"


def run_auth(tmp_path, keys, **inputs):
    ref = tmp_path / "ref"
    ref.mkdir()
    for name, value in keys.items():
        (ref / name).write_text(value)
    env = {"RW_AUTH_REF_DIR": str(ref), "RW_AUTH_OUT_ENV": str(tmp_path / "env"),
           "RW_AUTH_OUT_ERROR": str(tmp_path / "err")}
    env.update({f"RW_AUTH_INPUT_{k.upper()}": v for k, v in inputs.items()})
    rc = auth.main(env)
    out = dict(line.split("=", 1) for line in (tmp_path / "env").read_text().splitlines()) if rc == 0 else None
    err = json.loads((tmp_path / "err").read_text()) if rc else None
    return rc, out, err


def test_auth_password_normalizes_hosts(tmp_path):
    rc, out, _ = run_auth(tmp_path, {"password": SECRET + "\n"}, HOSTS="osl1-r07-gpu01=10.0.0.5, gpu02.example.com:2222\n[fd00::5]",
                          USERNAME="svc-runwhen", PORT="22", SUDO="true")
    assert rc == 0
    assert out["SSH_HOSTS"] == "osl1-r07-gpu01=10.0.0.5:22,gpu02.example.com:2222=gpu02.example.com:2222,[fd00::5]=[fd00::5]:22"
    assert out["SSH_AUTH_METHOD"] == "password" and out["SSH_SECRET"] == SECRET
    assert out["SSH_SUDO"] == "true" and "SSH_KNOWN_HOSTS" not in out
    assert [n for n, _, _ in sshexec.parse_hosts(out["SSH_HOSTS"])] == ["osl1-r07-gpu01", "gpu02.example.com:2222", "[fd00::5]"]


def test_auth_private_key_is_base64_and_known_hosts(tmp_path):
    key = "-----BEGIN OPENSSH PRIVATE KEY-----\n" + base64.b64encode(
        b"openssh-key-v1\x00" + (4).to_bytes(4, "big") + b"none" + b"rest").decode() + "\n-----END OPENSSH PRIVATE KEY-----\n"
    rc, out, _ = run_auth(tmp_path, {"privateKey": key}, HOSTS="h1", USERNAME="root",
                          KNOWN_HOSTS="h1 ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0\n# comment\n")
    assert rc == 0 and out["SSH_AUTH_METHOD"] == "private-key"
    assert base64.b64decode(out["SSH_SECRET"]).decode() == key
    assert base64.b64decode(out["SSH_KNOWN_HOSTS"]).decode() == "h1 ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0\n"


@pytest.mark.parametrize(
    "keys, inputs, fragment",
    [
        ({"password": "x", "privateKey": "y"}, {"HOSTS": "h", "USERNAME": "u"}, "exactly one"),
        ({}, {"HOSTS": "h", "USERNAME": "u"}, "neither"),
        ({"password": "x"}, {"HOSTS": "", "USERNAME": "u"}, "hosts is required"),
        ({"password": "x"}, {"HOSTS": "bad_host!", "USERNAME": "u"}, "not a host name"),
        ({"password": "x"}, {"HOSTS": "a=h1 a=h2", "USERNAME": "u"}, "twice"),
        ({"password": "x"}, {"HOSTS": "h:70000", "USERNAME": "u"}, "port outside"),
        ({"password": "x"}, {"HOSTS": "h", "USERNAME": "-oProxyCommand=x"}, "username"),
        ({"password": "x"}, {"HOSTS": "h", "USERNAME": "u", "SUDO": "maybe"}, "sudo"),
        ({"password": "x"}, {"HOSTS": "h", "USERNAME": "u", "KNOWN_HOSTS": "onlyhost"}, "knownHosts"),
        ({"privateKey": "not a key"}, {"HOSTS": "h", "USERNAME": "u"}, "not a private key"),
        ({"privateKey": "-----BEGIN ENCRYPTED PRIVATE KEY-----\nAAAA\n-----END ENCRYPTED PRIVATE KEY-----"},
         {"HOSTS": "h", "USERNAME": "u"}, "encrypted"),
    ],
)
def test_auth_refuses(tmp_path, keys, inputs, fragment):
    rc, _, err = run_auth(tmp_path, keys, **inputs)
    assert rc == 1 and err["code"] == "invalid_input" and fragment in err["message"]


def test_auth_refuses_encrypted_openssh_key(tmp_path):
    blob = b"openssh-key-v1\x00" + (10).to_bytes(4, "big") + b"aes256-ctr" + b"rest"
    key = "-----BEGIN OPENSSH PRIVATE KEY-----\n" + base64.b64encode(blob).decode() + "\n-----END OPENSSH PRIVATE KEY-----"
    rc, _, err = run_auth(tmp_path, {"privateKey": key}, HOSTS="h", USERNAME="u")
    assert rc == 1 and "encrypted" in err["message"]


# ------------------------------------------------------------------------------------- sshexec


def env_for(method="password", secret=SECRET, hosts="h1=10.0.0.5:22", sudo="false", known=""):
    env = {"SSH_HOSTS": hosts, "SSH_USER": "svc-runwhen", "SSH_AUTH_METHOD": method, "SSH_SECRET": secret, "SSH_SUDO": sudo,
           "PATH": os.environ.get("PATH", "")}
    if known:
        env["SSH_KNOWN_HOSTS"] = known
    return env


def test_pick():
    hosts = sshexec.parse_hosts("a=10.0.0.1:22,b=[fd00::1]:2222")
    assert sshexec.pick(hosts, "b") == ("b", "fd00::1", 2222)
    with pytest.raises(sshexec.WrapperError, match="2 hosts"):
        sshexec.pick(hosts, "")
    with pytest.raises(sshexec.WrapperError, match="no host named c"):
        sshexec.pick(hosts, "c")
    assert sshexec.pick(hosts[:1], "") == ("a", "10.0.0.1", 22)


def test_ssh_argv_password_keeps_the_secret_out(tmp_path):
    argv, child, unverified = sshexec.ssh_argv(env_for(), "h1", True, 7, "dmesg --time-format=iso", str(tmp_path))
    assert SECRET not in " ".join(argv)
    assert argv[-3:] == ["--", "10.0.0.5", "dmesg --time-format=iso"]
    assert "StrictHostKeyChecking=accept-new" in argv and "ConnectTimeout=7" in argv and "-F" in argv
    assert child["SSH_ASKPASS_REQUIRE"] == "force"
    askpass = Path(child["SSH_ASKPASS"]).read_text()
    assert SECRET not in askpass and "$SSH_SECRET" in askpass
    assert stat.S_IMODE(os.stat(child["SSH_ASKPASS"]).st_mode) == 0o700
    assert unverified is not None


def test_ssh_argv_key_sudo_and_pinned(tmp_path):
    key = base64.b64encode(b"-----BEGIN OPENSSH PRIVATE KEY-----\nAAAA\n-----END OPENSSH PRIVATE KEY-----").decode()
    known = base64.b64encode(b"10.0.0.5 ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0\n").decode()
    argv, child, unverified = sshexec.ssh_argv(env_for("private-key", key, sudo="true", known=known), "", True, 10,
                                               "ovs-vsctl show", str(tmp_path))
    assert argv[-1] == "sudo -n -- ovs-vsctl show"
    assert "StrictHostKeyChecking=yes" in argv and "BatchMode=yes" in argv and unverified is None
    key_path = argv[argv.index("-i") + 1]
    assert stat.S_IMODE(os.stat(key_path).st_mode) == 0o600 and key not in " ".join(argv)
    argv, _, _ = sshexec.ssh_argv(env_for(sudo="true"), "", False, 10, "uname -a", str(tmp_path))
    assert argv[-1] == "uname -a"


def test_fingerprint_matches_ssh_keygen_format():
    blob = b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20" + bytes(range(32))
    line = "[localhost]:2216 ssh-ed25519 " + base64.b64encode(blob).decode()
    [(kind, fp)] = sshexec.fingerprints(line)
    assert kind == "ED25519" and fp.startswith("SHA256:") and not fp.endswith("=")


def fake_ssh(tmp_path, body):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    script = bindir / "ssh"
    script.write_text("#!/bin/sh\n" + body)
    script.chmod(0o755)
    return str(bindir) + os.pathsep + os.environ.get("PATH", "")


def test_main_runs_ssh_and_reports_unverified_key(tmp_path, capfd):
    # a fake ssh that writes a host key into the known_hosts file it was given, like accept-new does
    blob = base64.b64encode(b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20" + bytes(32)).decode()
    path = fake_ssh(tmp_path, f"""for a in "$@"; do case "$a" in UserKnownHostsFile=*) f="${{a#UserKnownHostsFile=}}";; esac; done
echo "h ssh-ed25519 {blob}" > "$f"
echo "ran: $*"
exit 3
""")
    env = env_for()
    env["PATH"] = path
    rc = sshexec.main(["probe", "h1", "user", "5", "id"], env)
    out, err = capfd.readouterr()
    assert rc == 3 and "ran: " in out and SECRET not in out
    assert "linux-ssh: config auth=password sudo=off hostkeys=unverified" in err
    assert "linux-ssh: host key not verified: ED25519 SHA256:" in err


def test_main_hosts_and_wrapper_errors(capfd):
    assert sshexec.main(["hosts"], env_for(hosts="a=h:22,b=h2:22")) == 0
    assert capfd.readouterr().out == "a\nb\n"
    assert sshexec.main(["run", "zz", "user", "5", "id"], env_for()) == 254
    assert "linux-ssh: not_found: the connection has no host named zz" in capfd.readouterr().err
    env = env_for()
    env["PATH"] = "/nonexistent"
    assert sshexec.main(["run", "", "user", "5", "id"], env) == 254
    assert "linux-ssh: dependency:" in capfd.readouterr().err


def test_fixture_record_and_replay(tmp_path, capfd):
    path = fake_ssh(tmp_path, 'echo "GPU 0: NVIDIA B200"\n')
    log = tmp_path / "log"
    env = env_for()
    env.update(PATH=path, RW_SHIM_MODE="record", RW_SHIM_LOG=str(log))
    assert sshexec.main(["run", "h1", "user", "10", "nvidia-smi -L"], env) == 0
    capfd.readouterr()
    [call] = [json.loads(line) for line in log.read_text().splitlines()]
    assert call["argv"] == ["linux-ssh", "run", "h1", "user", "10", "nvidia-smi -L"]
    assert call["stdout"] == "GPU 0: NVIDIA B200\n" and SECRET not in json.dumps(call)

    calls = tmp_path / "calls.json"
    calls.write_text(json.dumps([call]))
    replay = {"RW_SHIM_MODE": "replay", "RW_SHIM_CALLS": str(calls), "RW_SHIM_STATE": str(tmp_path / "state"),
              "RW_SHIM_MISMATCH": str(tmp_path / "mismatch")}
    assert sshexec.main(["run", "h1", "user", "10", "nvidia-smi -L"], replay) == 0   # no credential needed
    assert capfd.readouterr().out == "GPU 0: NVIDIA B200\n"
    assert sshexec.main(["run", "h1", "user", "10", "nvidia-smi -L"], replay) == sshexec.MISMATCH_EXIT
    assert "E_FIXTURE_MISMATCH: expected no further call" in capfd.readouterr().err
    assert json.loads((tmp_path / "mismatch").read_text().splitlines()[0])["index"] == 1


def test_stub_runs_sshexec_from_the_environment(tmp_path):
    """The static argv the tasks use really reaches sshexec.py through LINUX_SSH_EXEC."""
    from linux_ssh import ssh

    env = {**env_for(hosts="a=h:22"), "LINUX_SSH_EXEC": ssh.EXEC}
    done = subprocess.run(ssh.hosts_argv(), env=env, capture_output=True, text=True)
    assert done.returncode == 0 and done.stdout == "a\n"
    assert ssh.EXEC.startswith(str(ROOT)) and sys.executable
