"""Pure parts of xmatters_base and the auth scripts, with the real SDK's RwError."""

import importlib.util
import io
import json
import subprocess
import sys
import urllib.error
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from runwhen_capability import RwError

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "connectors/xmatters/lib/xmatters_base"
SPEC = importlib.util.spec_from_file_location(
    "xmatters_unit", PACKAGE / "__init__.py", submodule_search_locations=[str(PACKAGE)]
)
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)
client = importlib.import_module("xmatters_unit.client")
util = importlib.import_module("xmatters_unit.util")
explore = importlib.import_module("xmatters_unit.explore")
events = importlib.import_module("xmatters_unit.events")
groups = importlib.import_module("xmatters_unit.groups")
check = importlib.import_module("xmatters_unit.check")
discovery = importlib.import_module("xmatters_unit.discovery")


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


basic = _load("xmatters_auth_basic", ROOT / "connectors/xmatters/auth/basic.py")
oauth = _load("xmatters_auth_oauth", ROOT / "connectors/xmatters/auth/oauth_password.py")

NOW = datetime(2026, 12, 10, 5, 50, 0, tzinfo=timezone.utc)


class Ctx:
    """Answers each curl call with the next (status, body) and records the URL templates."""

    def __init__(self, answers, resource=None):
        self.answers = list(answers)
        self.urls = []
        self.argvs = []
        self.errors = []
        self.resource = resource or {}

    def now(self):
        return NOW

    def run(self, argv, timeout=None, check=None):
        self.argvs.append(argv)
        self.urls.append(argv[argv.index("--expand-url") + 1])
        status, body = self.answers.pop(0)
        return subprocess.CompletedProcess(argv, 0, json.dumps(body) + f"\n{status}\n", "")

    def error(self, code, message, scope=None):
        self.errors.append((code, message, scope))


def event(ident, status="ACTIVE", created="2026-12-10T05:31:31.000Z", terminated=None, groups_=("Ops",)):
    return {
        "id": ident,
        "eventId": str(abs(hash(ident)) % 10**8),
        "name": f"alert {ident}",
        "status": status,
        "priority": "MEDIUM",
        "eventType": "USER",
        "created": created,
        "terminated": terminated,
        "form": {"id": "f1", "name": "Dynatrace Problem Notification"},
        "plan": {"id": "p1", "name": "Monitoring"},
        "submitter": {"id": "u1", "targetName": "dynatrace-integration", "recipientType": "PERSON"},
        "properties": {"problemId": "P-1", "long": "x" * 2000},
        "targetedRecipients": {"count": 1, "total": 1, "data": [{"id": "g1", "targetName": g, "recipientType": "GROUP"} for g in groups_]},
    }


def page(rows, total=None):
    return {"count": len(rows), "total": len(rows) if total is None else total, "data": rows, "links": {"self": "/x"}}


# --- client ---------------------------------------------------------------------------------


def test_url_encodes_lists_with_literal_commas_and_items_encoded():
    url = client.url_for("on-call", {"groups": ["IT, Ops", "DBA"], "membersPerShift": 3, "empty": ""})
    assert url == "{{XMATTERS_BASE_URL:trim}}/on-call?groups=IT%2C%20Ops,DBA&membersPerShift=3"


def test_url_never_passes_curl_templates_from_inputs():
    assert "{{" not in client.url_for("events", {"search": "{{XMATTERS_AUTH}}"}).split("?", 1)[1]


def test_self_lookup_imports_the_username_variable():
    argv = client.argv(f"people/{client.SELF}", {"embed": ["roles"]})
    assert "%XMATTERS_USERNAME" in argv
    assert "%XMATTERS_USERNAME" not in client.argv("events")


def test_error_maps_status_and_subcode():
    ctx = Ctx([(404, {"code": 404, "reason": "Not Found", "message": "Could not find an event", "subcode": "validation.event.not_found"})])
    with pytest.raises(RwError) as exc:
        client.get(ctx, "events/x")
    assert exc.value.code == "not_found"
    assert exc.value.details == {"status": 404, "subcode": "validation.event.not_found"}


def test_pages_follow_offset_until_total():
    ctx = Ctx([(200, page([{"id": "a"}, {"id": "b"}], total=3)), (200, page([{"id": "c"}], total=3))])
    items, total, more = client.pages(ctx, "groups", {}, 10, page_size=2)
    assert [i["id"] for i in items] == ["a", "b", "c"] and total == 3 and not more
    assert "offset=2&limit=2" in ctx.urls[1]


