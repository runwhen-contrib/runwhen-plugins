"""Checks of the caller's inputs, before any cluster call."""

import re

from k8s_dynamo_health.errors import RwError

_K8S_NAME = re.compile(r"^[a-z0-9]([-a-z0-9.]{0,251}[a-z0-9])?$")
KINDS = {"deployment": "deployments.apps", "statefulset": "statefulsets.apps", "daemonset": "daemonsets.apps"}


def object_name(text, what):
    text = (text or "").strip()
    if text and not _K8S_NAME.match(text):
        raise RwError("invalid_input", f"{what} must be a Kubernetes object name, got {text!r}")
    return text or None


def workload_ref(text):
    """'deployment/<name>', 'statefulset/<name>' or 'daemonset/<name>' -> (kubectl resource, name);
    empty -> None."""
    text = (text or "").strip()
    if not text:
        return None
    kind, _, name = text.partition("/")
    if kind.lower() not in KINDS or not object_name(name, "workload"):
        raise RwError("invalid_input", f"workload must be deployment/<name>, statefulset/<name> or daemonset/<name>, got {text!r}")
    return KINDS[kind.lower()], name
