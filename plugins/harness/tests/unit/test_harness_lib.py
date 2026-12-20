"""Pure parts of harness_base and the auth script, with the real SDK's RwError."""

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
PACKAGE = ROOT / "connectors/harness/lib/harness_base"
SPEC = importlib.util.spec_from_file_location(
    "harness_unit", PACKAGE / "__init__.py", submodule_search_locations=[str(PACKAGE)]
)
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)
client = importlib.import_module("harness_unit.client")
util = importlib.import_module("harness_unit.util")
ex = importlib.import_module("harness_unit.executions")
events = importlib.import_module("harness_unit.events")
check = importlib.import_module("harness_unit.check")
explore = importlib.import_module("harness_unit.explore")
projects = importlib.import_module("harness_unit.projects")
discovery = importlib.import_module("harness_unit.discovery")

AUTH_SPEC = importlib.util.spec_from_file_location("harness_auth", ROOT / "connectors/harness/auth/api_key.py")
auth = importlib.util.module_from_spec(AUTH_SPEC)
AUTH_SPEC.loader.exec_module(auth)

NOW = datetime(2026, 12, 10, 6, 0, 0, tzinfo=timezone.utc)
NOW_MS = util.millis(NOW)


class Ctx:
    """Answers each curl call with the next (status, body) and records method, URL and body."""

    def __init__(self, answers, resource=None):
        self.answers = list(answers)
        self.calls = []
        self.errors = []
        self.resource = resource

    def now(self):
        return NOW

    def error(self, code, message, scope=None):
        self.errors.append((code, message, scope))

    def run(self, argv, timeout=None, check=None):
        url = argv[argv.index("--expand-url") + 1]
        method = argv[argv.index("-X") + 1] if "-X" in argv else "GET"
        body = None
        for flag in ("--data-binary", "--expand-data"):
            if flag in argv:
                body = argv[argv.index(flag) + 1]
        self.calls.append((method, url, body))
        status, doc = self.answers.pop(0)
        return subprocess.CompletedProcess(argv, 0, json.dumps(doc) + f"\n{status}\n", "")


def ok(data):
    return 200, {"status": "SUCCESS", "data": data, "metaData": None, "correlationId": "c"}


def err(status, code, message):
    return status, {"status": "ERROR", "code": code, "message": message, "correlationId": "c", "responseMessages": []}


def summary(eid, status, start, end=None, project="P1", pipeline="Deploy", modules=("cd",), envs=("Prod",)):
    return {
        "planExecutionId": eid, "pipelineIdentifier": pipeline, "orgIdentifier": "default", "projectIdentifier": project,
        "name": pipeline.replace("_", " "), "status": status, "startTs": start, "endTs": end, "runSequence": 7,
        "tags": [{"key": "release", "value": "356"}], "modules": list(modules),
        "moduleInfo": {"cd": {"envIdentifiers": list(envs), "serviceIdentifiers": ["svc"]}},
        "executionTriggerInfo": {"triggerType": "MANUAL", "triggeredBy": {"identifier": "ana", "extraInfo": {"email": "ana@example.com"}}},
        "layoutNodeMap": {"s1": {"nodeType": "Deployment", "nodeGroup": "STAGE", "nodeIdentifier": "Deploy", "name": "Deploy",
                                 "status": status, "startTs": start, "endTs": end, "failureInfo": {"message": ""}}},
    }


def page(rows, last=True):
    return ok({"content": rows, "totalElements": len(rows), "last": last})


# --- client -------------------------------------------------------------------------------


def test_query_is_a_template_and_encodes_values():
    q = client.query({"projectIdentifier": "p{{x}}", "status": ["Failed", "Errored"], "empty": ""})
    assert q.startswith("accountIdentifier={{HARNESS_ACCOUNT_ID:trim:url}}&orgIdentifier={{HARNESS_ORG_ID:trim:url}}&")
    assert "p%7B%7Bx%7D%7D" in q and "status=Failed&status=Errored" in q and "empty" not in q
    assert "orgIdentifier" not in client.query({}, org=False)


