"""appliesTo of the add-on skills: each names the product's own objects by a label the product sets.

papi matches `appliesTo.labels` against a discovered object's own metadata.labels and refuses a run whose
target does not match (E_NOT_APPLICABLE), so a skill for a product the cluster does not run matches nothing.
The connection root carries no labels, so a labelled skill never applies to the cluster itself.
"""

from pathlib import Path

import pytest
import yaml

SKILLS = Path(__file__).parents[2] / "skills"

# skill -> (types, labels): the label each product's Helm chart or operator puts on these objects.
LABELLED = {
    "k8s-artifactory-health": (["kubernetes/statefulset", "kubernetes/deployment"], {"app": "artifactory"}),
    "k8s-jaeger-health": (["kubernetes/deployment", "kubernetes/statefulset"], {"app.kubernetes.io/name": "jaeger"}),
    "k8s-jenkins-health": (["kubernetes/statefulset", "kubernetes/deployment"], {"app.kubernetes.io/name": "jenkins"}),
    "k8s-litellm-health": (["kubernetes/deployment", "kubernetes/statefulset"], {"app.kubernetes.io/name": "litellm"}),
    "k8s-loki-health": (["kubernetes/statefulset", "kubernetes/deployment"], {"app.kubernetes.io/name": "loki"}),
    "k8s-otelcollector-health": (
        ["kubernetes/deployment", "kubernetes/daemonset", "kubernetes/statefulset"],
        {"app.kubernetes.io/name": "opentelemetry-collector"},
    ),
    "k8s-seaweedfs-health": (["kubernetes/statefulset"], {"app.kubernetes.io/name": "seaweedfs"}),
    "k8s-cilium-health": (["kubernetes/daemonset"], {"k8s-app": "cilium"}),
    "k8s-gpu-operator-health": (["kubernetes/node"], {"nvidia.com/gpu.present": "true"}),
    "k8s-slinky-health": (["kubernetes/statefulset"], {"app.kubernetes.io/name": "slurmctld"}),
}


def applies_to(skill):
    text = (SKILLS / skill / "SKILL.md").read_text()
    front = yaml.safe_load(text.split("---", 2)[1])
    return front["runwhen"]["appliesTo"]


@pytest.mark.parametrize("skill", sorted(LABELLED))
def test_an_add_on_skill_applies_only_to_objects_carrying_its_products_label(skill):
    types, labels = LABELLED[skill]
    got = applies_to(skill)
    assert got["types"] == types
    assert got["labels"] == labels
    assert all(isinstance(v, str) for v in got["labels"].values()), "label values must be strings, not YAML booleans"
    assert "kubernetes" not in got["types"], "the connection root has no labels: a labelled skill never matches it"
