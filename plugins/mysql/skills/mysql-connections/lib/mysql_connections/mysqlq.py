"""Run named read-only queries in one MySQL session and print the answers as one JSON object.

    python3 -I mysqlq.py '{"connectTimeout": 10, "statementTimeoutMs": 30000, "queries": [{"name": "x", "sql": "..."}]}'

Run by db.py through `sh -c` with this file's path in MYSQL_QUERY_EXEC, so the task's argv never holds a host, user
or password. The connection comes from the materialized credential:

    MYSQL_HOST MYSQL_PORT MYSQL_USER MYSQL_PASSWORD MYSQL_DATABASE (optional) MYSQL_SSL_MODE (disabled|preferred|required)

PyMySQL: caching_sha2_password (MySQL 8's default; over TLS when the server has no cached entry for the account) and
mysql_native_password (Aurora MySQL 3's default). The session is made read-only (SET SESSION TRANSACTION READ ONLY)
and every SELECT gets max_execution_time before any query runs. Prints

    {"server": {"version", "tls", "connectionId"}, "results": {name: {"columns": [...], "rows": [[...]]} | {"error": {"code", "message"}}}}

Exit 2 with `mysql-error <number>: <message>` on stderr when the connection fails; exit 3 with `dependency: ...`
when PyMySQL is missing. Standard library and PyMySQL only: `python3 -I` puts nothing else on sys.path. The password
is never printed.

Fixtures. `rwtask test` records and replays only the CLI tools it shims on PATH; this program is not one, so it
speaks the SDK's shim protocol itself, as linux-ssh's sshexec.py does: under RW_SHIM_MODE=record it runs for real and
appends `{argv: [mysql, <request JSON>], rc, stdout, stderr}` to $RW_SHIM_LOG; under RW_SHIM_MODE=replay it reads
nothing from the credential, needs no PyMySQL, and answers from $RW_SHIM_CALLS (the next index from $RW_SHIM_STATE
under a lock; a different argv is a mismatch, appended to $RW_SHIM_MISMATCH, exit 97). RW_* variables never reach a
task outside `rwtask test`.
"""

import datetime
import decimal
import fcntl
import io
import json
import os
import shlex
import ssl
import sys

TOOL = "mysql"
MISMATCH_EXIT = 97


def _value(v):
    if v is None or isinstance(v, (bool, int, float, str)):
        return v
    if isinstance(v, decimal.Decimal):
        return int(v) if v == v.to_integral_value() else float(v)
    if isinstance(v, datetime.datetime):
        return v.strftime("%Y-%m-%d %H:%M:%S") + (f".{v.microsecond:06d}" if v.microsecond else "")
    if isinstance(v, (datetime.date, datetime.time)):
        return v.isoformat()
    if isinstance(v, datetime.timedelta):
        return v.total_seconds()
    if isinstance(v, (bytes, bytearray)):
        return bytes(v).decode("utf-8", "replace")
    return str(v)


