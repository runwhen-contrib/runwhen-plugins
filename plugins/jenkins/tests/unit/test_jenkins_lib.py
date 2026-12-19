"""Pure parts of jenkins_base and the auth script, with the real SDK's RwError."""

import importlib.util
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote

import pytest
from runwhen_capability import RwError

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "connectors/jenkins/lib/jenkins_base"
SPEC = importlib.util.spec_from_file_location(
    "jenkins_unit", PACKAGE / "__init__.py", submodule_search_locations=[str(PACKAGE)]
)
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)
names = importlib.import_module("jenkins_unit.names")
client = importlib.import_module("jenkins_unit.client")
util = importlib.import_module("jenkins_unit.util")
walk = importlib.import_module("jenkins_unit.walk")
check = importlib.import_module("jenkins_unit.check")
events = importlib.import_module("jenkins_unit.events")
explore = importlib.import_module("jenkins_unit.explore")
discovery = importlib.import_module("jenkins_unit.discovery")
builds = importlib.import_module("jenkins_unit.builds")

AUTH_SPEC = importlib.util.spec_from_file_location("jenkins_auth", ROOT / "connectors/jenkins/auth/api_token.py")
auth = importlib.util.module_from_spec(AUTH_SPEC)
AUTH_SPEC.loader.exec_module(auth)

NOW = datetime(2026, 12, 10, 6, 0, 0, tzinfo=timezone.utc)
JOB = "Deployment/Pre-Deployment Checks/00. All Deployemnt Checks"


class Ctx:
    """Answers each curl call with the next (status, body[, header line]) and records the URLs."""

    def __init__(self, answers, resource=None):
        self.answers = list(answers)
        self.urls = []
        self.errors = []
        self.resource = resource

    def now(self):
        return NOW

    def error(self, code, message, scope=None):
        self.errors.append((code, message))

    def run(self, argv, timeout=None, check=None):
        self.urls.append(unquote(argv[argv.index("--expand-url") + 1]))
        answer = self.answers.pop(0)
        status, body = answer[0], answer[1]
        line = answer[2] if len(answer) > 2 else "2.516.3|"
        text = body if isinstance(body, str) else json.dumps(body)
        return subprocess.CompletedProcess(argv, 0, f"{text}\n{line}\n{status}", "")


# --- names -------------------------------------------------------------------------------


def test_item_path_and_resource_name_round_trip():
    assert names.item_path(JOB) == "/job/Deployment/job/Pre-Deployment%20Checks/job/00.%20All%20Deployemnt%20Checks"
    assert names.item_path("") == ""
    name = names.resource_name(JOB)
    assert "/" not in name and " " not in name
    assert names.from_resource_name(name) == JOB
    branch = "repo/feature%2Fx"            # multibranch branch jobs hold an encoded `/`
    assert names.from_resource_name(names.resource_name(branch)) == branch
    assert names.item_path(branch) == "/job/repo/job/feature%252Fx"


@pytest.mark.parametrize(
    "given, full, build",
    [
        (JOB, JOB, None),
        (names.resource_name(JOB), JOB, None),
        ("https://ci.example.com/jenkins/job/Deployment/job/Pre-Deployment%20Checks/job/00.%20All%20Deployemnt%20Checks/15907/console", JOB, "15907"),
        ("/job/Deployment/job/Pre-Deployment%20Checks/", "Deployment/Pre-Deployment Checks", None),
        ("job/a/lastFailedBuild/", "a", "lastFailedBuild"),
        ("Deployment", "Deployment", None),
    ],
)
def test_parse_item(given, full, build):
    assert names.parse_item(given) == (full, build)


@pytest.mark.parametrize("bad", ["", "a//b", "a/../b", "https://ci.example.com/view/all/"])
def test_parse_item_refuses(bad):
    with pytest.raises(RwError) as err:
        names.parse_item(bad)
    assert err.value.code == "invalid_input"