def test_argv_never_holds_the_key_and_expands_acl_body():
    argv = client.argv_for("POST", "authz/api/acl", body={"permissions": [{"a": client.ACCOUNT, "o": client.ORG, "x": "{{y}}"}]}, org=False, expand=True)
    assert "x-api-key: {{HARNESS_PLATFORM_API_KEY:trim}}" in argv
    body = argv[argv.index("--expand-data") + 1]
    assert '"{{HARNESS_ACCOUNT_ID:trim:json}}"' in body and '"{{HARNESS_ORG_ID:trim:json}}"' in body
    assert "{{y}}" not in body and json.loads(body.replace("{{HARNESS_ACCOUNT_ID:trim:json}}", "a").replace("{{HARNESS_ORG_ID:trim:json}}", "o"))["permissions"][0]["x"] == "{{y}}"


@pytest.mark.parametrize(
    "answer, code",
    [
        (err(401, "INVALID_TOKEN", "Token is not valid."), "permission_denied"),
        (err(403, "NG_ACCESS_DENIED", "Missing permission core_pipeline_view"), "permission_denied"),
        (err(400, "INVALID_REQUEST", "Invalid request: Plan Execution Summary does not exist or has been deleted"), "not_found"),
        (err(400, "INVALID_REQUEST", "Invalid request: size must be a number"), "invalid_input"),
        (err(404, "RESOURCE_NOT_FOUND_EXCEPTION", "no such path"), "not_found"),
        (err(429, "TOO_MANY_REQUESTS", "slow down"), "rate_limited"),
        (err(503, "UNEXPECTED", "down"), "unreachable"),
    ],
)
def test_error_mapping(answer, code):
    with pytest.raises(RwError) as exc:
        client.call(Ctx([answer]), "GET", "ng/api/projects")
    assert exc.value.code == code
    assert client.status_of(exc.value) == answer[0]


def test_unset_variable_is_a_missing_credential():
    class Missing(Ctx):
        def run(self, argv, timeout=None, check=None):
            return subprocess.CompletedProcess(argv, 2, "", "curl: option --variable: variable expansion failure\n")

    with pytest.raises(RwError) as exc:
        client.call(Missing([]), "GET", "ng/api/projects")
    assert exc.value.code == "permission_denied" and "credential" in str(exc.value)


# --- util ---------------------------------------------------------------------------------


def test_time_forms():
    assert util.to_millis("24h", "since", NOW_MS) == NOW_MS - 86_400_000
    assert util.to_millis("now-30m", "since", NOW_MS) == NOW_MS - 1_800_000
    assert util.to_millis("2026-12-10T05:00:00Z", "since", NOW_MS) == NOW_MS - 3_600_000
    assert util.to_millis("1796878968000", "since", NOW_MS) == 1796878968000
    assert util.to_millis("", "since", NOW_MS) is None
    with pytest.raises(RwError):
        util.to_millis("yesterday", "since", NOW_MS)


def test_identifiers_refuse_paths():
    assert util.identifiers("LCPRODUS, LC_DM,LCPRODUS", "project") == ["LCPRODUS", "LC_DM"]
    for bad in ("a/b", "1abc", "x y"):
        with pytest.raises(RwError):
            util.identifier(bad, "project")


def test_statuses_are_case_insensitive():
    assert ex.statuses("failed, APPROVAL_REJECTED,success") == ["Failed", "ApprovalRejected", "Success"]
    with pytest.raises(RwError):
        ex.statuses("broken")


# --- executions ---------------------------------------------------------------------------


def test_compact_execution():
    row = ex.compact(summary("E1", "Failed", NOW_MS - 600_000, NOW_MS - 60_000) | {"executionErrorInfo": {"message": "boom"}})
    assert row["ended"] and row["status"] == "Failed" and row["failureMessage"] == "boom"
    assert row["durationSeconds"] == 540 and row["environments"] == ["Prod"] and row["tags"] == ["release:356"]
    assert row["triggeredBy"] == "ana" and row["stages"][0]["identifier"] == "Deploy"
    running = ex.compact(summary("E2", "Running", NOW_MS))
    assert not running["ended"] and running["endTime"] is None


