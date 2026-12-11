"""The kubernetes connector's auth-method setup steps, as papi resolves them.

papi records a connection's credential only when a `secret` step is answered. A method that lists its
own `setup.steps` replaces papi's generated `secret` step, so it has to carry one itself, or the
connection can never verify (E_INPUT_MISSING, "no credential has been placed yet").
"""

from pathlib import Path

import pytest
import yaml

CONNECTOR = Path(__file__).parents[2] / "connectors" / "kubernetes" / "connector.yaml"
DOC = yaml.safe_load(CONNECTOR.read_text())
METHODS = DOC["authMethods"]
WITH_STEPS = sorted(name for name, method in METHODS.items() if (method.get("setup") or {}).get("steps"))


def test_some_methods_declare_their_own_steps():
    assert "in-cluster" in WITH_STEPS


@pytest.mark.parametrize("name", WITH_STEPS)
def test_a_method_with_its_own_steps_has_exactly_one_placement_step(name):
    secrets = [s for s in METHODS[name]["setup"]["steps"] if s.get("type") == "secret"]
    assert len(secrets) == 1, f"{name}: needs one secret step, has {len(secrets)}"


@pytest.mark.parametrize("name", WITH_STEPS)
def test_the_placement_step_names_exactly_one_of_keys_or_content(name):
    (step,) = [s for s in METHODS[name]["setup"]["steps"] if s.get("type") == "secret"]
    assert ("keys" in step) != ("content" in step), f"{name}: secret step needs exactly one of keys or content"


@pytest.mark.parametrize("name", WITH_STEPS)
def test_the_placement_step_comes_before_verify(name):
    types = [s.get("type") for s in METHODS[name]["setup"]["steps"]]
    if "verify" in types:
        assert types.index("secret") < types.index("verify"), f"{name}: place the credential before verifying it"


@pytest.mark.parametrize("name", WITH_STEPS)
def test_step_ids_are_unique(name):
    ids = [s["id"] for s in METHODS[name]["setup"]["steps"]]
    assert len(ids) == len(set(ids))


def test_in_cluster_places_the_runner_identity_as_the_kubeconfig_it_produces():
    method = METHODS["in-cluster"]
    assert [step["id"] for step in method["setup"]["steps"]] == ["grant", "identity", "check"]
    (step,) = [s for s in method["setup"]["steps"] if s.get("type") == "secret"]
    assert method["accepts"] == ["in-cluster-sa"]
    assert step["content"] == DOC["credentialTypes"][method["produces"]]["content"]
