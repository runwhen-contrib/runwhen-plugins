"""The shared files stay copies: every azure skill's errors.py, az.py, common.py and metrics.py equal
azure-base's, and azure-base's sync.py and budget.py are the copies of the k8s-base/pg-base ones.

Skills do not import each other (a task sees only its own skill's lib/), so the shared code is
copied; these tests fail when a copy drifts. The fan-out copies the four shared files whole into each
new azure skill and adds the skill's own modules beside them."""

import ast
from pathlib import Path

import pytest

PLUGIN = Path(__file__).parents[2]
SKILLS = PLUGIN / "skills"
KINDS = ("skills", "connectors", "discovery", "events")
# D162: every item that runs az carries its own copy; the discovery folder's is the reference (the
# old azure-base skill).
REFERENCE = PLUGIN / "discovery" / "azure" / "lib" / "azure_base"
POSTGRES_SYNC = (
    PLUGIN.parent / "postgres" / "discovery" / "postgres" / "lib" / "pg_base" / "sync.py"
)
K8S_SYNC = (
    PLUGIN.parent / "kubernetes" / "discovery" / "kubernetes" / "lib" / "k8s_base" / "sync.py"
)
SHARED = ("errors.py", "az.py", "common.py", "metrics.py")

# every azure skill that runs az carries the shared files; a skill missing here is untested
UNITS_WITH_COPIES = {"discovery/azure", "skills/azure-kv-health", "skills/azure-aks-health"}


def copies(name):
    return sorted(p for kind in KINDS for p in PLUGIN.glob(f"{kind}/*/lib/*/{name}"))


@pytest.mark.parametrize("name", SHARED)
def test_every_skills_copy_of_a_shared_file_is_identical_to_azure_bases(name):
    reference = (REFERENCE / name).read_bytes()
    for path in copies(name):
        assert path.read_bytes() == reference, f"{path} differs from azure-base's {name}"


@pytest.mark.parametrize("name", SHARED)
def test_each_skill_that_runs_az_has_a_copy_and_none_is_unregistered(name):
    assert {"/".join(p.relative_to(PLUGIN).parts[:2]) for p in copies(name)} == UNITS_WITH_COPIES


@pytest.mark.parametrize("name", SHARED)
def test_shared_files_import_only_their_siblings_and_the_sdk(name):
    tree = ast.parse((REFERENCE / name).read_text())
    siblings = {path.stem for path in REFERENCE.glob("*.py")}
    shared = {Path(n).stem for n in SHARED}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level == 0:
            allowed = {"runwhen_capability", "json", "re", "subprocess", "datetime", "types"}
            assert node.module.split(".")[0] in allowed, node.module
        if isinstance(node, ast.ImportFrom) and node.level > 0:
            # only other shared files: the copy lands in a skill that has its own modules too
            assert node.module in shared and node.module in siblings, node.module


def test_the_shared_files_are_the_whole_shared_kit():
    """A skill's lib/ holds the shared files plus its own; nothing else is named like them."""
    base = {p.name for p in REFERENCE.glob("*.py")}
    assert set(SHARED) <= base
    for unit in UNITS_WITH_COPIES:
        (package,) = (PLUGIN / unit / "lib").iterdir()
        assert set(SHARED) <= {p.name for p in package.glob("*.py")}


def own_package_import(text, package):
    return text.replace(f"from {package}.errors import RwError", "from <pkg>.errors import RwError")


def test_sync_py_is_the_postgres_copy_but_for_its_one_errors_import():
    ours = (REFERENCE / "sync.py").read_text()
    theirs = POSTGRES_SYNC.read_text()
    assert "from azure_base.errors import RwError" in ours
    assert "from pg_base.errors import RwError" in theirs
    assert own_package_import(ours, "azure_base") == own_package_import(theirs, "pg_base"), (
        "azure-base's sync.py drifted from pg-base's: re-copy it, changing only the errors import"
    )
    assert (
        "pg_base" not in ours and "postgres" not in ours
    )  # the copy imports nothing across plugins


def test_sync_py_is_still_the_k8s_base_copy_too():
    ours = (REFERENCE / "sync.py").read_text()
    theirs = K8S_SYNC.read_text()
    assert own_package_import(ours, "azure_base") == own_package_import(theirs, "k8s_base")


def test_sync_py_keys_a_partition_by_its_parent_chain_not_by_namespace():
    """runwhen-plugins PR #49: a rejected item fails its own partition for any integration shape.
    Azure is the shape that needs it (subscription -> resource group -> Key Vault, no namespaces)."""
    text = (REFERENCE / "sync.py").read_text()
    assert "/namespaces/" not in text and "def _path_names" in text and "[4::2]" in text


def test_budget_py_is_the_postgres_copy_with_the_package_renamed():
    ours = (REFERENCE / "budget.py").read_text()
    theirs = (POSTGRES_SYNC.parent / "budget.py").read_text()
    assert ours == theirs.replace("pg_base", "azure_base")