def test_steps_follow_the_graph_and_skip_structure():
    graph = {
        "rootNodeId": "st",
        "nodeMap": {
            "st": {"name": "Deploy", "identifier": "Deploy", "baseFqn": "pipeline.stages.Deploy", "stepType": "DEPLOYMENT_STAGE_STEP", "status": "Success"},
            "ex": {"name": "Execution", "identifier": "execution", "baseFqn": "pipeline.stages.Deploy.spec.execution", "stepType": "NG_EXECUTION"},
            "a": {"name": "First", "identifier": "First", "baseFqn": "pipeline.stages.Deploy.spec.execution.steps.First", "stepType": "ShellScript", "status": "Success", "stepParameters": {"x": 1}, "startTs": 1, "endTs": 2001},
            "f": {"name": "parallel1", "identifier": "parallel1", "stepType": "NG_FORK"},
            "b": {"name": "Apply", "identifier": "Apply_1", "baseFqn": "pipeline.stages.Deploy.spec.execution.steps.Apply_1", "stepType": "ShellScript", "status": "Success", "stepParameters": {"target": "one"}},
            "c": {"name": "Apply", "identifier": "Apply_2", "baseFqn": "pipeline.stages.Deploy.spec.execution.steps.Apply_2", "stepType": "ShellScript", "status": "Failed", "failureInfo": {"message": "bad"}, "stepParameters": {"target": "two"}},
            "d": {"name": "Last", "identifier": "Last", "baseFqn": "pipeline.stages.Deploy.spec.execution.steps.Last", "stepType": "Http", "status": "Skipped"},
        },
        "nodeAdjacencyListMap": {
            "st": {"children": ["ex"], "nextIds": []}, "ex": {"children": ["a"], "nextIds": []},
            "a": {"children": [], "nextIds": ["f"]}, "f": {"children": ["b", "c"], "nextIds": ["d"]},
            "b": {"children": [], "nextIds": []}, "c": {"children": [], "nextIds": []}, "d": {"children": [], "nextIds": []},
        },
    }
    rows = ex.steps(graph)
    assert [r["identifier"] for r in rows] == ["First", "Apply_1", "Apply_2", "Last"]
    assert rows[0]["stage"] == "Deploy" and rows[0]["durationSeconds"] == 2 and rows[2]["failureMessage"] == "bad"


def test_large_step_parameters_are_cut():
    params, cut = ex._params({"stepParameters": {"script": "x" * 5000}})
    assert cut and len(params["_truncated"]) == ex.MAX_PARAMS_CHARS


# --- events -------------------------------------------------------------------------------


def test_first_poll_emits_nothing_and_remembers_running():
    ctx = Ctx([page([summary("R1", "Running", NOW_MS - 120_000), summary("E1", "Failed", NOW_MS - 900_000, NOW_MS - 60_000)])])
    out, cursor = events.poll(ctx, "failed", "", {"project": ["P1"]}, "", 10, 24, 5)
    assert out == []
    at, since, running = events.parse_cursor(cursor)
    assert at == since == NOW_MS and running == {"R1": ["P1", NOW_MS - 120_000]}
    body = json.loads(ctx.calls[0][2])
    assert body["timeRange"]["startTime"] == NOW_MS - 24 * 3_600_000 and "status" not in body


def test_poll_reports_ends_since_the_last_poll_by_condition():
    prev = NOW_MS - 120_000
    cursor = events.make_cursor(prev, prev - 3_600_000, {"R1": ["P1", NOW_MS - 7_200_000]})
    rows = [
        summary("R1", "Failed", NOW_MS - 7_200_000, NOW_MS - 30_000),             # was running, failed now
        summary("S1", "Success", NOW_MS - 300_000, NOW_MS - 10_000),              # new success
        summary("A1", "Aborted", NOW_MS - 300_000, NOW_MS - 20_000),              # aborted: completed only
        summary("O1", "Failed", NOW_MS - 7_000_000, NOW_MS - 3_000_000),          # ended long ago
        summary("R2", "Running", NOW_MS - 50_000),
    ]
    failed, next_cursor = events.poll(Ctx([page(rows)]), "failed", cursor, {"project": ["P1"]}, "", 10, 24, 5)
    assert [e["subject"]["key"] for e in failed] == ["R1"]
    assert failed[0]["kind"] == "created" and failed[0]["self"] is False
    assert failed[0]["match"] == {"project": "P1", "pipeline": "Deploy", "status": "Failed", "module": ["cd"], "environment": ["Prod"]}
    assert events.parse_cursor(next_cursor)[2] == {"R2": ["P1", NOW_MS - 50_000]}
    ctx = Ctx([page(rows)])
    done, _ = events.poll(ctx, "completed", cursor, {"project": ["P1"]}, "", 10, 24, 5)
    assert [e["subject"]["key"] for e in done] == ["R1", "A1", "S1"]
    assert json.loads(ctx.calls[0][2])["timeRange"]["startTime"] == NOW_MS - 7_200_000


