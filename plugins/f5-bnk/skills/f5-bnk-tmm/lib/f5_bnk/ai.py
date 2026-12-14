"""AI features: InferencePool + F5EPP (F5 Endpoint Picker), the token-counting Gateway annotation and
F5BigAnalyzer.

F5EPP (inference.k8s.f5.com/v1alpha1, plural f5-epps): spec.poolRef, engine vllm|dynamo|sglang, mode,
natsURL (required for dynamo), blockSize, tokenizer, replicas; status conditions Accepted ->
ResolvedRefs -> Programmed -> Available, status.resolved {...}, status.refs {configMap, deployment,
service}. The F5EPP namespace must be listed in CNEInstance.spec.eppNamespaces (or "All").
InferencePool (inference.networking.k8s.io/v1, GAIE 1.4): selector, targetPorts, endpointPickerRef
{name, port.number, failureMode}; status.parents[] per Gateway. Token counting
(how-tos__configure-token-counting-and-enforcement): Gateway spec.infrastructure.annotations
`k8s.f5.com/ai-token-counting`, a comma-separated key=value list; `rate_limits=[{...},...]` is JSON.
"""

import json
import re
from urllib.parse import urlsplit, urlunsplit

from f5_bnk.conditions import conditions, not_true, status_of
from f5_bnk.kube import annotations, meta, pod_ready, selector_matches

INFERENCEPOOLS = "inferencepools.inference.networking.k8s.io"
F5EPPS = "f5-epps.inference.k8s.f5.com"
ANALYZERS = "f5-big-analyzers.k8s.f5net.com"
TOKEN_ANNOTATION = "k8s.f5.com/ai-token-counting"
AI_ANNOTATION = "k8s.f5.com/ai"
ROUTER_ANNOTATION = "k8s.f5.com/ai-llm-router"
SERVICE_SETTINGS = "k8s.f5.com/service-settings"
TOKEN_KEYS = {
    "token_counting", "user_id_source", "user_id_header", "fallback_to_ip", "enforcement",
    "rate_limit_policy", "rate_limit_tokens", "rate_limit_input_tokens", "rate_limit_output_tokens",
    "rate_limit_window", "rate_limits", "concurrent_sessions_limit", "rate_limit_action", "timeout",
    "lifetime", "hsl_publisher", "token_source", "token_estimate_ratio",
}


def safe_url(url):
    """A URL without userinfo (a NATS URL may embed a token: never report it)."""
    if not isinstance(url, str) or not url:
        return url
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    host = parts.hostname or ""
    if parts.port:
        host = f"{host}:{parts.port}"
    return urlunsplit((parts.scheme, host, parts.path, "", ""))


def has_userinfo(url):
    try:
        return bool(isinstance(url, str) and (urlsplit(url).username or urlsplit(url).password))
    except ValueError:
        return False


def epp_view(epp, epp_namespaces):
    ns, name = meta(epp)
    spec = epp.get("spec") or {}
    status = epp.get("status") or {}
    resolved = status.get("resolved") or {}
    conds = conditions(epp)
    allowed = None
    if epp_namespaces is not None:
        allowed = "All" in epp_namespaces or ns in epp_namespaces
    tok = spec.get("tokenizer") or {}
    return {
        "namespace": ns,
        "name": name,
        "pool": (spec.get("poolRef") or {}).get("name"),
        "engine": spec.get("engine"),
        "mode": spec.get("mode") or resolved.get("mode"),
        "natsUrl": safe_url(spec.get("natsURL")),
        "natsUrlHasCredentials": has_userinfo(spec.get("natsURL")),
        "natsRequiredButMissing": spec.get("engine") == "dynamo" and not spec.get("natsURL"),
        "blockSize": spec.get("blockSize") or resolved.get("blockSize"),
        "resolved": {k: (safe_url(v) if k == "natsURL" else v) for k, v in resolved.items()},
        "tokenizer": {"name": tok.get("name"), "source": tok.get("source"),
                      "cacheClaim": tok.get("cacheClaim"), "hfTokenSecret": (tok.get("hfTokenSecret") or {}).get("name")},
        "replicas": status.get("replicas", spec.get("replicas")),
        "readyReplicas": status.get("readyReplicas"),
        "refs": status.get("refs") or {},
        "accepted": status_of(conds, "Accepted"),
        "resolvedRefs": status_of(conds, "ResolvedRefs"),
        "programmed": status_of(conds, "Programmed"),
        "available": status_of(conds, "Available"),
        "conditions": conds,
        "notTrue": not_true(conds),
        "namespaceAllowedByCneInstance": allowed,
    }


