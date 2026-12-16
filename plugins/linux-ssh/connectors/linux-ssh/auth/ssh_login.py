"""Auth script for the `password` and `private-key` methods of the linux-ssh connector (D67, F7).

Runs in the executor before the task script. It turns the credential reference (one key: the
account's `password`, or its `privateKey`, the OpenSSH or PEM private key file) and the
connection's inputs into the `linux-ssh/ssh-login` environment, by writing `NAME=value` lines to
$RW_AUTH_OUT_ENV:

    SSH_HOSTS        the hosts, normalized to name=host:port entries joined by commas
    SSH_USER         the account (input username)
    SSH_AUTH_METHOD  password | private-key (from the key the reference holds)
    SSH_SECRET       the password, or the private key file base64-encoded (one line)
    SSH_KNOWN_HOSTS  the knownHosts input base64-encoded, when it is given
    SSH_SUDO         true | false (input sudo)

Inputs ($RW_AUTH_INPUT_<NAME>):
- hosts (required): entries separated by commas, spaces or newlines, each `[name=]host[:port]`,
  host a DNS name, an IPv4 address or `[IPv6]`. `name` is the host's resource name (one path
  segment, e.g. osl1-r07-gpu01); without it the entry as written is the name. At most 1000.
- port (default 22): the port of an entry that names none.
- username (required): the account every host is reached as.
- knownHosts (optional): known_hosts lines (`ssh-keyscan <host>` prints them) for every host;
  without them a host's key is accepted unverified on each connection (tasks report it).
- sudo (default false): run the commands that need root with `sudo -n` (the account is not root
  and has a NOPASSWD sudoers entry for them).

On a bad reference or input it writes one `{code, message}` JSON line to $RW_AUTH_OUT_ERROR and
exits 1. It never prints the password or the key, and no message it writes contains them.
"""

import base64
import binascii
import ipaddress
import json
import os
import re
import sys

KEYS = ("password", "privateKey")
MAX_HOSTS = 1000
DEFAULT_PORT = 22
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
DNS = re.compile(r"^(?=.{1,253}$)[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*\.?$")
USER = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.@+-]{0,127}$")
ENTRY = re.compile(r"^(?:(?P<name>[^=\s]+)=)?(?P<host>\[[^\]]+\]|[^:\[\]\s]+)(?::(?P<port>\d{1,5}))?$")


class AuthError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def read_reference(ref_dir):
    """(method, secret text) from the one key the reference holds."""
    if not ref_dir or not os.path.isdir(ref_dir):
        raise AuthError("invalid_input", "the credential reference was not materialized")
    present = [k for k in KEYS if os.path.exists(os.path.join(ref_dir, k))]
    if len(present) != 1:
        raise AuthError(
            "invalid_input",
            "the credential reference must hold exactly one of the keys password or privateKey"
            + (f"; it holds {', '.join(present)}" if present else "; it holds neither"),
        )
    key = present[0]
    try:
        with open(os.path.join(ref_dir, key), encoding="utf-8", newline="") as handle:
            text = handle.read()
    except (OSError, UnicodeDecodeError):
        raise AuthError("invalid_input", f"the credential key {key} cannot be read as text") from None
    if key == "password":
        if text.endswith("\r\n"):
            text = text[:-2]
        elif text.endswith("\n"):
            text = text[:-1]
        if not text:
            raise AuthError("invalid_input", "the credential key password is empty")
        if any(c in text for c in "\r\n\x00"):
            raise AuthError("invalid_input", "the credential key password must be a single line")
        return "password", text
    return "private-key", check_private_key(text)


def check_private_key(text):
    """The key file's text, refused when it is not an unencrypted private key."""
    body = text.strip()
    m = re.match(r"^-----BEGIN ([A-Z0-9 ]*PRIVATE KEY)-----\s*(.*?)\s*-----END \1-----$", body, re.S)
    if not m:
        raise AuthError("invalid_input", "the credential key privateKey is not a private key file (-----BEGIN ... PRIVATE KEY-----)")
    if "ENCRYPTED" in m.group(1) or "Proc-Type: 4,ENCRYPTED" in body:
        raise AuthError("invalid_input", "the private key is encrypted; store a key without a passphrase (ssh-keygen -p)")
    if m.group(1) == "OPENSSH PRIVATE KEY":
        try:
            blob = base64.b64decode("".join(m.group(2).split()), validate=True)
        except (binascii.Error, ValueError):
            raise AuthError("invalid_input", "the OpenSSH private key is not valid base64") from None
        magic = b"openssh-key-v1\x00"
        if not blob.startswith(magic) or len(blob) < len(magic) + 4:
            raise AuthError("invalid_input", "the OpenSSH private key is malformed")
        size = int.from_bytes(blob[len(magic): len(magic) + 4], "big")
        cipher = blob[len(magic) + 4: len(magic) + 4 + size]
        if cipher != b"none":
            raise AuthError("invalid_input", "the private key is encrypted; store a key without a passphrase (ssh-keygen -p)")
    return body + "\n"