def test_poll_without_project_filter_lists_projects_and_honours_the_setting():
    listing = ok({"content": [{"project": {"identifier": "P1"}}, {"project": {"identifier": "P2"}}], "totalPages": 1})
    ctx = Ctx([listing, page([])])
    events.poll(ctx, "failed", "", {}, "P2", 10, 24, 5)
    assert "ng/api/projects" in ctx.calls[0][1] and "projectIdentifier=P2" in ctx.calls[1][1]
    with pytest.raises(RwError) as exc:
        events.poll(Ctx([err(404, "RESOURCE_NOT_FOUND_EXCEPTION", "x")]), "failed", "", {}, "", 10, 24, 5)
    assert exc.value.code == "not_found"


def test_bad_cursor():
    with pytest.raises(RwError) as exc:
        events.poll(Ctx([]), "failed", "garbage", {"project": ["P1"]}, "", 10, 24, 5)
    assert exc.value.code == "invalid_input"


def test_webhook_refetches_and_filters_by_condition():
    body = {"eventData": {"planExecutionId": "E1", "projectIdentifier": "P1", "eventType": "PipelineFailed"}}
    detail = ok({"pipelineExecutionSummary": summary("E1", "Failed", NOW_MS - 600_000, NOW_MS - 60_000), "executionGraph": None})
    ctx = Ctx([detail])
    out = events.from_webhook(ctx, "failed", body)
    assert len(out) == 1 and "execution/v2/E1" in ctx.calls[0][1] and "projectIdentifier=P1" in ctx.calls[0][1]
    running = ok({"pipelineExecutionSummary": summary("E1", "Running", NOW_MS), "executionGraph": None})
    assert events.from_webhook(Ctx([running]), "completed", body) == []
    with pytest.raises(RwError):
        events.from_webhook(Ctx([]), "failed", {"eventData": {}})


# --- check --------------------------------------------------------------------------------


def test_parse_rules():
    assert check.parse({"permission": "core_pipeline_view"}) == ("core_pipeline_view", "PIPELINE")
    assert check.parse({"permission": "core_environmentgroup_view"}) == ("core_environmentgroup_view", "ENVIRONMENT_GROUP")
    assert check.parse({"permission": "chaos_experiment_view"}) == ("chaos_experiment_view", None)
    assert check.parse({"permission": "chaos_experiment_view", "resourceType": "CHAOS_EXPERIMENT"})[1] == "CHAOS_EXPERIMENT"
    assert check.parse({"scope": "problems.read"}) is None


def test_acl_verdicts_and_principal():
    listing = ok({"content": [{"project": {"identifier": "P1"}}, {"project": {"identifier": "P2"}}], "totalPages": 1})
    acl = ok({
        "principal": {"principalIdentifier": "runwhen", "principalType": "SERVICE_ACCOUNT"},
        "accessControlList": [
            {"permission": "core_pipeline_view", "permitted": True},
            {"permission": "core_pipeline_view", "permitted": True},
            {"permission": "core_pipeline_execute", "permitted": True},
            {"permission": "core_pipeline_execute", "permitted": False},
            {"permission": "core_project_view", "permitted": False},
            {"permission": "core_project_view", "permitted": False},
        ],
    })
    ctx = Ctx([listing, acl])
    rules = [{"permission": "core_pipeline_view"}, {"permission": "core_pipeline_execute"}, {"permission": "core_project_view"}, {"table": "incident"}]
    out = check.check(ctx, rules)
    verdicts = [r["verdict"] for r in out["access"]["rules"]]
    assert verdicts == ["granted", "partial", "denied", "unverified"]
    assert out["access"]["rules"][1]["scope"] == ["P1"]
    assert out["identity"]["principalIdentifier"] == "runwhen" and out["identity"]["source"] == "acl"
    sent = json.loads(ctx.calls[1][2].replace("{{HARNESS_ACCOUNT_ID:trim:json}}", "A").replace("{{HARNESS_ORG_ID:trim:json}}", "O"))
    assert sent["permissions"][0]["resourceScope"] == {"accountIdentifier": "A", "orgIdentifier": "O", "projectIdentifier": "P1"}
    assert sent["permissions"][4] == {"resourceScope": {"accountIdentifier": "A", "orgIdentifier": "O"}, "resourceType": "PROJECT", "resourceIdentifier": "P1", "permission": "core_project_view"}