def pool_view(pool, epps, pods, services, routes):
    ns, name = meta(pool)
    spec = pool.get("spec") or {}
    picker = spec.get("endpointPickerRef") or {}
    port = picker.get("port")
    picker_port = port.get("number") if isinstance(port, dict) else port
    members = [p for p in pods if meta(p)[0] == ns and selector_matches(spec.get("selector") or {},
                                                                        (p.get("metadata") or {}).get("labels") or {})]
    svc = next((s for s in services if meta(s) == (ns, picker.get("name"))), None)
    svc_ports = [p.get("port") for p in ((svc or {}).get("spec") or {}).get("ports") or []]
    parents = []
    for p in (pool.get("status") or {}).get("parents") or []:
        ref = p.get("parentRef") or {}
        pconds = conditions(p, ("conditions",))
        parents.append({"gateway": f"{ref.get('namespace') or ns}/{ref.get('name')}",
                        "accepted": status_of(pconds, "Accepted"), "resolvedRefs": status_of(pconds, "ResolvedRefs"),
                        "notTrue": not_true(pconds)})
    referencing = []
    for r in routes:
        rns, rname = meta(r)
        for rule in (r.get("spec") or {}).get("rules") or []:
            for b in rule.get("backendRefs") or []:
                if b.get("kind") == "InferencePool" and b.get("name") == name and (b.get("namespace") or rns) == ns:
                    referencing.append(f"{rns}/{rname}")
    my_epps = [e for e in epps if e["namespace"] == ns and e["pool"] == name]
    return {
        "namespace": ns,
        "name": name,
        "selector": spec.get("selector"),
        "targetPorts": [p.get("number") for p in spec.get("targetPorts") or []],
        "endpointPicker": {"service": picker.get("name"), "port": picker_port,
                           "failureMode": picker.get("failureMode") or "FailClose",
                           "serviceExists": svc is not None,
                           "servicePortExposed": (picker_port in svc_ports) if svc is not None else None},
        "endpoints": {"total": len(members), "ready": sum(1 for p in members if pod_ready(p)),
                      "notReady": sorted(meta(p)[1] for p in members if not pod_ready(p))},
        "parents": parents,
        "routes": sorted(set(referencing)),
        "epp": my_epps[0] if my_epps else None,
        "eppCount": len(my_epps),
    }


def parse_kv_list(text):
    """`a=b, c=d, rate_limits=[{...},{...}]` -> ({key: value}, [problems]). Values stay strings except
    rate_limits (JSON)."""
    out, problems = {}, []
    if not isinstance(text, str):
        return out, problems
    s = text.strip()
    i, n = 0, len(s)
    while i < n:
        while i < n and s[i] in " ,\n\t\r":
            i += 1
        if i >= n:
            break
        eq = s.find("=", i)
        if eq < 0:
            problems.append(f"no '=' in {s[i:i + 60]!r}")
            break
        k = s[i:eq].strip()
        j = eq + 1
        while j < n and s[j] in " \t":
            j += 1
        if j < n and s[j] == "[":
            depth, end = 0, j
            while end < n:
                if s[end] == "[":
                    depth += 1
                elif s[end] == "]":
                    depth -= 1
                    if depth == 0:
                        break
                end += 1
            raw = s[j:end + 1]
            try:
                out[k] = json.loads(raw)
            except ValueError as exc:
                out[k] = raw
                problems.append(f"{k}: not JSON ({exc})")
            i = end + 1
        else:
            end = s.find(",", j)
            end = n if end < 0 else end
            out[k] = s[j:end].strip()
            i = end + 1
    return out, problems