def test_pages_stop_at_max_items():
    ctx = Ctx([(200, page([{"id": "a"}, {"id": "b"}], total=5))])
    items, total, more = client.pages(ctx, "groups", {}, 2, page_size=2)
    assert len(items) == 2 and total == 5 and more


# --- util -----------------------------------------------------------------------------------


def test_when_forms():
    assert util.when("24h", "since", NOW) == "2026-12-09T05:50:00.000Z"
    assert util.when("now", "since", NOW) == "2026-12-10T05:50:00.000Z"
    assert util.when("2026-12-10T01:00:00+01:00", "since", NOW) == "2026-12-10T00:00:00.000Z"
    assert util.when("", "since", NOW) == ""
    with pytest.raises(RwError):
        util.when("yesterday", "since", NOW)


# --- explore --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    ["events", "/api/xm/1/events/41526556", "events/abc/user-deliveries", "groups/LedgerCloud SaaS Technical Support/members", "on-call", "audits", "roles"],
)
def test_explore_allows_reads(path):
    assert explore.normalize(path)


@pytest.mark.parametrize(
    "path",
    ["oauth2/token", "devices", "people/mmcbride/devices", "plans/p1/endpoints", "plans/p1/constants", "imports", "security-audits", "events/../oauth2/token", "events/%2e%2e", "events?status=ACTIVE", "groups/{{XMATTERS_AUTH}}"],
)
def test_explore_denies_everything_else(path):
    with pytest.raises(RwError) as exc:
        explore.normalize(path)
    assert exc.value.code == "invalid_input"


def test_explore_encodes_names_as_one_segment():
    ctx = Ctx([(200, page([]))])
    explore.api_get(ctx, "groups/IT Ops/members", {"limit": 5}, 10000)
    assert ctx.urls[0] == "{{XMATTERS_BASE_URL:trim}}/groups/IT%20Ops/members?limit=5"


def test_explore_bound_cuts_data():
    doc = {"count": 100, "data": [{"x": "y" * 100} for _ in range(100)]}
    cut, omitted = explore.bound(doc, 3000)
    assert omitted["data"] > 0 and len(cut["data"]) < 100


# --- events ---------------------------------------------------------------------------------


def test_compact_flattens_and_clips():
    row = events.compact(event("e1"))
    assert row["form"] == {"id": "f1", "name": "Dynatrace Problem Notification"}
    assert row["submitter"] == "dynatrace-integration"
    assert row["targetedGroups"] == ["Ops"]
    assert len(row["properties"]["long"]) == 1000


def test_list_events_query():
    ctx = Ctx([(200, page([event("e1")]))])
    out = events.list_events(ctx, "active", "", "Dynatrace Problem Notification", "", "Ops", "", "", "failedServers=usapp02", "24h", "", 5)
    assert out["total"] == 1 and out["items"][0]["id"] == "e1"
    url = ctx.urls[0]
    assert "status=ACTIVE" in url and "form=Dynatrace%20Problem%20Notification" in url
    assert "targetedRecipients=Ops" in url and "propertyName=failedServers&propertyValue=usapp02&propertyValueOperator=EQUALS" in url
    assert "from=2026-12-09T05%3A50%3A00.000Z" in url and "sortBy=START_TIME&sortOrder=DESCENDING" in url


@pytest.mark.parametrize("kwargs", [{"status": "OPEN"}, {"prop": "nameonly"}, {"search": "x"}])
def test_list_events_rejects_bad_inputs(kwargs):
    with pytest.raises(RwError):
        events.query(now=NOW, **kwargs)


def test_get_event_refuses_odd_ids():
    with pytest.raises(RwError):
        events.event_id("../oauth2")


def test_deliveries_summarize():
    row = {
        "person": {"targetName": "mmcbride", "firstName": "Mary", "lastName": "McBride"},
        "deliveryStatus": "RESPONDED",
        "notifications": {"data": [{"recipient": {"targetName": "Work Email", "deviceType": "EMAIL"}, "deliveryStatus": "RESPONDED", "deliveryAttempted": "t0", "delivered": "t1", "responded": "t2"}]},
        "response": {"text": "Acknowledge", "received": "t2"},
    }
    ctx = Ctx([(200, page([row]))])
    out = events.list_deliveries(ctx, "e1", "", 10)
    assert out["byStatus"] == {"RESPONDED": 1}
    assert out["items"][0]["name"] == "Mary McBride" and out["items"][0]["notifications"][0]["device"] == "Work Email"
    assert "at=2026-12-10T05%3A50%3A00.000Z" in ctx.urls[0]


