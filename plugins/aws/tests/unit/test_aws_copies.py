"""The shared files and the cross-plugin copy of sync.py agree.

Skills do not import each other, so every aws skill that calls the CLI carries a verbatim copy of
`errors.py` and `awscli.py`; these tests fail when a copy drifts from aws-base's. sync.py is the
postgres plugin's copy of kubernetes' k8s-base client, with the one errors import changed."""

import ast
from pathlib import Path

import pytest

PLUGIN = Path(__file__).parents[2]
SHARED = ("errors.py", "awscli.py")
KINDS = ("skills", "connectors", "discovery", "events")
# D162: every item that runs the CLI carries its own copy of the shared files; the discovery
# folder's is the reference (the old aws-base).
REFERENCE = PLUGIN / "discovery" / "aws" / "lib" / "aws_base"
SYNC = {
    "postgres": PLUGIN.parent / "postgres" / "discovery" / "postgres" / "lib" / "pg_base" / "sync.py",
    "kubernetes": PLUGIN.parent
    / "kubernetes"
    / "discovery"
    / "kubernetes"
    / "lib"
    / "k8s_base"
    / "sync.py",
}
PACKAGE = {"postgres": "pg_base", "kubernetes": "k8s_base"}

# every item that runs the CLI carries the shared files; an item missing here is untested
UNITS_WITH_COPIES = {"discovery/aws", "skills/aws-lambda-health"}


def copies(name):
    return sorted(p for kind in KINDS for p in PLUGIN.glob(f"{kind}/*/lib/*/{name}"))


@pytest.mark.parametrize("name", SHARED)
def test_every_items_copy_of_a_shared_file_is_identical_to_the_discovery_folders(name):
    reference = (REFERENCE / name).read_bytes()
    for path in copies(name):
        assert path.read_bytes() == reference, f"{path} differs from discovery/aws's {name}"


@pytest.mark.parametrize("name", SHARED)
def test_each_item_that_runs_the_cli_has_a_copy_and_none_is_unregistered(name):
    assert {"/".join(p.relative_to(PLUGIN).parts[:2]) for p in copies(name)} == UNITS_WITH_COPIES


@pytest.mark.parametrize("name", SHARED)
def test_shared_files_import_only_their_siblings_and_the_sdk(name):
    tree = ast.parse((REFERENCE / name).read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level == 0:
            assert node.module.split(".")[0] in {"runwhen_capability", "json", "re", "subprocess"}
        if isinstance(node, ast.ImportFrom) and node.level > 0:
            assert node.module in {"errors", None}


def own_package_import(text, package):
    return text.replace(f"from {package}.errors import RwError", "from <pkg>.errors import RwError")


@pytest.mark.parametrize("origin", sorted(SYNC))
def test_sync_py_is_the_origins_copy_but_for_its_one_errors_import(origin):
    ours = (REFERENCE / "sync.py").read_text()
    theirs = SYNC[origin].read_text()
    assert "from aws_base.errors import RwError" in ours
    assert f"from {PACKAGE[origin]}.errors import RwError" in theirs
    assert own_package_import(ours, "aws_base") == own_package_import(theirs, PACKAGE[origin]), (
        f"aws-base's sync.py drifted from {origin}'s: re-copy it, changing only the errors import"
    )
    assert "pg_base" not in ours and "k8s_base" not in ours  # nothing is imported across plugins


def test_budget_py_is_the_postgres_one_with_the_package_name_changed():
    ours = (REFERENCE / "budget.py").read_text()
    theirs = SYNC["postgres"].with_name("budget.py").read_text()
    assert ours == theirs.replace("pg_base", "aws_base")