def test_build_ref():
    assert names.build_ref("") == "lastBuild"
    assert names.build_ref("#42") == "42"
    assert names.build_ref("lastFailedBuild") == "lastFailedBuild"
    with pytest.raises(RwError):
        names.build_ref("latest")
    with pytest.raises(RwError):
        names.build_ref("0")


def test_ancestors_and_parent():
    assert names.ancestors(JOB) == ["Deployment", "Deployment/Pre-Deployment Checks"]
    assert names.parent(JOB) == "Deployment/Pre-Deployment Checks"
    assert names.parent("top") == ""


# --- client ------------------------------------------------------------------------------


def test_argv_keeps_secrets_out_and_encodes_query():
    argv = client.argv_for("/api/json", {"tree": "jobs[name]{0,5}"})
    joined = " ".join(argv)
    assert "{{JENKINS_API_TOKEN:trim}}" in joined and "--expand-user" in argv
    assert argv[argv.index("--expand-url") + 1] == "{{JENKINS_URL:trim}}/api/json?tree=jobs%5Bname%5D%7B0%2C5%7D"
    with pytest.raises(RwError):
        client.url_for("/job/{{JENKINS_API_TOKEN}}/api/json")


def test_parse_output_with_headers():
    answer = client.parse_output("line1\nline2\n\n2.516.3|637|true|\n200", ("x-text-size", "x-more-data"))
    assert answer.body == "line1\nline2\n"
    assert answer.status == 200 and answer.version == "2.516.3"
    assert answer.headers == {"x-text-size": "637", "x-more-data": "true"}


@pytest.mark.parametrize(
    "status, body, code",
    [
        (401, "<html><title>Error 401 Unauthorized</title><p>Invalid password/token for user: svc</p></html>", "permission_denied"),
        (403, "<html><h1>Access Denied</h1><p>svc-runwhen is missing the Overall/Read permission</p></html>", "permission_denied"),
        (404, "<html><tr><th>MESSAGE:</th><td>Not Found</td></tr></html>", "not_found"),
        (302, "", "invalid_input"),
        (503, "<html><title>Jenkins is getting ready to work</title></html>", "unreachable"),
    ],
)
def test_error_mapping(status, body, code):
    with pytest.raises(RwError) as err:
        client.get_json(Ctx([(status, body, "2.516.3|https://sso.example.com/login")]), "/api/json")
    assert err.value.code == code
    assert err.value.details["status"] == status


def test_missing_permission_message():
    body = "<html><h1>Access Denied</h1><p>svc-runwhen is missing the Overall/Read permission</p></html>"
    assert client.page_message(body, 403) == "svc-runwhen is missing the Overall/Read permission"


def test_html_200_without_jenkins_header_is_explained():
    with pytest.raises(RwError) as err:
        client.get_json(Ctx([(200, "<html>Sign in</html>", "|")]), "/api/json")
    assert "X-Jenkins" in str(err.value)


def test_curl_failures():
    class Fail(Ctx):
        def run(self, argv, timeout=None, check=None):
            return subprocess.CompletedProcess(argv, self.rc, "", self.stderr)

    ctx = Fail([])
    ctx.rc, ctx.stderr = 2, "curl: option --variable: variable expansion failure"
    with pytest.raises(RwError) as err:
        client.get_json(ctx, "/api/json")
    assert err.value.code == "permission_denied"
    ctx.rc, ctx.stderr = 7, "curl: (7) Failed to connect"
    with pytest.raises(RwError) as err:
        client.get_json(ctx, "/api/json")
    assert err.value.code == "unreachable"


# --- util --------------------------------------------------------------------------------


def test_status_of():
    assert util.status_of({"color": "red_anime"}) == ("failing", True)
    assert util.status_of({"color": "blue"}) == ("passing", False)
    assert util.status_of({"lastCompletedBuild": {"result": "UNSTABLE"}}) == ("unstable", False)
    assert util.status_of({"color": "blue", "disabled": True})[0] == "disabled"