def parse_hosts(text, default_port):
    """[(name, host, port)] from the hosts input."""
    entries = [e for e in re.split(r"[\s,]+", text or "") if e]
    if not entries:
        raise AuthError("invalid_input", "input hosts is required: one or more host names or addresses")
    if len(entries) > MAX_HOSTS:
        raise AuthError("invalid_input", f"input hosts lists more than {MAX_HOSTS} hosts")
    out, seen = [], set()
    for entry in entries:
        m = ENTRY.match(entry)
        if not m:
            raise AuthError("invalid_input", f"hosts entry {entry!r} is not [name=]host[:port]")
        host, port = m.group("host"), m.group("port")
        if host.startswith("["):
            try:
                ipaddress.IPv6Address(host[1:-1].split("%")[0])
            except ValueError:
                raise AuthError("invalid_input", f"hosts entry {entry!r} has an invalid IPv6 address") from None
        elif not DNS.match(host):
            raise AuthError("invalid_input", f"hosts entry {entry!r} is not a host name or address")
        port_n = int(port) if port else default_port
        if not 1 <= port_n <= 65535:
            raise AuthError("invalid_input", f"hosts entry {entry!r} has a port outside 1-65535")
        name = m.group("name") or (host + (f":{port}" if port else ""))
        if m.group("name") and not NAME.match(name):
            raise AuthError("invalid_input", f"host name {name!r} must be letters, digits, '.', '_' or '-'")
        if name in seen:
            raise AuthError("invalid_input", f"input hosts names {name} twice")
        seen.add(name)
        out.append((name, host[1:-1] if host.startswith("[") else host, port_n))
    return out


def read_bool(value, name):
    text = (value or "").strip().lower()
    if text in ("", "false", "0", "no"):
        return False
    if text in ("true", "1", "yes"):
        return True
    raise AuthError("invalid_input", f"input {name} must be true or false")


def known_hosts(text):
    lines = []
    for raw in (text or "").replace("\r", "").split("\n"):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if len(line.split()) < 3:
            raise AuthError("invalid_input", "every knownHosts line must be `<host> <key type> <key>` (ssh-keyscan output)")
        lines.append(line)
    return "\n".join(lines) + "\n" if lines else ""


def build(env):
    """The linux-ssh/ssh-login environment as an ordered list of (NAME, value)."""
    port_text = (env.get("RW_AUTH_INPUT_PORT") or "").strip() or str(DEFAULT_PORT)
    if not port_text.isdigit() or not 1 <= int(port_text) <= 65535:
        raise AuthError("invalid_input", "input port must be an integer from 1 to 65535")
    hosts = parse_hosts(env.get("RW_AUTH_INPUT_HOSTS"), int(port_text))
    user = (env.get("RW_AUTH_INPUT_USERNAME") or "").strip()
    if not USER.match(user):
        raise AuthError("invalid_input", "input username is required and must be an account name")
    sudo = read_bool(env.get("RW_AUTH_INPUT_SUDO"), "sudo")
    known = known_hosts(env.get("RW_AUTH_INPUT_KNOWN_HOSTS"))
    method, secret = read_reference(env.get("RW_AUTH_REF_DIR"))
    if method == "private-key":
        secret = base64.b64encode(secret.encode("utf-8")).decode("ascii")
    pairs = [
        ("SSH_HOSTS", ",".join(f"{n}=[{h}]:{p}" if ":" in h else f"{n}={h}:{p}" for n, h, p in hosts)),
        ("SSH_USER", user),
        ("SSH_AUTH_METHOD", method),
        ("SSH_SECRET", secret),
        ("SSH_SUDO", "true" if sudo else "false"),
    ]
    if known:
        pairs.append(("SSH_KNOWN_HOSTS", base64.b64encode(known.encode("utf-8")).decode("ascii")))
    return pairs


def main(env=None):
    env = os.environ if env is None else env
    try:
        pairs = build(env)
        out = env.get("RW_AUTH_OUT_ENV")
        if not out:
            raise AuthError("internal", "RW_AUTH_OUT_ENV is not set")
        with open(out, "w", encoding="utf-8") as handle:
            handle.writelines(f"{name}={value}\n" for name, value in pairs)
    except AuthError as exc:
        target = env.get("RW_AUTH_OUT_ERROR")
        if target:
            with open(target, "w", encoding="utf-8") as handle:
                handle.write(json.dumps({"code": exc.code, "message": exc.message}) + "\n")
        print(f"auth/ssh_login.py: {exc.message}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
