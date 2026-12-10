"""api-call: one allow-listed read method of the Zabbix API with any parameters, bounded. The
explore task.

The allow-list is here in code, not in an input: only methods that read monitoring data or
configuration. Nothing that writes, and nothing that reads users, tokens, roles, media types,
user macros, scripts or authentication settings. Fields that can hold a secret (IPMI and item
passwords, SNMPv3 passphrases, PSKs, ...) are masked in every answer.
"""

import json
import re

from . import client
from .errors import RwError

ALLOWED = frozenset(
    {
        "apiinfo.version",
        "action.get",
        "alert.get",
        "auditlog.get",
        "correlation.get",
        "dashboard.get",
        "dhost.get",
        "discoveryrule.get",
        "drule.get",
        "dservice.get",
        "event.get",
        "graph.get",
        "graphitem.get",
        "hanode.get",
        "history.get",
        "host.get",
        "hostgroup.get",
        "hostinterface.get",
        "hostprototype.get",
        "httptest.get",
        "item.get",
        "itemprototype.get",
        "maintenance.get",
        "map.get",
        "problem.get",
        "proxy.get",
        "service.get",
        "sla.get",
        "sla.getsli",
        "template.get",
        "templatedashboard.get",
        "templategroup.get",
        "trend.get",
        "trigger.get",
        "triggerprototype.get",
        "valuemap.get",
    }
)
# Methods whose answer grows with time: api-call adds `limit` when the caller did not.
UNBOUNDED = frozenset({"alert.get", "auditlog.get", "event.get", "history.get", "problem.get", "trend.get"})
DEFAULT_LIMIT = 1000
SECRET_FIELDS = frozenset(
    {
        "authpassphrase",
        "community",
        "ipmi_password",
        "passwd",
        "password",
        "privatekey",
        "privpassphrase",
        "psk",
        "snmpv3_authpassphrase",
        "snmpv3_privpassphrase",
        "ssl_key_password",
        "tls_psk",
        "tls_psk_identity",
    }
)
MASK = "******"
_METHOD = re.compile(r"^[a-z]+\.[a-z]+$")
DENIED_HINT = (
    "api-call runs read methods only: apiinfo.version and the .get methods of hosts, host groups, "
    "templates, items, triggers, problems, events, history, trends, alerts, maintenance, services, "
    "SLAs, web scenarios, graphs, discovery, proxies, maps, dashboards and the audit log"
)


def normalize(method):
    method = str(method or "").strip()
    lowered = method.lower()
    if not _METHOD.match(lowered) or lowered not in ALLOWED:
        raise RwError("invalid_input", f"method {method!r} is not allowed: {DENIED_HINT}")
    return lowered


def clean_params(method, params):
    """(params, added): the parameters to send, and whether `limit` was added."""
    if params is None or params == []:
        params = {}
    if not isinstance(params, dict):
        raise RwError("invalid_input", "params must be an object of method parameters")
    if "auth" in params or "sessionid" in params or "token" in params:
        raise RwError("invalid_input", "params may not carry a credential")
    if method == "apiinfo.version":
        return [], False
    out = dict(params)
    added = False
    if method in UNBOUNDED and "limit" not in out and not out.get("countOutput"):
        out["limit"] = DEFAULT_LIMIT
        added = True
    return out, added


def mask(value):
    """`value` with every secret-bearing field's value replaced by MASK, at any depth."""
    if isinstance(value, dict):
        return {k: (MASK if str(k).lower() in SECRET_FIELDS and v not in ("", None) else mask(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [mask(v) for v in value]
    return value


def _size(value):
    return len(json.dumps(value, separators=(",", ":")))


def bound(result, max_bytes):
    """(result, omitted): a list result cut from the end to about `max_bytes` of JSON, with the
    number of dropped items; an object result has its longest lists cut the same way."""
    if _size(result) <= max_bytes:
        return result, 0
    if isinstance(result, list):
        items = list(result)
        dropped = 0
        while items and _size(items) > max_bytes:
            drop = max(1, len(items) // 4)
            items = items[:-drop]
            dropped += drop
        return items, dropped
    if isinstance(result, dict):
        doc = dict(result)
        dropped = 0
        for key in sorted((k for k, v in doc.items() if isinstance(v, list)), key=lambda k: -len(doc[k])):
            items = list(doc[key])
            while items and _size(doc) > max_bytes:
                drop = max(1, len(items) // 4)
                items = items[:-drop]
                dropped += drop
                doc[key] = items
        if _size(doc) <= max_bytes:
            return doc, dropped
    raise RwError("invalid_input", f"the answer is larger than maxBytes ({max_bytes}); narrow `output` or add `limit`")


def api_call(ctx, method, params, max_bytes):
    method = normalize(method)
    sent, added = clean_params(method, params)
    result = client.call(ctx, method, sent, auth=method != "apiinfo.version")
    result, omitted = bound(mask(result), max_bytes)
    out = {"method": method, "truncated": bool(omitted), "omitted": omitted, "result": result}
    if added:
        out["note"] = f"limit {DEFAULT_LIMIT} was added: pass limit (or countOutput) to change it"
    return out
