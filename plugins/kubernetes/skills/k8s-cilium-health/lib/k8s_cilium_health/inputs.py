"""Checks of the caller's inputs, before any cluster call."""

import re

from k8s_cilium_health.errors import RwError
from k8s_cilium_health.policy import parse_probe_cidr

_DNS_NAME = re.compile(r"^(?=.{1,253}$)[A-Za-z0-9_]([A-Za-z0-9_-]{0,62})(\.[A-Za-z0-9_]([A-Za-z0-9_-]{0,62}))*\.?$")
_K8S_NAME = re.compile(r"^[a-z0-9]([-a-z0-9.]{0,251}[a-z0-9])?$")


def probe_cidr(text):
    try:
        return parse_probe_cidr(text)
    except ValueError:
        raise RwError("invalid_input", f"cidr must be an IP address or a CIDR, got {text!r}") from None


def probe_fqdn(text):
    text = (text or "").strip()
    if text and not _DNS_NAME.match(text):
        raise RwError("invalid_input", f"fqdn must be a DNS name, got {text!r}")
    return text.lower().rstrip(".") or None


def object_name(text, what):
    text = (text or "").strip()
    if text and not _K8S_NAME.match(text):
        raise RwError("invalid_input", f"{what} must be a Kubernetes object name, got {text!r}")
    return text or None