def test_causes_and_parameters():
    build = {
        "actions": [
            {"_class": "hudson.model.CauseAction", "causes": [
                {"_class": "hudson.triggers.TimerTrigger$TimerTriggerCause", "shortDescription": "Started by timer"},
                {"_class": "hudson.model.Cause$UserIdCause", "shortDescription": "Started by user Ana", "userId": "ana"},
            ]},
            {},
            {"_class": "hudson.model.ParametersAction", "parameters": [
                {"_class": "hudson.model.StringParameterValue", "name": "CELL", "value": "EU"},
                {"_class": "hudson.model.PasswordParameterValue", "name": "DB_PASSWORD", "value": "leaked?"},
            ]},
        ]
    }
    assert [c["trigger"] for c in util.causes(build)] == ["timer", "user"]
    assert util.triggers(build) == ["timer", "user"]
    params = util.parameters(build)
    assert params[0] == {"name": "CELL", "value": "EU", "type": "StringParameterValue"}
    assert params[1]["value"] == "<hidden>"


def test_completed_at():
    assert util.completed_at({"timestamp": 1000, "duration": 500, "result": "SUCCESS", "building": False}) == 1500
    assert util.completed_at({"timestamp": 1000, "duration": 0, "result": None, "building": True}) is None


# --- walk --------------------------------------------------------------------------------


def test_walk_reads_nested_levels_and_continues_at_the_boundary():
    deep = {"jobs": [{"_class": "com.cloudbees.hudson.plugins.folder.Folder", "name": "a", "fullName": "a", "jobs": [
        {"_class": "com.cloudbees.hudson.plugins.folder.Folder", "name": "b", "fullName": "a/b", "jobs": [{"name": "c"}]},
    ]}]}
    below = {"jobs": [{"_class": "hudson.model.FreeStyleProject", "name": "c", "fullName": "a/b/c", "color": "red"}]}
    ctx = Ctx([(200, deep), (200, below)])
    result = walk.walk(ctx, [""], "name,fullName,color", 100, depth=2)
    assert [i["fullName"] for i in result.items] == ["a", "a/b", "a/b/c"]
    assert result.items[1]["children"] == ["a/b/c"]
    assert result.complete and result.requests == 2
    assert ctx.urls[1].startswith("{{JENKINS_URL:trim}}/job/a/job/b/api/json?tree=")


def test_walk_cut_by_max_items_is_incomplete():
    doc = {"jobs": [{"name": f"j{i}", "fullName": f"j{i}", "color": "blue"} for i in range(5)]}
    result = walk.walk(Ctx([(200, doc)]), [""], "name", 3)
    assert len(result.items) == 3 and not result.complete


def test_walk_skips_multibranch_when_told():
    doc = {"jobs": [{"_class": "org.jenkinsci.plugins.workflow.multibranch.WorkflowMultiBranchProject", "name": "repo",
                     "fullName": "repo", "jobs": [{"name": "main", "fullName": "repo/main", "color": "blue"}]}]}
    result = walk.walk(Ctx([(200, doc)]), [""], "name", 100, descend=lambda f: util.kind_of(f) != "multibranch")
    assert [i["fullName"] for i in result.items] == ["repo"]
    assert result.items[0]["expanded"] is False


# --- check -------------------------------------------------------------------------------

RULES = [
    {"permission": "Overall/Read"},
    {"permission": "Job/Read"},
    {"permission": "Job/Read", "item": JOB},
    {"permission": "Job/Build"},
    {"scope": "problems.read"},
]


def verdicts(out):
    return [r["verdict"] for r in out["access"]["rules"]]


