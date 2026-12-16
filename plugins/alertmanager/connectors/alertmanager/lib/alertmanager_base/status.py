"""Status (API v2): the cluster, version and uptime, the running configuration and the receivers.

https://github.com/prometheus/alertmanager/blob/main/api/v2/openapi.yaml (getStatus, getReceivers)
Alertmanager prints secrets in the configuration as <secret> itself, so the text is returned as it
comes, in an artifact capped at MAX_CONFIG bytes.
"""

import hashlib

from . import client
from .errors import RwError
from .util import iso_text

MAX_CONFIG = 1024 * 1024


def get_status(ctx):
    """(status output, configuration text)."""
    doc = client.get(ctx, "status")
    if not isinstance(doc, dict):
        raise RwError("internal", "Alertmanager's status answer is not an object")
    cluster = doc.get("cluster") if isinstance(doc.get("cluster"), dict) else {}
    version = doc.get("versionInfo") if isinstance(doc.get("versionInfo"), dict) else {}
    config = ((doc.get("config") or {}).get("original")) if isinstance(doc.get("config"), dict) else None
    config = config if isinstance(config, str) else ""
    receivers = []
    try:
        listed = client.get(ctx, "receivers")
        receivers = sorted(r.get("name") for r in listed or [] if isinstance(r, dict) and r.get("name"))
    except RwError as exc:
        if exc.code not in ("permission_denied", "not_found"):
            raise
        ctx.error(exc.code, f"the receivers are not readable: {exc}", scope="receivers")
    peers = [p for p in cluster.get("peers") or [] if isinstance(p, dict)]
    raw = config.encode("utf-8")
    out = {
        "cluster": {
            "name": cluster.get("name") or "",
            "status": cluster.get("status") or "",
            "peers": len(peers),
            "peerAddresses": sorted(p.get("address") or "" for p in peers),
        },
        "version": {k: version[k] for k in ("version", "revision", "branch", "buildDate", "goVersion")
                    if isinstance(version.get(k), str)},
        "uptime": iso_text(doc.get("uptime")),
        "configSha256": hashlib.sha256(raw).hexdigest(),
        "configBytes": len(raw),
        "configTruncated": len(raw) > MAX_CONFIG,
        "receivers": receivers,
    }
    return out, raw[:MAX_CONFIG].decode("utf-8", "ignore")
