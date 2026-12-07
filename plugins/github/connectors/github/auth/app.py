"""Mint short-lived GitHub App credentials on the runner from a private-key reference."""

import base64
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

API = "https://api.github.com"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def inputs(env):
    identity = json.loads(env.get("RW_AUTH_INPUT_EVENT_IDENTITY", "{}"))
    app = env.get("RW_AUTH_INPUT_APP_ID", "")
    installation = env.get("RW_AUTH_INPUT_INSTALLATION_ID", "")
    if not isinstance(identity, dict) or any(
        not re.fullmatch(r"[1-9][0-9]{0,19}", str(v))
        for v in (app, installation, identity.get("authority", ""), identity.get("botUserId", ""))
    ):
        raise ValueError("Configure numeric App, installation and bot IDs")
    if identity["authority"] != installation:
        raise ValueError("Installation and event authority must match")
    key = Path(env["RW_AUTH_REF_DIR"]) / "privateKey"
    if key.stat().st_size > 32768 or not key.read_bytes().startswith(
        (b"-----BEGIN RSA PRIVATE KEY-----", b"-----BEGIN PRIVATE KEY-----")
    ):
        raise ValueError("Expected an RSA PEM private-key reference")
    return app, installation, identity, key


def b64(value):
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode()


def jwt(app, key, now):
    content = (
        b64(b'{"alg":"RS256","typ":"JWT"}')
        + "."
        + b64(
            json.dumps(
                {"iat": now - 60, "exp": now + 540, "iss": app}, separators=(",", ":")
            ).encode()
        )
    )
    result = subprocess.run(
        ["openssl", "dgst", "-sha256", "-sign", str(key)],
        input=content.encode(),
        capture_output=True,
        check=False,
        timeout=10,
    )
    if result.returncode or not result.stdout:
        raise ValueError("RSA signing unavailable or private key invalid")
    return content + "." + b64(result.stdout)


def request(path, token, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = Request(
        API + path,
        data=data,
        headers={
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2026-03-10",
            "Content-Type": "application/json",
        },
    )
    if token:
        req.add_header("Authorization", "Bearer " + token)
    with build_opener(NoRedirect()).open(req, timeout=20) as response:
        raw = response.read(2_000_001)
        if len(raw) > 2_000_000:
            raise ValueError("GitHub authentication response exceeds limit")
        result = json.loads(raw)
        if not isinstance(result, dict):
            raise TypeError("GitHub authentication response is not an object")
        return result


def build(env):
    app, installation, identity, key = inputs(env)
    app_jwt = jwt(app, key, int(time.time()))
    info = request("/app", app_jwt)
    if str(info.get("id")) != app or not re.fullmatch(r"[a-zA-Z0-9-]{1,100}", info.get("slug", "")):
        raise ValueError("GitHub App identity differs from configuration")
    bot_login = info["slug"] + "[bot]"
    status, token = "active", ""
    try:
        install = request("/app/installations/" + installation, app_jwt)
        if str(install.get("id")) != installation or str(install.get("app_id")) != app:
            raise ValueError("GitHub installation belongs to another App")
        if install.get("suspended_at"):
            status = "suspended"
        else:
            token = request(
                "/app/installations/" + installation + "/access_tokens", app_jwt, {}
            ).get("token", "")
            if not token or any(c in token for c in "\r\n\x00"):
                raise ValueError("GitHub installation token unavailable")
    except HTTPError as exc:
        if exc.code not in (401, 403, 404):
            raise
        # App-authenticated delivery reads still process deletion/suspension receipts.
        status = "unavailable"
    # A public bot account read verifies the immutable bot ID, rather than trusting configured echo identity.
    bot = request("/users/" + info["slug"] + "%5Bbot%5D", token or None)
    if str(bot.get("id")) != identity["botUserId"] or bot.get("login") != bot_login:
        raise ValueError("GitHub bot identity differs from configuration")
    return [
        ("GITHUB_APP_JWT", app_jwt),
        ("GITHUB_INSTALLATION_TOKEN", token),
        ("GITHUB_INSTALLATION_ID", installation),
        ("GITHUB_APP_ID", app),
        ("GITHUB_BOT_USER_ID", identity["botUserId"]),
        ("GITHUB_BOT_LOGIN", bot_login),
        ("GITHUB_INSTALLATION_STATUS", status),
    ]


def main(env=None):
    env = os.environ if env is None else env
    try:
        pairs = build(env)
        descriptor = os.open(env["RW_AUTH_OUT_ENV"], os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w") as output:
            os.fchmod(output.fileno(), 0o600)
            output.write("".join(f"{k}={v}\n" for k, v in pairs))
    except (KeyError, TypeError, ValueError, OSError, UnicodeError, subprocess.SubprocessError):
        if env.get("RW_AUTH_OUT_ERROR"):
            Path(env["RW_AUTH_OUT_ERROR"]).write_text(
                json.dumps(
                    {
                        "code": "permission_denied",
                        "message": "GitHub App authentication failed; verify key, installation and identity",
                    }
                )
                + "\n"
            )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