def test_check_granted():
    ctx = Ctx([
        (200, {"id": "svc-runwhen", "fullName": "svc-runwhen"}),
        (200, {"url": "https://ci/", "jobs": [{"name": "Deployment"}]}),
        (200, {"fullName": JOB}),
    ])
    out = check.check(ctx, RULES)
    assert verdicts(out) == ["granted", "granted", "granted", "unverified", "unverified"]
    assert out["principal"]["id"] == "svc-runwhen"
    assert out["controller"] == {"version": "2.516.3", "rootUrl": "https://ci/", "topLevelItems": 1}


def test_check_without_overall_read_denies_everything_jenkins():
    ctx = Ctx([(403, "<p>svc-runwhen is missing the Overall/Read permission</p>")])
    out = check.check(ctx, RULES)
    assert verdicts(out) == ["denied", "denied", "denied", "denied", "unverified"]
    assert "Overall/Read" in out["access"]["rules"][0]["evidence"]


def test_check_empty_controller_is_unverified_and_hidden_item_denied():
    ctx = Ctx([(200, {"id": "u", "fullName": "u"}), (200, {"jobs": []}), (404, "<p>Not Found</p>")])
    out = check.check(ctx, RULES[1:3])
    assert verdicts(out) == ["unverified", "denied"]


def test_check_bad_token_fails():
    with pytest.raises(RwError) as err:
        check.check(Ctx([(401, "<p>Invalid password/token for user: u</p>")]), RULES)
    assert err.value.code == "permission_denied"


def test_check_no_rules_good_token_is_ok_and_contacts_jenkins():
    ctx = Ctx([(200, {"id": "svc-runwhen", "fullName": "svc-runwhen"}), (200, {"url": "https://ci/", "jobs": [{"name": "Deployment"}]})])
    out = check.check(ctx, [])
    assert out["access"]["rules"] == []
    assert out["principal"]["id"] == "svc-runwhen"
    assert len(ctx.urls) >= 1 and "/me/api/json" in ctx.urls[0]


def test_check_no_rules_bad_token_fails():
    ctx = Ctx([(401, "<p>Invalid password/token for user: u</p>")])
    with pytest.raises(RwError) as err:
        check.check(ctx, [])
    assert err.value.code == "permission_denied"
    assert "/me/api/json" in ctx.urls[0]


def test_check_no_rules_me_forbidden_is_permission_denied():
    ctx = Ctx([(403, "<p>anonymous is missing the Overall/Read permission</p>")])
    with pytest.raises(RwError) as err:
        check.check(ctx, [])
    assert err.value.code == "permission_denied"
    assert "/me/api/json" in ctx.urls[0]


def test_check_no_rules_me_anonymous_is_permission_denied():
    ctx = Ctx([(200, {"id": "anonymous", "fullName": "anonymous"})])
    with pytest.raises(RwError) as err:
        check.check(ctx, [])
    assert err.value.code == "permission_denied"
    assert "/me/api/json" in ctx.urls[0]


# --- events ------------------------------------------------------------------------------

T0 = 1_796_879_220_000


def job_doc(number, result, start, duration=60_000):
    return {"jobs": [{"_class": "com.cloudbees.hudson.plugins.folder.Folder", "name": "Deployment", "fullName": "Deployment",
                      "jobs": [{"_class": "hudson.model.FreeStyleProject", "name": "check", "fullName": "Deployment/check",
                                "url": "https://ci/job/Deployment/job/check/",
                                "lastCompletedBuild": {"number": number, "result": result, "timestamp": start, "duration": duration}}]}]}


def build(number, result, start, duration=60_000):
    return {"number": number, "result": result, "building": False, "timestamp": start, "duration": duration,
            "url": f"https://ci/job/Deployment/job/check/{number}/", "description": None,
            "actions": [{"causes": [{"_class": "hudson.triggers.TimerTrigger$TimerTriggerCause", "shortDescription": "Started by timer"}]}]}


def test_first_poll_emits_nothing_and_marks_the_latest_completion():
    evs, cursor = events.poll(Ctx([(200, job_doc(7, "FAILURE", T0))]), "", {}, 10, 100)
    assert evs == []
    assert json.loads(cursor) == {"v": 1, "start": T0 + 60_000, "mark": T0 + 60_000, "recent": {}, "failing": {}}


