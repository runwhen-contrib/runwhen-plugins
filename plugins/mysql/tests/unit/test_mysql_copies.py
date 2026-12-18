"""Every item carries its own copy of the shared modules: they must not drift from mysql_base's."""
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[2]
BASE = PLUGIN / "connectors/mysql/lib/mysql_base"
SHARED = ["errors.py", "db.py", "mysqlq.py", "settings.py", "sqltext.py"]


def test_skill_copies_match_mysql_base():
    libs = sorted((PLUGIN / "skills").glob("*/lib/*"))
    assert len(libs) == 4
    for lib in libs:
        for name in SHARED:
            assert (lib / name).read_text() == (BASE / name).read_text(), f"{lib.name}/{name} drifted"


def test_discovery_copy_matches_connector():
    disc = PLUGIN / "discovery/mysql/lib/mysql_base"
    for f in BASE.glob("*.py"):
        assert (disc / f.name).read_text() == f.read_text(), f.name
