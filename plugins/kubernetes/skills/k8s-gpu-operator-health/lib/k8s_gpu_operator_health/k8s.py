"""kubectl access for this skill's scripts: run, classify a failure as a D64 code, parse JSON."""

import json
import subprocess

from k8s_gpu_operator_health.errors import RwError

MESSAGE_LIMIT = 1024

# (code, substrings of lower-cased stderr); first match wins.
_CLASSES = (
    (
        "permission_denied",
        ("forbidden", "cannot get", "cannot list", "cannot watch", "cannot create", "unauthorized"),
    ),
    ("dependency", ("the server doesn't have a resource type", "executable file not found")),
    ("not_found", ("notfound", "not found")),
    (
        "unreachable",
        (
            "unable to connect",
            "i/o timeout",
            "connection refused",
            "no such host",
            "x509",
            "tls:",
            "tls handshake",
        ),
    ),
    ("timeout", ("deadline exceeded",)),
    ("rate_limited", ("429", "too many requests")),
)


def classify(returncode, stderr):
    """D64 error code for a failed kubectl call."""
    text = (stderr or "").lower()
    if returncode == 124:
        return "timeout"
    if returncode == 127:
        return "dependency"
    for code, needles in _CLASSES:
        if any(n in text for n in needles):
            return code
    return "internal"


def error_text(result):
    """stderr without kubectl's leading `Warning:` lines, cut to MESSAGE_LIMIT."""
    stderr = (result.stderr or "").strip()
    lines = [x for x in stderr.splitlines() if not x.startswith("Warning:")]
    return ("\n".join(lines).strip() or stderr)[:MESSAGE_LIMIT]


def failure(argv, result):
    """The RwError for a failed command, with a D64 code from its stderr. Only argv[0] is named:
    an exec command line is never echoed."""
    return RwError(
        classify(result.returncode, result.stderr),
        f"{argv[0]} exited {result.returncode}: {error_text(result)}",
    )


def run_unchecked(ctx, argv, timeout=None):
    """`ctx.run(argv)` returning the finished process whatever its exit code (`check=False`: this
    skill classifies the failure itself). A call over `timeout` seconds is a timeout RwError."""
    kwargs = {"check": False}
    if timeout is not None:
        kwargs["timeout"] = timeout
    try:
        return ctx.run(argv, **kwargs)
    except subprocess.TimeoutExpired:
        raise RwError("timeout", f"{argv[0]} did not finish within {timeout:g}s") from None


def run_checked(ctx, argv, timeout=None):
    """`run_unchecked`, raising RwError with a D64 code when the command failed."""
    result = run_unchecked(ctx, argv, timeout)
    if result.returncode:
        raise failure(argv, result)
    return result


def kubectl_json(ctx, *args):
    """`kubectl <args> -o json`, parsed. A failed call raises RwError and never turns into data;
    output that is not JSON is `internal`."""
    result = run_checked(ctx, ["kubectl", *args, "-o", "json"])
    try:
        return json.loads(result.stdout)
    except ValueError as exc:
        raise RwError("internal", f"kubectl returned output that is not JSON: {exc}") from None


def scoped(ctx, scope, hint, read, missing_ok=False, absent_ok=False):
    """Run `read()` for a part of the result the rest can do without: (value, state).

    state is 'ok'; 'not_found' (with `missing_ok`); 'absent' (with `absent_ok`: the cluster has no
    such resource type, i.e. the CRD is not installed); or 'denied' (forbidden: reported with
    `ctx.error` as permission_denied for `scope`, value None). Every other failure raises.
    """
    try:
        return read(), "ok"
    except RwError as exc:
        if exc.code == "not_found" and missing_ok:
            return None, "not_found"
        if exc.code == "dependency" and absent_ok:
            return None, "absent"
        if exc.code == "permission_denied":
            ctx.error(
                "permission_denied",
                f"not allowed to read {scope}: {exc.message}"[:MESSAGE_LIMIT],
                scope=scope,
                hint=hint,
            )
            return None, "denied"
        raise