def test_poll_without_cursor_remembers_open_and_emits_nothing():
    ctx = Ctx([(200, page([event("e1"), event("e2", status="SUSPENDED")]))])
    out, cursor = events.poll(ctx, "", {}, 5000, 50)
    assert out == [] and json.loads(cursor)["open"] == ["e1", "e2"]
    assert "status=ACTIVE,SUSPENDED" in ctx.urls[0]


def test_poll_emits_created_closed_deleted_oldest_first():
    before = events.make_cursor("2026-12-10T05:49:00.000Z", ["e1", "e2", "e3", "e4"])
    ctx = Ctx(
        [
            (200, page([event("e1"), event("e5", created="2026-12-10T05:49:30.000Z")])),
            (200, event("e2", status="TERMINATED", terminated="2026-12-10T05:45:00.000Z")),
            (404, {"code": 404, "reason": "Not Found", "message": "Could not find an event with id e3"}),
            (200, event("e4", status="ACTIVE")),  # still open, outside the filter
        ]
    )
    out, cursor = events.poll(ctx, before, {"priority": ["MEDIUM"]}, 5000, 50)
    assert [(e["kind"], e["subject"]["key"]) for e in out] == [("closed", "e2"), ("created", "e5"), ("deleted", "e3")]
    assert all(e["self"] is False for e in out)
    assert out[0]["match"]["form"] == "Dynatrace Problem Notification"
    assert sorted(json.loads(cursor)["open"]) == ["e1", "e4", "e5"]
    assert "priority=MEDIUM" in ctx.urls[0]


def test_poll_keeps_unchecked_ids_when_cut_short_or_over_refetch():
    before = events.make_cursor("2026-12-10T05:49:00.000Z", ["e1", "e2"])
    ctx = Ctx([(200, page([event("e3")], total=2))])
    out, cursor = events.poll(ctx, before, {}, 1, 50)
    assert [e["kind"] for e in out] == ["created"]
    assert sorted(json.loads(cursor)["open"]) == ["e1", "e2", "e3"]
    ctx = Ctx([(200, page([]))])
    out, cursor = events.poll(ctx, before, {}, 5000, 0)
    assert out == [] and sorted(json.loads(cursor)["open"]) == ["e1", "e2"]


def test_poll_rejects_foreign_cursor_before_any_call():
    ctx = Ctx([])
    with pytest.raises(RwError) as exc:
        events.poll(ctx, '{"v":1,"at":1796879010000,"open":[]}', {}, 10, 10)
    assert exc.value.code == "invalid_input"


def test_pushdown_ignores_unknown():
    assert events.pushdown({"priority": ["high", "urgent"], "group": ["Ops"], "zone": ["x"]}) == {
        "priority": ["HIGH"],
        "targetedRecipients": ["Ops"],
    }


# --- groups ---------------------------------------------------------------------------------


def test_on_call_needs_both_ends_of_a_range():
    with pytest.raises(RwError):
        groups.on_call(Ctx([]), "Ops", "24h", "", 3)


def test_on_call_rows():
    row = {
        "group": {"targetName": "Ops"},
        "shift": {"name": "24x7"},
        "start": "s",
        "end": "e",
        "members": {"count": 1, "total": 2, "data": [{"position": 1, "delay": 0, "member": {"targetName": "mmcbride", "recipientType": "PERSON", "firstName": "Mary", "lastName": "McBride"}}]},
    }
    ctx = Ctx([(200, page([row]))])
    out = groups.on_call(ctx, "Ops", "", "", 1)
    assert out["items"][0]["members"][0] == {"targetName": "mmcbride", "recipientType": "PERSON", "name": "Mary McBride", "position": 1, "delay": 0, "escalationType": ""}
    assert out["items"][0]["membersOmitted"] == 1


# --- check ----------------------------------------------------------------------------------

PERSON = {"id": "p1", "targetName": "runwhen-integration", "firstName": "RunWhen", "lastName": "Integration", "status": "ACTIVE", "roles": {"data": [{"name": "REST Web Service User"}]}}