def test_probe_fallback_with_configured_projects():
    missing = err(404, "RESOURCE_NOT_FOUND_EXCEPTION", "no mock")
    ctx = Ctx([missing, missing, ok({"content": []}), err(403, "NG_ACCESS_DENIED", "Missing permission")])
    rules = [{"permission": "core_pipeline_view"}, {"permission": "core_project_view"}, {"permission": "core_pipeline_execute"}]
    out = check.check(ctx, rules, "P1,P2")
    rows = out["access"]["rules"]
    assert [r["verdict"] for r in rows] == ["partial", "unverified", "unverified"]
    assert rows[0]["scope"] == ["P1"]
    assert out["identity"] == {"source": "probe", "projects": ["P1", "P2"], "projectsFrom": "configured", "note": out["identity"]["note"]}


def test_probe_without_projects_is_unverified_and_401_fails():
    missing = err(404, "RESOURCE_NOT_FOUND_EXCEPTION", "no mock")
    out = check.check(Ctx([missing, missing]), [{"permission": "core_pipeline_view"}])
    assert out["access"]["rules"][0]["verdict"] == "unverified"
    with pytest.raises(RwError) as exc:
        check.check(Ctx([err(401, "INVALID_TOKEN", "Token is not valid.")]), [{"permission": "core_pipeline_view"}])
    assert exc.value.code == "permission_denied"


def test_no_rules_good_key_is_ok_and_contacts_harness():
    ctx = Ctx([ok({"content": [{"project": {"identifier": "P1"}}], "totalPages": 1})])
    out = check.check(ctx, [])
    assert out["access"]["rules"] == []
    assert len(ctx.calls) == 1 and ctx.calls[0][0] == "GET" and "ng/api/projects" in ctx.calls[0][1]


def test_no_rules_bad_key_is_permission_denied():
    ctx = Ctx([err(401, "INVALID_TOKEN", "Token is not valid.")])
    with pytest.raises(RwError) as exc:
        check.check(ctx, [])
    assert exc.value.code == "permission_denied"
    assert len(ctx.calls) == 1


def test_no_rules_listing_404_is_not_found():
    ctx = Ctx([err(404, "RESOURCE_NOT_FOUND_EXCEPTION", "no such path")])
    with pytest.raises(RwError) as exc:
        check.check(ctx, [])
    assert exc.value.code == "not_found"
    assert len(ctx.calls) == 1


def test_no_rules_listing_403_is_still_ok():
    answer = err(403, "NG_ACCESS_DENIED", "Missing permission")
    ctx = Ctx([answer])
    out = check.check(ctx, [])
    assert out["access"]["rules"] == []
    assert len(ctx.calls) == 1
    assert answer[1]["code"] == "NG_ACCESS_DENIED"


def test_no_rules_listing_403_without_harness_envelope_is_permission_denied():
    class HtmlCtx(Ctx):
        def run(self, argv, timeout=None, check=None):
            self.calls.append(("GET", argv[argv.index("--expand-url") + 1], None))
            return subprocess.CompletedProcess(argv, 0, "<html>Forbidden</html>\n403\n", "")

    ctx = HtmlCtx([])
    with pytest.raises(RwError) as exc:
        check.check(ctx, [])
    assert exc.value.code == "permission_denied"
    assert len(ctx.calls) == 1


# --- explore ------------------------------------------------------------------------------


@pytest.mark.parametrize("method, path", [
    ("GET", "ng/api/projects"), ("GET", "/gateway/pipeline/api/pipelines/execution/v2/abc-DEF_1"),
    ("POST", "pipeline/api/pipelines/execution/summary"), ("GET", "pipeline/api/pipelines/My_Pipe"),
])
def test_explore_allows_reads(method, path):
    assert explore.normalize(method, path)[0] == method


@pytest.mark.parametrize("method, path", [
    ("GET", "ng/api/v2/secrets"), ("GET", "ng/api/apikey"), ("GET", "ng/api/token"), ("DELETE", "ng/api/projects/x"),
    ("POST", "pipeline/api/pipelines/execute/x"), ("GET", "pipeline/api/pipelines/list"), ("GET", "ng/api/projects/../v2/secrets"),
    ("GET", "ng/api/projects?x=1"), ("PUT", "pipeline/api/pipelines/x"),
])
def test_explore_denies(method, path):
    with pytest.raises(RwError) as exc:
        explore.normalize(method, path)
    assert exc.value.code == "invalid_input"


