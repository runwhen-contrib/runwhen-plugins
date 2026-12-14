"""CNEInstance (FLO) and License / CWC facts.

CNEInstance status (reference__bnk-f5-lifecycle-operator): base conditions Accepted, Reconciled and
Available; one `<Component>Available` per managed component (F5TmmAvailable, AfmAvailable,
DSSMAvailable, CwcAvailable, ...); `EnvDiscoverySummary` and one `EnvDiscovery-<node>` per node.
License (k8s.f5net.com/v1): spec.operationMode, spec.jwt (never read out), status conditions,
licenseStatus and telemetryStatus. CWC log templates: spk-cwc-logmessage-list.
"""

import re

from f5_bnk.clock import days_between, parse_time
from f5_bnk.conditions import conditions, find, not_true, stale_generation
from f5_bnk.kube import meta
from f5_bnk.text import cut

CNEINSTANCES = "cneinstances.k8s.f5.com"
LICENSES = "licenses.k8s.f5net.com"
BASE = ("Accepted", "Reconciled", "Available")
FEATURES = ("intelligentLB", "firewallACL", "dynamicRouting", "pseudoCNI", "coreCollection",
            "behavioralDoS", "intrusionPrevention", "ipIntelligence", "ipsec", "cgnat",
            "policyEnforcement", "externalBigip", "access")


def _enabled(spec, name):
    v = spec.get(name)
    if isinstance(v, dict):
        return bool(v.get("enabled")) if "enabled" in v else None
    return None


def cne_instance_view(obj):
    ns, name = meta(obj)
    spec = obj.get("spec") or {}
    conds = conditions(obj)
    components, env_nodes, env_summary = [], [], None
    for c in conds:
        t = c.get("type") or ""
        if t == "EnvDiscoverySummary":
            env_summary = c
        elif t.startswith("EnvDiscovery-"):
            env_nodes.append({"node": t[len("EnvDiscovery-"):], "status": c.get("status"),
                              "reason": c.get("reason"), "message": c.get("message")})
        elif t.endswith("Available") and t != "Available":
            components.append({"component": t[: -len("Available")], "available": c.get("status") == "True",
                               "reason": c.get("reason"), "message": c.get("message"),
                               "since": c.get("lastTransitionTime")})
    telemetry = spec.get("telemetry") or {}
    metrics = telemetry.get("metricSubsystem") or {}
    product = spec.get("product") or {}
    dpu = spec.get("dpu") or {}
    return {
        "namespace": ns,
        "name": name,
        "product": product.get("type"),
        "gatewayAPI": product.get("gatewayAPI"),
        "manifestVersion": spec.get("manifestVersion"),
        "deploymentSize": spec.get("deploymentSize"),
        "tmmReplicas": spec.get("tmmReplicas"),
        "wholeCluster": spec.get("wholeCluster"),
        "watchNamespaces": spec.get("watchNamespaces") or [],
        "dpu": {"enabled": dpu.get("enabled"), "dpfMode": (dpu.get("dpf") or {}).get("mode")},
        "features": {f: _enabled(spec, f) for f in FEATURES if _enabled(spec, f) is not None},
        "telemetry": {
            "logging": (telemetry.get("loggingSubsystem") or {}).get("enabled"),
            "metrics": metrics.get("enabled"),
            "metricsExporter": metrics.get("exporter"),
        },
        "eppNamespaces": spec.get("eppNamespaces") or [],
        "networkAttachments": spec.get("networkAttachments") or [],
        "maintenanceMode": ((spec.get("advanced") or {}).get("maintenanceMode") or {}).get("enabled"),
        "registry": (spec.get("registry") or {}).get("uri"),
        "conditions": {t: _brief(find(conds, t)) for t in BASE},
        "components": components,
        "componentsNotAvailable": [c["component"] for c in components if not c["available"]],
        "envDiscovery": {"summary": _brief(env_summary), "nodes": env_nodes,
                         "nodesFailed": [n["node"] for n in env_nodes if n["status"] != "True"]},
        "notTrue": not_true(conds),
        "staleGeneration": stale_generation(obj, conds),
    }


def _brief(c):
    if not c:
        return None
    return {"status": c.get("status"), "reason": c.get("reason"), "message": c.get("message"),
            "since": c.get("lastTransitionTime")}


def license_view(obj, now, warn_days, stale_days):
    ns, name = meta(obj)
    spec = obj.get("spec") or {}
    status = obj.get("status") or {}
    lic = status.get("licenseStatus") or {}
    tel = status.get("telemetryStatus") or {}
    expiry = parse_time(lic.get("expiryDate"))
    last = parse_time(tel.get("lastReport"))
    days_left = days_between(expiry, now)
    since_report = days_between(now, last)
    conds = conditions(obj)
    return {
        "namespace": ns,
        "name": name,
        "operationMode": spec.get("operationMode") or "connected",
        "jwtPresent": bool(spec.get("jwt")),
        "jwksConfigMap": (spec.get("jwksConfigMapRef") or {}).get("name"),
        "state": lic.get("state"),
        "entitlementType": lic.get("entitlementType"),
        "digitalAssetId": lic.get("digitalAssetId"),
        "expiryDate": lic.get("expiryDate"),
        "daysToExpiry": days_left,
        "expired": None if days_left is None else days_left < 0,
        "expiringSoon": None if days_left is None else 0 <= days_left <= warn_days,
        "telemetryState": tel.get("state"),
        "lastTelemetryReport": tel.get("lastReport"),
        "daysSinceTelemetryReport": since_report,
        "telemetryOverdue": None if since_report is None else since_report > stale_days,
        "conditions": conds,
        "notTrue": not_true(conds),
    }


# CWC message templates worth calling out (spk-cwc-logmessage-list and the 2.4.x release notes).
_CWC_FACTS = (
    ("telemetryFailures", re.compile(r"telemetry report failed|entitlements/telemetry.*(deadline|refused|timeout|error)", re.I)),
    ("reportReadyToDownload", re.compile(r"config report is ready to download", re.I)),
    ("acknowledgementRequested", re.compile(r"upload an acknowledgement", re.I)),
    ("expiryWarnings", re.compile(r"license (will expire|is expiring|expired)", re.I)),
    ("verificationFailures", re.compile(r"(registration|verification) failed|jwt verification", re.I)),
    ("verificationSuccesses", re.compile(r"verification successful", re.I)),
    ("licenseSwitchFailures", re.compile(r"switching license failed", re.I)),
)


def cwc_facts(entries):
    """Counts of the CWC events that matter for licensing, and the newest line of each."""
    out = {}
    for fact, rx in _CWC_FACTS:
        hits = [e for e in entries if rx.search(e.get("message") or "")]
        out[fact] = {"count": len(hits), "last": cut(hits[-1]["message"], 512) if hits else None,
                     "lastSeen": hits[-1].get("ts") if hits else None}
    return out


# The CWC (Cluster Wide Controller) is Deployment f5-spk-cwc in the CNE core namespace (components__cwc).
CWC_DEPLOYMENTS = ("f5-spk-cwc",)