def test_a_build_completed_before_the_subscription_never_opens_a_run():
    _, cursor = events.poll(Ctx([(200, job_doc(7, "FAILURE", T0))]), "", {}, 10, 100)
    ctx = Ctx([(200, job_doc(7, "FAILURE", T0)), (200, {"builds": [build(7, "FAILURE", T0)]})])
    evs, _ = events.poll(ctx, cursor, {}, 10, 100)
    assert evs == []


def test_red_streak_created_updated_closed():
    cursor = events.make_cursor(0, T0 + 60_000, {}, {})
    # build 8 fails
    ctx = Ctx([(200, job_doc(8, "FAILURE", T0 + 3_600_000)), (200, {"builds": [build(8, "FAILURE", T0 + 3_600_000), build(7, "SUCCESS", T0)]})])
    evs, cursor = events.poll(ctx, cursor, {}, 10, 100)
    assert [(e["kind"], e["version"]) for e in evs] == [("created", "0000000008")]
    assert evs[0]["match"] == {"folder": ["Deployment"], "job": "Deployment/check", "trigger": ["timer"], "result": "FAILURE"}
    assert evs[0]["subject"]["key"] == "Deployment/check"
    # the same build seen again (overlap) is not emitted twice
    ctx = Ctx([(200, job_doc(8, "FAILURE", T0 + 3_600_000)), (200, {"builds": [build(8, "FAILURE", T0 + 3_600_000)]})])
    evs, cursor = events.poll(ctx, cursor, {}, 10, 100)
    assert evs == []
    # 9 fails again, 10 passes: updated then closed, oldest first
    ctx = Ctx([(200, job_doc(10, "SUCCESS", T0 + 7_300_000)), (200, {"builds": [
        build(10, "SUCCESS", T0 + 7_300_000), build(9, "FAILURE", T0 + 7_200_000), build(8, "FAILURE", T0 + 3_600_000)]})])
    evs, cursor = events.poll(ctx, cursor, {}, 10, 100)
    assert [(e["kind"], e["version"], e["payload"]["failingSince"]) for e in evs] == [
        ("updated", "0000000009", 8), ("closed", "0000000010", 8)]
    assert json.loads(cursor)["failing"] == {}
    assert json.loads(cursor)["start"] == 0          # the subscription's start survives a closed streak


def test_aborted_changes_nothing_and_a_failing_job_that_vanishes_is_deleted():
    cursor = events.make_cursor(0, T0, {}, {"Deployment/gone": 3})
    ctx = Ctx([(200, job_doc(5, "ABORTED", T0 + 1000)), (200, {"builds": [build(5, "ABORTED", T0 + 1000)]})])
    evs, cursor = events.poll(ctx, cursor, {}, 10, 100)
    assert [(e["kind"], e["subject"]["key"], e["version"]) for e in evs] == [("deleted", "Deployment/gone", "0000000003~deleted")]
    assert json.loads(cursor)["start"] == 0 and json.loads(cursor)["failing"] == {}


def test_filter_scopes_the_walk_and_a_bad_cursor_is_refused():
    assert events.scope({"folder": ["Deployment/x", "Deployment", "Other"]}) == ["Deployment", "Other"]
    assert events.scope({}) == [""]
    with pytest.raises(RwError):
        events.poll(Ctx([(200, {"jobs": []})]), "not-json", {}, 10, 100)


# --- explore -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "api/json",
        "/queue/api/json",
        "job/Deployment/job/Pre-Deployment%20Checks/api/json",
        "job/a/lastFailedBuild/wfapi/describe",
        "job/a/42/testReport/api/json",
        "computer/(built-in)/api/json",
        "",
    ],
)
def test_explore_allows(path):
    explore.normalize(path)