def token_counting_view(gateway, hsl_pool_ids):
    ns, name = meta(gateway)
    infra_ann = (((gateway.get("spec") or {}).get("infrastructure") or {}).get("annotations")) or {}
    raw = infra_ann.get(TOKEN_ANNOTATION) or annotations(gateway).get(TOKEN_ANNOTATION)
    view = {"gateway": f"{ns}/{name}", "annotated": raw is not None, "onInfrastructure": TOKEN_ANNOTATION in infra_ann}
    if raw is None:
        view.update({"enabled": False})
        return view
    kv, problems = parse_kv_list(raw)
    unknown = sorted(k for k in kv if k not in TOKEN_KEYS)
    hsl = kv.get("hsl_publisher")
    limits = kv.get("rate_limits") if isinstance(kv.get("rate_limits"), list) else []
    view.update({
        "enabled": kv.get("token_counting") == "enabled",
        "userIdSource": kv.get("user_id_source", "api_key"),
        "userIdHeader": kv.get("user_id_header", "Authorization"),
        "fallbackToIp": kv.get("fallback_to_ip", "true") == "true",
        "enforcement": kv.get("enforcement", "disabled") == "enabled",
        "policy": kv.get("rate_limit_policy"),
        "action": kv.get("rate_limit_action", "drop"),
        "limits": [{"model": r.get("model"), "tokens": r.get("tokens"), "in": r.get("in"), "out": r.get("out"),
                    "window": r.get("window")} for r in limits if isinstance(r, dict)],
        "rateLimitTokens": kv.get("rate_limit_tokens"),
        "rateLimitWindow": kv.get("rate_limit_window", "3600"),
        "concurrentSessionsLimit": kv.get("concurrent_sessions_limit", "0"),
        "tokenSource": kv.get("token_source", "auto"),
        "hslPublisher": hsl,
        "hslPublisherResolves": (hsl in hsl_pool_ids) if (hsl and hsl_pool_ids is not None) else None,
        "unknownKeys": unknown,
        "parseProblems": problems,
        "enforcementWithoutPolicy": kv.get("enforcement") == "enabled" and not kv.get("rate_limit_policy"),
    })
    return view


def hsl_pool_ids(hslpubs):
    """Token-counting `hsl_publisher` ids: `{ns}-{F5BigLogHslpub name}-{syslog pool}-pool`."""
    ids = set()
    for h in hslpubs:
        ns, name = meta(h)
        for s in (h.get("spec") or {}).get("syslog") or []:
            if s.get("pool"):
                ids.add(f"{ns}-{name}-{s['pool']}-pool")
    return ids


def other_ai_annotations(gateway):
    infra_ann = (((gateway.get("spec") or {}).get("infrastructure") or {}).get("annotations")) or {}
    out = {}
    for key, label in ((AI_ANNOTATION, "semanticCache"), (ROUTER_ANNOTATION, "llmRouter")):
        if key in infra_ann:
            kv, problems = parse_kv_list(infra_ann[key])
            out[label] = {"settings": kv, "parseProblems": problems}
    return out


def service_settings(route):
    """The Analyzer-written weights on an HTTPRoute: {pool: {endpoint ip: weight}}, or None."""
    raw = annotations(route).get(SERVICE_SETTINGS)
    if not raw:
        return None
    try:
        doc = json.loads(raw)
        return doc if isinstance(doc, dict) else None
    except ValueError:
        return None


def analyzer_view(obj, routes_by_key):
    ns, name = meta(obj)
    spec = obj.get("spec") or {}
    script = spec.get("script") or {}
    builtin = script.get("builtin") or {}
    sources = list(spec.get("dataSources") or []) + list(builtin.get("dataSources") or []) + \
        list((script.get("custom") or {}).get("dataSources") or [])
    apps = []
    for a in spec.get("applications") or []:
        k = f"{a.get('namespace') or ns}/{a.get('name')}"
        route = routes_by_key.get(k)
        apps.append({"route": k, "kind": a.get("kind"), "exists": route is not None if a.get("kind") in (None, "HTTPRoute") else None,
                     "weights": service_settings(route) if route else None})
    conds = conditions(obj)
    return {
        "namespace": ns,
        "name": name,
        "schedule": spec.get("schedule"),
        "scriptType": script.get("type"),
        "builtin": builtin.get("name"),
        "metricsSources": builtin.get("metricsSources") or [],
        "dynamicCapacityReduction": spec.get("dynamicCapacityReduction") or script.get("dynamicCapacityReduction"),
        # Data source credentials are never read out: name, endpoint and whether a user is set.
        "dataSources": [{"name": d.get("name"), "endpoint": safe_url(d.get("endpoint")),
                         "authenticated": bool(d.get("username"))} for d in sources],
        "applications": apps,
        "conditions": conds,
        "notTrue": not_true(conds),
    }


_EPP_FACTS = (
    ("natsAuthorizationErrors", re.compile(r"nats:.*(authorization violation|authentication|permissions violation)", re.I)),
    ("natsDisconnects", re.compile(r"nats:.*(disconnect|connection closed|no servers available|connection refused)", re.I)),
    ("kvEventStreamProblems", re.compile(r"kv event|prefix index is stale|kv[- ]events?.*(disconnect|lag|stale)", re.I)),
)


def epp_log_facts(entries):
    """Counts of the EPP log events that explain lost KV-cache awareness."""
    out = {}
    for fact, rx in _EPP_FACTS:
        hits = [e for e in entries if rx.search(e.get("message") or "")]
        out[fact] = {"count": len(hits), "last": hits[-1]["message"][:512] if hits else None,
                     "lastSeen": hits[-1].get("ts") if hits else None}
    return out

