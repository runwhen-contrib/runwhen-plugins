"""Pure parts of dynatrace_base and the auth script, with the real SDK's RwError."""

import importlib.util
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from runwhen_capability import RwError

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "connectors/dynatrace/lib/dynatrace_base"
SPEC = importlib.util.spec_from_file_location(
    "dynatrace_unit", PACKAGE / "__init__.py", submodule_search_locations=[str(PACKAGE)]
)
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)
util = importlib.import_module("dynatrace_unit.util")
explore = importlib.import_module("dynatrace_unit.explore")
problems = importlib.import_module("dynatrace_unit.problems")
check = importlib.import_module("dynatrace_unit.check")

AUTH_SPEC = importlib.util.spec_from_file_location("dynatrace_auth", ROOT / "connectors/dynatrace/auth/api_token.py")
auth = importlib.util.module_from_spec(AUTH_SPEC)
AUTH_SPEC.loader.exec_module(auth)

NOW = datetime(2026, 12, 10, 5, 11, 51, 948000, tzinfo=timezone.utc)


class Ctx:
    """Answers each curl call with the next (status, body) and records the URL templates."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.urls = []

    def now(self):
        return NOW

    def run(self, argv, timeout=None, check=None):
        self.urls.append(argv[argv.index("--expand-url") + 1])
        status, body = self.answers.pop(0)
        return subprocess.CompletedProcess(argv, 0, json.dumps(body) + f"\n{status}\n", "")


def problem(pid, status, start, end=-1, title="Process unavailable"):
    return {"problemId": pid, "displayId": f"P-{pid}", "title": title, "status": status,
            "severityLevel": "AVAILABILITY", "impactLevel": "INFRASTRUCTURE", "startTime": start, "endTime": end,
            "affectedEntities": [], "impactedEntities": [], "managementZones": [{"id": "1", "name": "Prod"}],
            "entityTags": [], "problemFilters": []}


def test_timeframe_forms():
    assert util.timeframe("24h", "from") == "now-24h"
    assert util.timeframe("now-2h", "from") == "now-2h"
    assert util.timeframe("now-1d/d", "from") == "now-1d/d"
    assert util.timeframe("2026-12-10T05:00:00Z", "from") == "2026-12-10T05:00:00Z"
    assert util.timeframe("1796879000000", "from") == "1796879000000"
    assert util.timeframe("", "from") == ""
    with pytest.raises(RwError) as exc:
        util.timeframe("yesterday", "from")
    assert exc.value.code == "invalid_input"


def test_selector_quoting_escapes_tilde_and_quote():
    assert util.quote('a"b~c') == '"a~"b~~c"'
    assert util.criterion("mzName", ["Prod", ""]) == 'mzName("Prod")'
    assert util.criterion("mzName", []) == ""


def test_iso_of_open_problem_is_none():
    assert util.iso(-1) is None
    assert util.iso(1796877933000) == "2026-12-10T04:45:33.000Z"


@pytest.mark.parametrize("path", ["problems", "/api/v2/entities/HOST-1", "metrics/builtin:host.cpu.usage", "logs/search"])
def test_explore_allows_reads(path):
    assert explore.normalize(path)


@pytest.mark.parametrize("path", ["apiTokens", "apiTokens/lookup", "settings/objects", "credentials", "entities/../apiTokens", "problems?x=1"])
def test_explore_denies_everything_else(path):
    with pytest.raises(RwError) as exc:
        explore.normalize(path)
    assert exc.value.code == "invalid_input"


def test_explore_bound_cuts_longest_list():
    doc = {"totalCount": 100, "entities": [{"entityId": f"HOST-{i:016d}"} for i in range(100)]}
    cut, omitted = explore.bound(doc, 1500)
    assert omitted["entities"] > 0
    assert len(json.dumps(cut, separators=(",", ":"))) <= 1500
    assert cut["totalCount"] == 100


def test_poll_without_cursor_remembers_open_and_emits_nothing():
    ctx = Ctx([(200, {"totalCount": 1, "problems": [problem("1", "OPEN", 1796879000000)]})])
    events, cursor = problems.poll(ctx, "", {}, 10, 4)
    assert events == []
    assert json.loads(cursor)["open"] == ["1"]
    assert "status%28%22open%22%29" in ctx.urls[0]


def test_poll_emits_created_and_closed_oldest_first_and_nothing_else():
    at = 1796879000000
    body = {"problems": [
        problem("known-closed", "CLOSED", at - 100000, at + 60000),
        problem("new-open", "OPEN", at - 200000),
        problem("never-seen-closed", "CLOSED", at + 1000, at + 2000),
        problem("known-open", "OPEN", at - 900000),
    ]}
    ctx = Ctx([(200, body)])
    cursor = json.dumps({"v": 1, "at": at, "open": ["known-closed", "known-open"]})
    events, nxt = problems.poll(ctx, cursor, {"managementZone": ["Prod"], "severityLevel": ["ERROR", "BOGUS"]}, 10, 4)
    assert [(e["kind"], e["subject"]["key"]) for e in events] == [("created", "new-open"), ("closed", "known-closed")]
    assert all(e["self"] is False and e["subject"]["type"] == "problem" for e in events)
    assert sorted(json.loads(nxt)["open"]) == ["known-open", "new-open"]
    assert f"from={at - 600000}" in ctx.urls[0]
    assert "managementZones%28%22Prod%22%29" in ctx.urls[0] and "BOGUS" not in ctx.urls[0]


def test_poll_rejects_foreign_cursor():
    with pytest.raises(RwError) as exc:
        problems.poll(Ctx([]), "2026-12-10T05:00:00Z", {}, 10, 4)
    assert exc.value.code == "invalid_input"


def test_cursor_is_capped():
    many = [{"problemId": f"p{i}", "startTime": f"2026-12-10T05:{i % 60:02d}:00.000Z"} for i in range(800)]
    assert len(json.loads(problems.make_cursor(1, many))["open"]) == problems.MAX_OPEN_IDS


def test_check_lookup_grants_and_denies_by_scope():
    meta = {"id": "dt0c01.ABC", "name": "rw", "enabled": True, "scopes": ["problems.read"]}
    out = check.check(Ctx([(200, meta)]), [{"scope": "problems.read"}, {"scope": "events.read"}, {"table": "x"}])
    assert [r["verdict"] for r in out["access"]["rules"]] == ["granted", "denied", "unverified"]
    assert out["token"]["source"] == "lookup"


def test_check_falls_back_to_probes_when_lookup_is_missing():
    ctx = Ctx([(404, {"error": {"code": 404, "message": "nope"}}), (403, {"error": {"code": 403, "message": "missing scope"}})])
    out = check.check(ctx, [{"scope": "events.read"}, {"scope": "slo.read"}])
    assert [r["verdict"] for r in out["access"]["rules"]] == ["denied", "unverified"]
    assert out["token"] == {"source": "probe", "scopes": []}


def test_check_bad_token_fails():
    with pytest.raises(RwError) as exc:
        check.check(Ctx([(401, {"error": {"code": 401, "message": "Token Authentication failed"}})]), [{"scope": "problems.read"}])
    assert exc.value.code == "permission_denied"


def test_auth_script_builds_env(tmp_path):
    (tmp_path / "apiToken").write_text("dt0c01.PUBLIC.SECRET\n")
    env = {"RW_AUTH_REF_DIR": str(tmp_path), "RW_AUTH_INPUT_ENVIRONMENT_URL": "https://abc12345.live.dynatrace.com/"}
    assert auth.build(env) == [
        ("DT_ENVIRONMENT_URL", "https://abc12345.live.dynatrace.com"),
        ("DT_API_TOKEN", "dt0c01.PUBLIC.SECRET"),
    ]


@pytest.mark.parametrize("url", ["https://host/e/abc", "abc12345.live.dynatrace.com", ""])
def test_auth_script_refuses_bad_url(tmp_path, url):
    (tmp_path / "apiToken").write_text("dt0c01.PUBLIC.SECRET")
    with pytest.raises(auth.AuthError) as exc:
        auth.build({"RW_AUTH_REF_DIR": str(tmp_path), "RW_AUTH_INPUT_ENVIRONMENT_URL": url})
    assert "dt0c01" not in exc.value.message