@pytest.mark.parametrize(
    "path",
    [
        "script",
        "scriptText",
        "job/a/config.xml",
        "manage/api/json",
        "credentials/api/json",
        "job/a/42/consoleText",
        "job/a/../../script",
        "job/a/%2e%2e/api/json",
        "user/admin/api/json",
        "api/json?tree=x",
        "systemInfo",
        "api/xml",
    ],
)
def test_explore_denies(path):
    with pytest.raises(RwError) as err:
        explore.normalize(path)
    assert err.value.code == "invalid_input"


def test_explore_params_and_bound():
    assert explore.clean_params({"tree": "jobs[name]", "depth": 1}) == {"tree": "jobs[name]", "depth": "1"}
    for bad in ({"depth": 5}, {"xpath": "//x"}, {"tree": ["a"]}):
        with pytest.raises(RwError):
            explore.clean_params(bad)
    doc, omitted = explore.bound({"jobs": [{"name": "x" * 50}] * 100}, 1000)
    assert omitted["jobs"] > 0 and len(json.dumps(doc)) <= 1000


# --- discovery document ------------------------------------------------------------------


def test_discovery_document_for_a_job():
    item = {"_class": "hudson.model.FreeStyleProject", "fullName": JOB, "fullDisplayName": "D » P » 00", "color": "red",
            "lastCompletedBuild": {"number": 3, "result": "FAILURE", "timestamp": T0, "duration": 1000},
            "downstreamProjects": [{"fullName": "Deployment/deploy eu"}],
            "property": [{"parameterDefinitions": [{"name": "CELL", "type": "StringParameterDefinition"}]}]}
    doc = discovery.document(item)
    assert doc["status"] == "failing" and doc["kind"] == "freestyle"
    assert doc["parent"] == "Deployment%2FPre-Deployment%20Checks"
    assert doc["downstream"] == ["Deployment%2Fdeploy%20eu"]
    assert doc["parameters"] == [{"name": "CELL", "type": "StringParameterDefinition"}]


# --- build log ---------------------------------------------------------------------------


def test_build_log_reads_only_the_tail():
    log = "".join(f"line {i}\n" for i in range(1, 1001))
    size = len(log)
    tail = log[size - 100:]
    ctx = Ctx([
        (200, {"number": 7, "result": "FAILURE", "building": False}),
        (200, "", f"2.516.3|{size}||"),
        (200, tail, f"2.516.3|{size}||"),
    ])
    out = builds.get_build_log(ctx, JOB, "7", 3, "", 100)
    assert out["truncated"] and out["fromByte"] == size - 100
    assert out["text"].splitlines() == ["line 998", "line 999", "line 1000"]
    assert ctx.urls[1].endswith("/7/logText/progressiveText?start=0")
    assert ctx.urls[2].endswith(f"/7/logText/progressiveText?start={size - 100}")


def test_build_log_match():
    log = "ok\n[Check] Bit9 Connection ... FAILED: Unable to connect\nFinished: FAILURE\n"
    ctx = Ctx([(200, {"number": 7, "result": "FAILURE"}), (200, "", f"2.516.3|{len(log)}||"), (200, log, f"2.516.3|{len(log)}||")])
    out = builds.get_build_log(ctx, JOB, "", 200, "failed|finished", 100000)
    assert out["matchCount"] == 2 and out["matches"][0]["line"] == 2


# --- auth script -------------------------------------------------------------------------


def write_ref(tmp_path, user="svc-runwhen", token="11" + "a" * 32, keys=None):
    ref = tmp_path / "ref"
    ref.mkdir()
    for key, value in (keys if keys is not None else {"userId": user + "\n", "apiToken": token + "\n"}).items():
        (ref / key).write_text(value)
    return ref