def _tls(mode):
    if mode == "disabled":
        return None
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def run(argv):
    try:
        req = json.loads(argv[1])
    except (IndexError, ValueError):
        print("invalid_input: usage: mysqlq.py <request JSON>", file=sys.stderr)
        return 4
    try:
        import pymysql
    except ImportError:
        print("dependency: PyMySQL is not installed in this runtime (universal@1 >= 1.3.0 has it)", file=sys.stderr)
        return 3
    env = os.environ
    mode = (env.get("MYSQL_SSL_MODE") or "required").strip().lower()
    if mode not in ("disabled", "preferred", "required"):
        print(f"invalid_input: MYSQL_SSL_MODE must be disabled, preferred or required, got {mode!r}", file=sys.stderr)
        return 4
    try:
        port = int(env.get("MYSQL_PORT") or 3306)
    except ValueError:
        print("invalid_input: MYSQL_PORT is not a number", file=sys.stderr)
        return 4
    timeout = int(req.get("connectTimeout") or 10)
    stmt_ms = int(req.get("statementTimeoutMs") or 30000)
    try:
        conn = pymysql.connect(host=env.get("MYSQL_HOST") or "localhost", port=port, user=env.get("MYSQL_USER") or "",
                               password=env.get("MYSQL_PASSWORD") or "", database=env.get("MYSQL_DATABASE") or None,
                               connect_timeout=timeout, read_timeout=stmt_ms / 1000 + 5, write_timeout=timeout,
                               ssl=_tls(mode), charset="utf8mb4", autocommit=True, program_name="runwhen")
    except pymysql.err.MySQLError as exc:
        code = exc.args[0] if exc.args and isinstance(exc.args[0], int) else 2003
        msg = exc.args[1] if len(exc.args) > 1 else str(exc)
        print(f"mysql-error {code}: {msg}", file=sys.stderr)
        return 2
    except (OSError, RuntimeError) as exc:      # TLS or socket trouble before the protocol starts
        print(f"mysql-error 2003: {exc}", file=sys.stderr)
        return 2
    sock = getattr(conn, "_sock", None)
    tls = sock.version() if isinstance(sock, ssl.SSLSocket) else None
    if mode == "required" and tls is None:
        print("mysql-error 2026: the server does not offer TLS and sslMode is required", file=sys.stderr)
        return 2
    out = {"server": {"version": conn.get_server_info(), "tls": tls, "connectionId": conn.thread_id()}, "results": {}}
    try:
        with conn.cursor() as cur:
            cur.execute("SET SESSION TRANSACTION READ ONLY")
            try:
                cur.execute(f"SET SESSION max_execution_time = {stmt_ms}")
            except pymysql.err.MySQLError:
                pass      # a server without max_execution_time (MariaDB): read_timeout still bounds the call
            for q in req.get("queries") or []:
                try:
                    cur.execute(q["sql"])
                    cols = [d[0] for d in cur.description or []]
                    rows = [[_value(v) for v in r] for r in cur.fetchall()]
                    out["results"][q["name"]] = {"columns": cols, "rows": rows}
                except pymysql.err.MySQLError as exc:
                    code = exc.args[0] if exc.args and isinstance(exc.args[0], int) else 0
                    out["results"][q["name"]] = {"error": {"code": code, "message": str(exc.args[1] if len(exc.args) > 1 else exc)}}
                    if code in (2006, 2013, 2055):
                        break
    finally:
        try:
            conn.close()
        except Exception:
            pass
    sys.stdout.write(json.dumps(out, sort_keys=True, separators=(",", ":")) + "\n")
    return 0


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
        _append(env.get("RW_SHIM_MISMATCH"), {"index": index,
                                              "expected": (expected.get("argv") or expected.get("type")) if expected else None,
                                              "got": call_argv, "message": problem})
        return MISMATCH_EXIT, b"", f"E_FIXTURE_MISMATCH: {problem}\n".encode()
    return int(expected.get("rc", 0)), expected.get("stdout", "").encode(), expected.get("stderr", "").encode()


def execute(argv):
    """(exit status, stdout, stderr) of a real run."""
    out, err = io.StringIO(), io.StringIO()
    real_out, real_err = sys.stdout, sys.stderr
    sys.stdout, sys.stderr = out, err
    try:
        rc = run([TOOL, *argv])
    finally:
        sys.stdout, sys.stderr = real_out, real_err
    return rc, out.getvalue().encode(), err.getvalue().encode()


def main(argv=None, env=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    env = dict(os.environ if env is None else env)
    call_argv = [TOOL, *argv]
    mode = env.get("RW_SHIM_MODE")
    if mode == "replay" and env.get("RW_SHIM_CALLS") and env.get("RW_SHIM_STATE"):
        rc, out, err = replay(call_argv, env)
    else:
        rc, out, err = execute(argv)
        if mode == "record":
            _append(env.get("RW_SHIM_LOG"), {"argv": call_argv, "rc": rc, "stdout": out.decode("utf-8", "replace"),
                                             "stderr": err.decode("utf-8", "replace")})
    for stream, data in ((sys.stdout, out), (sys.stderr, err)):
        if data:
            stream.buffer.write(data)
        stream.buffer.flush()
    return rc & 0xFF


if __name__ == "__main__":
    sys.exit(main())