def test_explore_params_and_body():
    with pytest.raises(RwError):
        explore.clean_params({"accountIdentifier": "other"})
    assert explore.clean_params({"status": ["Failed", "Errored"], "size": 5}) == {"status": ["Failed", "Errored"], "size": 5}
    assert explore.clean_body("pipeline/api/pipelines/list", {}) == {"filterType": "PipelineSetup"}
    with pytest.raises(RwError):
        explore.clean_body("pipeline/api/pipelines/list", {"filterType": "PipelineExecution"})


def test_explore_bound_cuts_lists():
    doc, omitted = explore.bound({"content": [{"x": "y" * 100}] * 100, "totalElements": 100}, 3000)
    assert omitted["content"] > 0 and len(json.dumps(doc)) <= 3100


# --- discovery ----------------------------------------------------------------------------


def test_discovery_uses_configured_projects_when_listing_is_missing():
    resource = {"type": "harness/connection", "path": "harness/connections/acme"}
    pipelines = ok({"content": [{"identifier": "Deploy", "name": "Deploy", "modules": ["cd"], "stageNames": ["Deploy"],
                                 "executionSummaryInfo": {"deployments": [1, 0], "numOfErrors": [1, 0], "lastExecutionId": "E1",
                                                          "lastExecutionStatus": "Failed", "lastExecutionTs": NOW_MS}}],
                    "totalElements": 1, "last": True})
    ctx = Ctx([err(404, "RESOURCE_NOT_FOUND_EXCEPTION", "no mock"), pipelines], resource=resource)
    outputs, sync = discovery.discover(ctx, "P1", 100)
    assert outputs["summary"]["counts"] == {"project": 1, "pipeline": 1}
    assert outputs["resources"]["projectsFrom"] == "configured"
    partitions = sync["commit"]["partitions"]
    assert partitions[1]["parentPath"] == "harness/connections/acme/projects/P1" and partitions[1]["status"] == "complete"
    doc = sync["batches"][0]["items"][1]["document"]
    assert doc["lastExecution"]["status"] == "Failed" and doc["last7Days"] == {"executions": 1, "failed": 1}


def test_discovery_without_projects_fails_the_partition():
    resource = {"type": "harness/connection", "path": "harness/connections/acme"}
    ctx = Ctx([err(403, "NG_ACCESS_DENIED", "denied")], resource=resource)
    outputs, sync = discovery.discover(ctx, "", 100)
    assert sync["commit"]["partitions"][0]["status"] == "forbidden" and ctx.errors[0][0] == "permission_denied"


# --- auth ---------------------------------------------------------------------------------


def write_ref(tmp_path, value):
    ref = tmp_path / "ref"
    ref.mkdir()
    (ref / "platformApiKey").write_text(value)
    return str(ref)


def env_for(tmp_path, key, url="https://app.harness.io/", account="acct1", org="default"):
    return {"RW_AUTH_REF_DIR": write_ref(tmp_path, key), "RW_AUTH_INPUT_BASE_URL": url,
            "RW_AUTH_INPUT_ACCOUNT_ID": account, "RW_AUTH_INPUT_ORG_ID": org}


def test_auth_builds_the_environment(tmp_path):
    pairs = dict(auth.build(env_for(tmp_path, "sat.acct1.0123456789abcdef01234567.secretpart\n")))
    assert pairs == {"HARNESS_ENDPOINT": "https://app.harness.io", "HARNESS_ACCOUNT_ID": "acct1",
                     "HARNESS_ORG_ID": "default", "HARNESS_PLATFORM_API_KEY": "sat.acct1.0123456789abcdef01234567.secretpart"}


@pytest.mark.parametrize("key, url, account, org", [
    ("sat.other.id.secret", "https://app.harness.io", "acct1", "default"),
    ("sat.acct1.id.secret", "https://app.harness.io/gateway", "acct1", "default"),
    ("sat.acct1.id.secret", "https://app.harness.io", "acct1", "my-org"),
    ("two words", "https://app.harness.io", "acct1", "default"),
])
def test_auth_refuses(tmp_path, key, url, account, org):
    out = tmp_path / "out.env"
    error = tmp_path / "error.json"
    env = env_for(tmp_path, key, url, account, org) | {"RW_AUTH_OUT_ENV": str(out), "RW_AUTH_OUT_ERROR": str(error)}
    assert auth.main(env) == 1
    message = json.loads(error.read_text())
    assert message["code"] == "invalid_input" and "secret" not in message["message"]
    assert not out.exists()