def test_check_lookup_then_probes():
    ctx = Ctx(
        [
            (200, PERSON),
            (200, page([event("e1")])),
            (403, {"code": 403, "reason": "Forbidden", "message": "no historical data access"}),
            (404, {"code": 404, "reason": "Not Found", "message": "nope"}),
        ]
    )
    rules = [{"resource": "events"}, {"resource": "user-deliveries", "access": "read"}, {"resource": "groups", "access": "read"}, {"resource": "people"}, {"resource": "events", "access": "write"}, {"table": "incident"}]
    out = check.check(ctx, rules, "runwhen-integration")
    verdicts = [r["verdict"] for r in out["access"]["rules"]]
    assert verdicts == ["granted", "denied", "unverified", "granted", "unverified", "unverified"]
    assert out["principal"]["roles"] == ["REST Web Service User"] and out["principal"]["source"] == "lookup"
    assert "REST Web Service User" in out["access"]["rules"][0]["evidence"]
    assert "events/e1/user-deliveries" in ctx.urls[2]


def test_check_api_key_skips_lookup_and_probes_default():
    ctx = Ctx([(200, page([]))])
    out = check.check(ctx, [{"resource": "roles", "access": "write"}], "x-api-key-1234")
    assert out["principal"] == {"source": "credential", "targetName": "x-api-key-1234", "roles": []}
    assert ctx.urls == ["{{XMATTERS_BASE_URL:trim}}/events?limit=1"]


def test_check_bad_credential_fails():
    ctx = Ctx([(401, {"code": 401, "reason": "Unauthorized", "message": "Authentication failed"})])
    with pytest.raises(RwError) as exc:
        check.check(ctx, [{"resource": "events"}], "u")
    assert exc.value.code == "permission_denied"


def test_check_on_call_without_groups_is_unverified():
    ctx = Ctx([(404, {}), (200, page([]))])
    out = check.check(ctx, [{"resource": "on-call"}], "u")
    assert out["access"]["rules"][0]["verdict"] == "unverified"
    assert "GET /groups returned none" in out["access"]["rules"][0]["evidence"]


# --- discovery ------------------------------------------------------------------------------


def test_discovery_names_groups_by_id():
    group = {"id": "g1", "targetName": "IT / Ops", "groupType": "ON_CALL", "status": "ACTIVE", "supervisors": {"data": [{"targetName": "mmcbride"}]}}
    ctx = Ctx([(200, page([group]))], resource={"type": "xmatters/connection", "path": "xmatters/connections/acme"})
    ctx.settings = SimpleNamespace()
    outputs, sync = discovery.discover(ctx, "", 100)
    item = sync["batches"][0]["items"][0]
    assert item["identity"]["chain"] == [{"type": "group", "name": "g1"}] and item["displayName"] == "IT / Ops"
    assert item["document"]["supervisors"] == ["mmcbride"]
    assert outputs["summary"]["counts"] == {"group": 1} and sync["commit"]["partitions"][0]["status"] == "complete"


def test_discovery_forbidden_partition():
    ctx = Ctx([(403, {"code": 403, "message": "no"})], resource={"type": "xmatters/connection", "path": "p"})
    outputs, sync = discovery.discover(ctx, "ON_CALL", 100)
    assert sync["commit"]["partitions"][0]["status"] == "forbidden" and ctx.errors


# --- auth scripts ---------------------------------------------------------------------------


def _ref(tmp_path, username=None, password=None, **keys):
    ref = tmp_path / "ref"
    ref.mkdir()
    for key, value in {"username": username, "password": password, **keys}.items():
        if value is not None:
            (ref / key).write_text(f"{value}\n")
    return str(ref)


def test_basic_builds_env(tmp_path):
    env = {"RW_AUTH_REF_DIR": _ref(tmp_path, username="runwhen", password="p:ss"), "RW_AUTH_INPUT_INSTANCE_URL": "https://acme.xmatters.com/"}
    pairs = dict(basic.build(env))
    assert pairs["XMATTERS_BASE_URL"] == "https://acme.xmatters.com/api/xm/1"
    assert pairs["XMATTERS_USERNAME"] == "runwhen"
    assert pairs["XMATTERS_AUTH"] == "Basic cnVud2hlbjpwOnNz"


@pytest.mark.parametrize("url", ["https://acme.xmatters.com/api/xm/1", "acme.xmatters.com", ""])
def test_basic_refuses_bad_url(tmp_path, url):
    env = {"RW_AUTH_REF_DIR": _ref(tmp_path, username="u", password="p"), "RW_AUTH_INPUT_INSTANCE_URL": url}
    with pytest.raises(basic.AuthError):
        basic.build(env)


