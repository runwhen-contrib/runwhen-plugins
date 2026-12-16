"""Kubernetes status conditions as data."""

from f5_bnk.text import cut


def conditions(obj, path=("status", "conditions")):
    """The conditions at `path` of an object (status.conditions by default), compacted."""
    node = obj or {}
    for part in path:
        node = (node or {}).get(part) if isinstance(node, dict) else None
    out = []
    for c in node or []:
        if not isinstance(c, dict):
            continue
        out.append(
            {
                "type": c.get("type"),
                "status": c.get("status"),
                "reason": c.get("reason"),
                "message": cut(c.get("message") or None, 512),
                "lastTransitionTime": c.get("lastTransitionTime"),
                "observedGeneration": c.get("observedGeneration"),
            }
        )
    return out


def find(conds, ctype):
    """The condition of a type, or None."""
    return next((c for c in conds or [] if c.get("type") == ctype), None)


def status_of(conds, ctype):
    """True / False for a condition's status, None when absent or Unknown."""
    c = find(conds, ctype)
    if not c:
        return None
    return {"True": True, "False": False}.get(c.get("status"))


def not_true(conds, negative=()):
    """Conditions that are not healthy: status != True, or True for a negative-polarity type
    (such as PartiallyInvalid)."""
    bad = []
    for c in conds or []:
        neg = c.get("type") in negative
        if (c.get("status") == "True") == neg:
            bad.append(c)
    return bad


def stale_generation(obj, conds):
    """True when a condition's observedGeneration is older than the object's generation."""
    gen = ((obj or {}).get("metadata") or {}).get("generation")
    if not isinstance(gen, int):
        return None
    seen = [c.get("observedGeneration") for c in conds or [] if isinstance(c.get("observedGeneration"), int)]
    if not seen:
        return None
    return max(seen) < gen


def ready_status(conds):
    """READY as the k8s.f5net.com CRDs print it: the Programmed condition's status (else Ready)."""
    v = status_of(conds, "Programmed")
    return status_of(conds, "Ready") if v is None else v