def test_auth_builds_the_environment_with_a_context_path(tmp_path):
    ref = write_ref(tmp_path)
    env = {"RW_AUTH_REF_DIR": str(ref), "RW_AUTH_INPUT_CONTROLLER_URL": "https://ci.example.com/",
           "RW_AUTH_INPUT_CONTEXT_PATH": "jenkins/"}
    pairs = dict(auth.build(env))
    assert pairs["JENKINS_URL"] == "https://ci.example.com/jenkins"
    assert pairs["JENKINS_USER_ID"] == "svc-runwhen"
    assert pairs["JENKINS_API_TOKEN"] == "11" + "a" * 32
    env.pop("RW_AUTH_INPUT_CONTEXT_PATH")
    assert dict(auth.build(env))["JENKINS_URL"] == "https://ci.example.com"


@pytest.mark.parametrize(
    "inputs, user",
    [
        ({"RW_AUTH_INPUT_CONTROLLER_URL": "https://ci.example.com/jenkins"}, "svc"),
        ({"RW_AUTH_INPUT_CONTROLLER_URL": "https://ci.example.com", "RW_AUTH_INPUT_CONTEXT_PATH": "/a b"}, "svc"),
        ({"RW_AUTH_INPUT_CONTROLLER_URL": "https://ci.example.com", "RW_AUTH_INPUT_CONTEXT_PATH": "/x/../y"}, "svc"),
        ({"RW_AUTH_INPUT_CONTROLLER_URL": "https://ci.example.com"}, "svc x"),
        ({}, "svc"),
    ],
)
def test_auth_refuses_bad_inputs(tmp_path, inputs, user):
    ref = write_ref(tmp_path, user=user)
    out_err = tmp_path / "err"
    env = {"RW_AUTH_REF_DIR": str(ref), "RW_AUTH_OUT_ENV": str(tmp_path / "env"), "RW_AUTH_OUT_ERROR": str(out_err), **inputs}
    assert auth.main(env) == 1
    error = json.loads(out_err.read_text())
    assert error["code"] == "invalid_input" and "11aaaa" not in error["message"]


def test_auth_keeps_a_colon_in_the_token(tmp_path):
    ref = write_ref(tmp_path, token="11a:b")
    env = {"RW_AUTH_REF_DIR": str(ref), "RW_AUTH_INPUT_CONTROLLER_URL": "https://ci.example.com"}
    pairs = dict(auth.build(env))
    assert pairs["JENKINS_USER_ID"] == "svc-runwhen" and pairs["JENKINS_API_TOKEN"] == "11a:b"


@pytest.mark.parametrize("keys, named", [
    ({"userId": "svc\n"}, "apiToken"),
    ({"apiToken": "11aaaaaaaa\n"}, "userId"),
    ({"userId": "svc:x\n", "apiToken": "11aaaaaaaa\n"}, "userId"),
    ({"credentials": "svc:11aaaaaaaa\n"}, "userId"),
])
def test_auth_refuses_a_credential_without_both_keys(tmp_path, keys, named):
    ref = write_ref(tmp_path, keys=keys)
    out_err = tmp_path / "err"
    env = {"RW_AUTH_REF_DIR": str(ref), "RW_AUTH_OUT_ENV": str(tmp_path / "env"), "RW_AUTH_OUT_ERROR": str(out_err),
           "RW_AUTH_INPUT_CONTROLLER_URL": "https://ci.example.com"}
    assert auth.main(env) == 1
    error = json.loads(out_err.read_text())
    assert error["code"] == "invalid_input" and named in error["message"]
    assert "11aaaa" not in error["message"]


@pytest.mark.parametrize("full_name", ["Deployment/check", "folder/" + "job" * 100])
def test_event_payload_exposes_the_canonical_subject_key(full_name):
    event = events.envelope(
        "created", {"fullName": full_name}, build(8, "FAILURE", T0), "FAILING", 8
    )
    assert event["payload"]["jobKey"] == event["subject"]["key"]
    assert event["payload"]["jobKey"] == events.subject_key(full_name)
    assert len(event["payload"]["jobKey"]) <= 255
