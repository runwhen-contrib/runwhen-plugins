"""Pure parts of splunk_base and the auth scripts, with the real SDK's RwError."""

import base64
import filecmp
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
PACKAGE = ROOT / "connectors/splunk/lib/splunk_base"
SPEC = importlib.util.spec_from_file_location(
    "splunk_unit", PACKAGE / "__init__.py", submodule_search_locations=[str(PACKAGE)]
)
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)
spl = importlib.import_module("splunk_unit.spl")
util = importlib.import_module("splunk_unit.util")
client = importlib.import_module("splunk_unit.client")
alerts = importlib.import_module("splunk_unit.alerts")
check = importlib.import_module("splunk_unit.check")
saved = importlib.import_module("splunk_unit.saved")
triage = importlib.import_module("splunk_unit.triage")
discovery = importlib.import_module("splunk_unit.discovery")


def load_auth(name):
    spec = importlib.util.spec_from_file_location(f"splunk_auth_{name}", ROOT / f"connectors/splunk/auth/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


token_auth = load_auth("token")
password_auth = load_auth("password")

NOW = datetime(2026, 12, 17, 21, 40, 0, tzinfo=timezone.utc)


class Ctx:
    """Answers each curl call with the next (status, body) and records the argv."""

    def __init__(self, answers, settings=None):
        self.answers = list(answers)
        self.argvs = []
        self.errors = []
        self.settings = SimpleNamespace(**(settings or {}))

    def now(self):
        return NOW

    def run(self, argv, timeout=None, check=None):
        self.argvs.append(argv)
        status, body = self.answers.pop(0)
        text = json.dumps(body) if body is not None else ""
        return subprocess.CompletedProcess(argv, 0, text + f"\n{status}\n", "")

    def error(self, code, message, scope=None):
        self.errors.append(code)


# ------------------------------------------------------------------ SPL guard

def test_normalize_prefixes_search_and_keeps_generating_commands():
    assert spl.normalize("index=web error") == "search index=web error"
    assert spl.normalize("  search index=web") == "search index=web"
    assert spl.normalize("| tstats count where index=* by host") == "| tstats count where index=* by host"


@pytest.mark.parametrize(
    "query",
    [
        "index=web | collect index=summary",
        "index=web | outputlookup hosts.csv",
        "| rest /services/storage/passwords",
        "index=web | sendemail to=x@example.com",
        "index=web | delete",
        "index=web | appendcols [search index=web | collect index=s]",
        'index=web | map search="search index=web | outputlookup x.csv"',
        "index=web | SCRIPT python foo",
    ],
)
def test_normalize_refuses_commands_that_write_or_act(query):
    with pytest.raises(RwError) as exc:
        spl.normalize(query)
    assert exc.value.code == "invalid_input"


def test_normalize_reads_quoted_text_as_text():
    assert spl.normalize('index=web | eval note="a | delete b" | stats count by note')


def test_normalize_refuses_empty():
    with pytest.raises(RwError):
        spl.normalize("   ")


def test_indexes_in_reads_index_terms_and_expands_wildcards():
    query = 'index=cards_auth_prod OR index="hsm_prod" OR index IN (mqprod, "zos_prod") index!=main'
    assert spl.indexes_in(query) == ["cards_auth_prod", "hsm_prod", "mqprod", "zos_prod"]
    known = ["cards_auth_prod", "cards_ws_prod", "hsm_prod", "_internal"]
    assert spl.indexes_in("index=cards_*", known) == ["cards_auth_prod", "cards_ws_prod"]
    assert spl.indexes_in("index=*", known) == ["cards_auth_prod", "cards_ws_prod", "hsm_prod"]
    assert spl.indexes_in("index=_*", known) == ["_internal"]
    assert spl.indexes_in("index=cards_*") == ["cards_*"]
    assert spl.indexes_in("index=nomatch_*", known) == []


# ------------------------------------------------------------------ times and fields

@pytest.mark.parametrize(
    "value,expected",
    [("-24h", "-24h"), ("24h", "-24h"), ("-7d@d", "-7d@d"), ("@d", "@d"), ("now", "now"), ("1797543600", "1797543600"),
     ("2026-12-17T21:40:00Z", "1797543600"), ("", "-15m")],
)
def test_splunk_time(value, expected):
    assert util.splunk_time(value, "earliest", "-15m") == expected


@pytest.mark.parametrize("value", ["rt-5m", "yesterday", "-24 hours"])
def test_splunk_time_refuses(value):
    with pytest.raises(RwError):
        util.splunk_time(value, "earliest", "-15m")


def test_epoch_from_splunk_formats():
    assert util.epoch_from("2026-12-17T21:18:53+0000") == util.epoch_from("2026-12-17T21:18:53Z")
    assert util.epoch_from("1797542345") == 1797542345.0
    assert util.iso_from_epoch("1797543600") == "2026-12-17T21:40:00.000Z"
    assert util.iso_from_epoch("") is None


def test_trim_fields_keeps_time_and_raw():
    fields, rows = util.trim_fields(
        ["_bkt", "_time", "_raw", "host", "date_hour", "linecount"],
        [{"_bkt": "x", "_time": "t", "_raw": "r", "host": "h", "date_hour": "1", "linecount": "1"}],
    )
    assert fields == ["_time", "_raw", "host"] and rows == [{"_time": "t", "_raw": "r", "host": "h"}]


# ------------------------------------------------------------------ client

def test_argv_keeps_the_credential_in_templates():
    argv = client.argv_for("POST", "services/search/v2/jobs", None, [("search", "search index=web {{SPLUNK_URL}}")],
                           insecure=False)
    assert "--insecure" not in argv and "-X" not in argv
    assert "{{SPLUNK_URL:trim}}/services/search/v2/jobs?output_mode=json" in argv
    assert "Authorization: {{SPLUNK_AUTHORIZATION:trim}}" in argv
    assert argv[argv.index("--data-urlencode") + 1] == "search=search index=web {{SPLUNK_URL}}"
    assert "--insecure" in client.argv_for("GET", "services/server/info", insecure=True)


def test_url_for_percent_encodes_values():
    assert client.url_for("services/x", {"q": "{{A}}"}) == "{{SPLUNK_URL:trim}}/services/x?q=%7B%7BA%7D%7D&output_mode=json"


def test_call_maps_splunk_errors():
    ctx = Ctx([(400, {"messages": [{"type": "FATAL", "text": "Error in 'stats' command"}]})])
    with pytest.raises(RwError) as exc:
        client.rest_get(ctx, "services/x")
    assert exc.value.code == "invalid_input" and "stats" in str(exc.value)
    ctx = Ctx([(503, {"messages": [{"type": "FATAL", "text": "maximum number of concurrent historical searches"}]})])
    with pytest.raises(RwError) as exc:
        client.rest_get(ctx, "services/x")
    assert exc.value.code == "rate_limited"


# ------------------------------------------------------------------ check

CONTEXT = {"entry": [{"name": "context", "content": {"username": "svc", "roles": ["runwhen_read"],
                                                      "capabilities": ["search", "get_metadata"]}}]}
INFO = {"entry": [{"name": "server-info", "content": {"serverName": "sh01", "version": "9.4.2"}}]}


def test_check_reads_capabilities():
    ctx = Ctx([(200, CONTEXT), (200, INFO)])
    out = check.check(ctx, [{"capability": "search"}, {"capability": "schedule_search"}, {"index": "web"}])
    assert [r["verdict"] for r in out["access"]["rules"]] == ["granted", "denied", "unverified"]
    assert out["identity"]["username"] == "svc" and out["server"]["version"] == "9.4.2"


def test_check_without_current_context_is_unverified():
    ctx = Ctx([(404, {"messages": [{"type": "ERROR", "text": "Not Found"}]}), (200, INFO)])
    out = check.check(ctx, [{"capability": "search"}])
    assert out["access"]["rules"][0]["verdict"] == "unverified" and out["identity"]["source"] == "server-info"


def test_check_fails_on_a_bad_credential():
    ctx = Ctx([(401, {"messages": [{"type": "WARN", "text": "call not properly authenticated"}]})])
    with pytest.raises(RwError) as exc:
        check.check(ctx, [{"capability": "search"}])
    assert exc.value.code == "permission_denied"


# ------------------------------------------------------------------ saved searches

def test_saved_search_alert_and_report():
    acl = {"app": "search", "owner": "nobody"}
    alert = saved.compact("A", {"is_scheduled": True, "alert_type": "number of events", "alert.severity": "5",
                                "actions": "email,webhook", "search": "index=hsm_prod ERROR"}, acl)
    assert alert["alert"]["severityLabel"] == "high" and alert["alert"]["actions"] == ["email", "webhook"]
    assert alert["indexes"] == ["hsm_prod"]
    report = saved.compact("R", {"is_scheduled": True, "alert_type": "always", "actions": "", "search": "| tstats count"}, acl)
    assert report["alert"] is None


# ------------------------------------------------------------------ alert.fired poll

def fired(name, trigger, severity=4, sid=None):
    return {"name": sid or f"scheduler__svc__search__RMD5{abs(hash(name)) % 10**16:016d}_at_{trigger}_100",
            "acl": {"app": "search", "owner": "nobody"},
            "content": {"savedsearch_name": name, "trigger_time": trigger, "severity": severity, "sid": sid or "s",
                        "alert_type": "number of events", "actions": "email"}}


def feed(*entries, total=None):
    return {"entry": list(entries), "paging": {"total": total if total is not None else len(entries)}}


def cursor(**open_):
    return json.dumps({"v": 1, "at": int(NOW.timestamp()) - 60, "open": {k: [v, "search", "nobody", 4] for k, v in open_.items()}})


def test_poll_first_run_emits_nothing():
    ctx = Ctx([(200, feed(fired("A", 1797543000)))])
    events, nxt = alerts.poll(ctx, "", 100)
    assert events == [] and json.loads(nxt)["open"] == {"A": [1797543000, "search", "nobody", 4]}


def test_poll_created_updated_closed():
    ctx = Ctx([(200, feed(fired("A", 1797543500), fired("A", 1797543000), fired("B", 1797543400)))])
    events, nxt = alerts.poll(ctx, cursor(A=1797543000, C=1797450000), 100)
    assert [(e["kind"], e["subject"]["key"]) for e in events] == [("created", "B"), ("updated", "A"), ("closed", "C")]
    assert events[1]["payload"]["open"] == 2 and events[0]["match"]["severity"] == "medium"
    assert set(json.loads(nxt)["open"]) == {"A", "B"}


def test_poll_cut_short_closes_nothing():
    ctx = Ctx([(200, feed(fired("A", 1797543000), total=5))])
    events, nxt = alerts.poll(ctx, cursor(A=1797543000, C=1797450000), 1)
    assert events == [] and set(json.loads(nxt)["open"]) == {"A", "C"}


def test_poll_refuses_a_foreign_cursor():
    with pytest.raises(RwError):
        alerts.poll(Ctx([]), "P-1", 100)


# ------------------------------------------------------------------ auth scripts

def test_token_auth(tmp_path):
    (tmp_path / "ref").mkdir()
    (tmp_path / "ref/token").write_text("Bearer eyJabc.def.ghi\n")
    env = {"RW_AUTH_REF_DIR": str(tmp_path / "ref"), "RW_AUTH_INPUT_MANAGEMENT_URL": "https://splunk.example.com:8089/",
           "RW_AUTH_INPUT_VERIFY_TLS": "false"}
    assert token_auth.build(env) == [("SPLUNK_URL", "https://splunk.example.com:8089"),
                                     ("SPLUNK_AUTHORIZATION", "Bearer eyJabc.def.ghi"), ("SPLUNK_VERIFY_TLS", "false")]
    env["RW_AUTH_INPUT_MANAGEMENT_URL"] = "https://splunk.example.com:8089/services"
    with pytest.raises(token_auth.AuthError):
        token_auth.build(env)


def test_basic_auth_reads_username_and_password(tmp_path):
    (tmp_path / "ref").mkdir()
    (tmp_path / "ref/username").write_text("svc_runwhen\n")
    (tmp_path / "ref/password").write_text("pa:ss\n")
    env = {"RW_AUTH_REF_DIR": str(tmp_path / "ref"), "RW_AUTH_INPUT_MANAGEMENT_URL": "https://splunk.example.com:8089"}
    pairs = dict(password_auth.build(env))
    assert pairs["SPLUNK_AUTHORIZATION"] == "Basic " + base64.b64encode(b"svc_runwhen:pa:ss").decode()
    assert pairs["SPLUNK_VERIFY_TLS"] == "true"
    (tmp_path / "ref/username").write_text("svc:runwhen\n")
    with pytest.raises(password_auth.AuthError) as exc:
        password_auth.build(env)
    assert "username" in exc.value.message and "svc:runwhen" not in exc.value.message
    (tmp_path / "ref/username").unlink()
    (tmp_path / "ref/credentials").write_text("svc_runwhen:pa:ss\n")
    with pytest.raises(password_auth.AuthError) as exc:
        password_auth.build(env)
    assert "username" in exc.value.message and "pa:ss" not in exc.value.message


# ------------------------------------------------------------------ triage (alert-context)

def test_index_clause():
    assert triage.index_clause("") == "index=*"
    assert triage.index_clause("cards_auth_prod") == "index=cards_auth_prod"
    assert triage.index_clause("a, b_*") == "(index=a OR index=b_*)"
    with pytest.raises(RwError) as exc:
        triage.index_clause("main | delete")
    assert exc.value.code == "invalid_input"


def test_signature_query_splits_the_window_and_keeps_to_reads():
    query = triage.signature_query("", 1797712000, 2100, 7200, 15)
    assert query.startswith("search index=* (error OR warn OR ")
    assert 'if(_time>=1797712000,"incident","baseline")' in query
    assert '"[0-9A-Fa-f]{8,}"' in query and '"[A-Za-z]*[0-9][A-Za-z0-9]*"' in query
    assert 'spath(_raw,"message")' in query  # a JSON line's signature is its message
    assert "baseline/3.4286" in query  # rates compared over windows of different lengths
    assert "min(rw_hot) as surgeStart" in query and "rw_frank<=3" in query
    assert query.endswith("| where rw_xrank<=15 OR rw_frank<=3 | sort 0 - rw_excess")
    assert spl.normalize(query) == query  # nothing the search task would refuse


def test_steady_and_changes_queries():
    query = triage.steady_query("cards_*", ["ese1lissap02", "bad host|x", "ese1lissap01"], 1797712000, 2100, 7200)
    assert query.startswith('search index=cards_* host IN ("ese1lissap01", "ese1lissap02") (error OR ')
    assert "baseline>0 AND incident<5*baseline/3.4286" in query and query.endswith("| head 11")
    assert triage.steady_query("", ["bad host|x"], 1797712000, 2100, 7200) is None
    assert spl.normalize(query) == query
    changes = triage.changes_query("")
    assert "deploy* OR " in changes and "switchover" in changes and "CHG*" in changes
    assert "count<=1*hostCount AND count<=30" in changes and changes.endswith("| sort 0 - firstSeen | head 21")
    assert spl.normalize(changes) == changes


def test_signatures_from_rows():
    rows = [
        {"index": "cards_auth_prod", "sourcetype": "ulog", "hosts": "ese1lissap02", "hostCount": "1", "incident": "9",
         "baseline": "0", "firstSeen": "1797712370", "lastSeen": "1797714050.5", "rw_frank": "1",
         "sample": "204850.ese1lissap02!BBL.21469.1.0: LIBTUX_CAT:1286: WARN:   Server ISSE/214\n busy"},
        {"index": "switch", "sourcetype": "link", "hosts": ["a", "b"], "hostCount": "2", "incident": "844",
         "baseline": "4", "firstSeen": "1797712100", "surgeStart": "1797712640", "lastSeen": "1797714000",
         "rw_frank": "4", "sample": "x" * 1000},
    ]
    one, two = triage.signatures_from(rows)
    assert one["hosts"] == ["ese1lissap02"] and one["incident"] == 9 and one["change"] == "new"
    assert one["firstSeen"] == "2026-12-19T20:32:50.000Z" and one["surgeStart"] == one["firstSeen"] and one["lead"]
    assert "  " not in one["sample"]
    assert two["change"] == "surge" and two["hosts"] == ["a", "b"] and not two["lead"]
    assert two["surgeStart"] == "2026-12-19T20:37:20.000Z" and two["firstSeen"] < two["surgeStart"]
    assert len(two["sample"]) == triage.SAMPLE_CHARS and two["sample"].endswith("...")
    assert triage.implicated_hosts([two, one]) == ["ese1lissap02", "a", "b"]  # leads' hosts first


def test_steady_and_changes_rows():
    steady = triage.steady_from([
        {"index": "db", "sourcetype": "mysql:router", "hosts": ["ap01", "ap02"], "incident": "140", "baseline": "480",
         "firstSeen": "1797712030", "lastSeen": "1797714000", "sample": "metadata_cache ERROR Access denied"},
        {"index": "db", "sourcetype": "mysql:error", "hosts": "my02", "incident": "3", "baseline": "9",
         "firstSeen": "1797713000", "lastSeen": "1797714000", "sample": "warning"},
    ], 1797712000)
    assert steady[0]["change"] == "steady" and steady[0]["hostCount"] == 2 and steady[0]["baseline"] == 480
    assert steady[0]["startedBeforeSpan"] and not steady[1]["startedBeforeSpan"]
    assert steady[0]["firstSeen"] == "2026-12-19T20:27:10.000Z"
    changes = triage.changes_from([
        {"index": "ws", "sourcetype": "jboss", "hosts": "h2", "count": "1", "firstSeen": "1797712900", "sample": "b"},
        {"index": "ws", "sourcetype": "jboss", "hosts": "h1", "count": "1", "firstSeen": "1797712800", "sample": "a"},
    ])
    assert [c["sample"] for c in changes] == ["a", "b"]  # oldest first


def test_dispatch_span_and_window():
    assert triage.dispatch_span("-10m") == 600
    assert triage.dispatch_span("-15m@m") == 900
    assert triage.dispatch_span("rt-5m") is None and triage.dispatch_span("") is None
    window = triage.incident_window(1797711001.5, 1797713101)
    assert window["earliestEpoch"] == 1797711001 and window["latestEpoch"] == 1797713101
    assert window["baselineEarliestEpoch"] == 1797711001 - 4 * 2100 + 1200  # capped at two hours
    assert window["baselineSeconds"] == triage.MAX_BASELINE
    short = triage.incident_window(1797711000, 1797711600)
    assert short["baselineSeconds"] == 2400
    assert window["earliest"].endswith("Z")


def test_absolute_time_and_finalized():
    assert triage.absolute_time("", "earliest") is None
    assert triage.absolute_time("2026-12-20T22:49:00", "earliest") == triage.absolute_time("2026-12-20T22:49:00Z", "x")
    assert triage.absolute_time("1797806940", "latest") == 1797806940
    with pytest.raises(RwError) as exc:
        triage.absolute_time("-1h", "earliest")
    assert exc.value.code == "invalid_input" and "absolute" in exc.value.message
    assert triage.finalized([{"type": "INFO", "text": "Search auto-finalized after time limit (60 seconds) reached."}])
    assert not triage.finalized([{"type": "INFO", "text": "Your timerange was substituted"}])


# ------------------------------------------------------------------ discovery names

def test_resource_name_keeps_plain_names_and_slugs_the_rest():
    assert discovery.resource_name("cards_auth_prod") == "cards_auth_prod"
    assert discovery.resource_name("EMEA_UK_ISS_NoAuths_10min") == "EMEA_UK_ISS_NoAuths_10min"
    assert discovery.resource_name("wsx1lissap01.corp.arvenna.internal") == "wsx1lissap01.corp.arvenna.internal"
    name = discovery.resource_name("PROD - ISS - Auth decline percentage alert - Clients ALL")
    assert name == "prod-iss-auth-decline-percentage-alert-clients-all-a2420a"
    hsm = discovery.resource_name("[EMEA][CARD][ISS][PROD] HSM FAILURE | API Failure_DAY")
    assert hsm.startswith("emea-card-iss-prod-hsm-failure-api-failure-day-") and "%" not in hsm
    assert discovery.resource_name("Errors 5%") != discovery.resource_name("Errors 5 %")  # the hash keeps them apart
    assert len(discovery.resource_name("x " * 200)) <= discovery.SLUG_CHARS + 7


# ------------------------------------------------------------------ copies

def test_every_folder_has_the_same_lib():
    folders = [p for p in ROOT.glob("*/*/lib/splunk_base") if p != PACKAGE]
    assert len(folders) == 7
    for folder in folders:
        diff = filecmp.dircmp(PACKAGE, folder, ignore=["__pycache__"])
        assert not (diff.left_only or diff.right_only or diff.diff_files), f"{folder} differs from {PACKAGE}"