def test_basic_main_writes_error_without_secret(tmp_path):
    err = tmp_path / "err"
    env = {"RW_AUTH_REF_DIR": _ref(tmp_path, username="", password="secret-value"), "RW_AUTH_INPUT_INSTANCE_URL": "https://a.xmatters.com", "RW_AUTH_OUT_ERROR": str(err), "RW_AUTH_OUT_ENV": str(tmp_path / "env")}
    assert basic.main(env) == 1
    assert "secret-value" not in err.read_text() and json.loads(err.read_text())["code"] == "invalid_input"


@pytest.mark.parametrize("keys, named", [
    ({"username": "run:when", "password": "secret-value"}, "username"),
    ({"username": "runwhen"}, "password"),
    ({"credentials": "runwhen:secret-value"}, "username"),
])
def test_basic_refuses_a_bad_or_missing_key(tmp_path, keys, named):
    err = tmp_path / "err"
    env = {"RW_AUTH_REF_DIR": _ref(tmp_path, **keys), "RW_AUTH_INPUT_INSTANCE_URL": "https://a.xmatters.com",
           "RW_AUTH_OUT_ERROR": str(err), "RW_AUTH_OUT_ENV": str(tmp_path / "env")}
    assert basic.main(env) == 1
    message = json.loads(err.read_text())["message"]
    assert named in message and "secret-value" not in message


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_oauth_mints_bearer(tmp_path):
    seen = {}

    def opener(request, timeout):
        seen["url"] = request.full_url
        seen["body"] = request.data.decode()
        return _Response(json.dumps({"access_token": "eyJabc", "token_type": "bearer", "expires_in": 900}).encode())

    env = {
        "RW_AUTH_REF_DIR": _ref(tmp_path, username="runwhen", password="pw"),
        "RW_AUTH_INPUT_INSTANCE_URL": "https://acme.xmatters.com",
        "RW_AUTH_INPUT_CLIENT_ID": "7469ebe0-4dff-4a1b-84fe-0d1b3baf9dcf",
    }
    pairs = dict(oauth.build(env, opener))
    assert pairs["XMATTERS_AUTH"] == "Bearer eyJabc"
    assert seen["url"] == "https://acme.xmatters.com/api/xm/1/oauth2/token"
    assert "grant_type=password" in seen["body"] and "client_id=7469ebe0" in seen["body"]


def test_oauth_refused_grant(tmp_path):
    def opener(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 401, "Unauthorized", {}, io.BytesIO(b'{"error":"invalid_grant"}'))

    env = {
        "RW_AUTH_REF_DIR": _ref(tmp_path, username="runwhen", password="pw"),
        "RW_AUTH_INPUT_INSTANCE_URL": "https://acme.xmatters.com",
        "RW_AUTH_INPUT_CLIENT_ID": "7469ebe0-4dff-4a1b-84fe-0d1b3baf9dcf",
    }
    with pytest.raises(oauth.AuthError) as exc:
        oauth.build(env, opener)
    assert exc.value.code == "permission_denied"


def test_oauth_needs_client_id(tmp_path):
    env = {"RW_AUTH_REF_DIR": _ref(tmp_path, username="u", password="p"), "RW_AUTH_INPUT_INSTANCE_URL": "https://a.xmatters.com"}
    with pytest.raises(oauth.AuthError):
        oauth.build(env, lambda *a, **k: None)


def test_oauth_keeps_a_colon_in_the_password(tmp_path):
    seen = {}

    def opener(request, timeout):
        seen["body"] = urllib.parse.parse_qs(request.data.decode())
        return _Response(json.dumps({"access_token": "eyJabc"}).encode())

    env = {
        "RW_AUTH_REF_DIR": _ref(tmp_path, username="runwhen", password="p:w"),
        "RW_AUTH_INPUT_INSTANCE_URL": "https://acme.xmatters.com",
        "RW_AUTH_INPUT_CLIENT_ID": "7469ebe0-4dff-4a1b-84fe-0d1b3baf9dcf",
    }
    oauth.build(env, opener)
    assert seen["body"]["username"] == ["runwhen"] and seen["body"]["password"] == ["p:w"]


def test_every_lib_copy_is_identical():
    for copy in ROOT.glob("*/*/lib/xmatters_base"):
        for source in PACKAGE.glob("*.py"):
            assert (copy / source.name).read_text() == source.read_text(), f"{copy}/{source.name} drifted"
