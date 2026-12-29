"""Tests for the fixture instance (stdlib unittest; pytest collects them too)."""

import base64
import json
import sys
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import server

PASSWORD = "s3cret-pw"
ADMIN = "admin-token"
NOW = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)
BASIC = "Basic " + base64.b64encode(f"rw-integration:{PASSWORD}".encode()).decode()


class Receiver(BaseHTTPRequestHandler):
    """The Business Rule's target: answers `fail_first` requests 500, then 204."""

    seen = []  # noqa: RUF012 (reset per test)
    fail_first = 0

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        Receiver.seen.append((self.headers.get("Authorization"), json.loads(body)))
        failing = len(Receiver.seen) <= Receiver.fail_first
        self.send_response(500 if failing else 204)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args):
        pass


def start(httpd):
    thread = threading.Thread(target=httpd.serve_forever, args=(0.01,), daemon=True)
    thread.start()
    return thread


class FixtureTest(unittest.TestCase):
    webhook = None

    def setUp(self):
        env = {
            "BASIC_USER": "rw-integration",
            "BASIC_PASSWORD": PASSWORD,
            "OAUTH_CLIENT_ID": "cid",
            "OAUTH_CLIENT_SECRET": "csecret",
            "ADMIN_TOKEN": ADMIN,
            "PORT": "0",
            "WEBHOOK_RETRY_DELAY": "0.01",
        }
        Receiver.seen, Receiver.fail_first = [], 0
        self.receiver = HTTPServer(("127.0.0.1", 0), Receiver)
        start(self.receiver)
        if self.webhook:
            env.update(
                WEBHOOK_URL=f"http://127.0.0.1:{self.receiver.server_port}/hook",
                WEBHOOK_SECRET="hook-secret",
            )
        store, app = server.build(env, clock=lambda: NOW)
        handler = type("H", (server.Handler,), {"app": app})
        self.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        start(self.httpd)
        self.store = store
        self.base = f"http://127.0.0.1:{self.httpd.server_port}"

    def tearDown(self):
        for httpd in (self.httpd, self.receiver):
            httpd.shutdown()
            httpd.server_close()

    def call(self, method, path, body=None, auth=BASIC, headers=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data, method=method)
        if auth:
            req.add_header("Authorization", auth)
        for key, value in (headers or {}).items():
            req.add_header(key, value)
        try:
            with urllib.request.urlopen(req) as resp:
                return resp.status, json.loads(resp.read() or b"{}"), resp.headers
        except urllib.error.HTTPError as err:
            with err:
                return err.code, json.loads(err.read() or b"{}"), err.headers

    def table(self, name, **params):
        return self.call("GET", f"/api/now/table/{name}?" + urllib.parse.urlencode(params))


class TableApi(FixtureTest):
    def test_authentication_is_required(self):
        status, doc, _ = self.call("GET", "/api/now/table/incident", auth=None)
        self.assertEqual(status, 401)
        self.assertEqual(doc["status"], "failure")
        status, _, _ = self.call(
            "GET", "/api/now/table/incident", auth="Basic " + base64.b64encode(b"x:y").decode()
        )
        self.assertEqual(status, 401)

    def test_unknown_table_and_record(self):
        self.assertEqual(self.table("nope")[0], 404)
        status, doc, _ = self.call("GET", "/api/now/table/incident/missing")
        self.assertEqual((status, doc["error"]["message"]), (404, "No Record found"))

    def test_display_value_all_shapes_references_and_choices(self):
        _, doc, headers = self.table(
            "incident", sysparm_query="number=INC0010001", sysparm_display_value="all"
        )
        row = doc["result"][0]
        self.assertEqual(headers["X-Total-Count"], "1")
        self.assertEqual(row["state"], {"value": "2", "display_value": "In Progress"})
        self.assertEqual(row["priority"]["display_value"], "2 - High")
        self.assertEqual(row["assignment_group"]["display_value"], "DB-Ops")
        self.assertTrue(row["assignment_group"]["link"].endswith(row["assignment_group"]["value"]))
        self.assertEqual(row["sys_updated_on"]["value"], "2026-12-01 10:00:00")

    def test_display_value_default_and_true(self):
        _, doc, _ = self.table(
            "incident", sysparm_query="number=INC0010001", sysparm_fields="state,assignment_group"
        )
        row = doc["result"][0]
        self.assertEqual(row["state"], "2")
        self.assertEqual(row["assignment_group"]["value"], "a1000000000000000000000000000001")
        self.assertEqual(set(row), {"state", "assignment_group"})
        _, doc, _ = self.table(
            "incident", sysparm_query="number=INC0010001", sysparm_display_value="true"
        )
        self.assertEqual(doc["result"][0]["state"], "In Progress")

    def numbers(self, query, **params):
        _, doc, _ = self.table("incident", sysparm_query=query, sysparm_fields="number", **params)
        return [r["number"] for r in doc["result"]]

    def test_query_operators(self):
        self.assertEqual(self.numbers("state!=1^ORDERBYnumber"), ["INC0010001", "INC0010003"])
        self.assertEqual(self.numbers("priority<2"), ["INC0010002"])
        self.assertEqual(self.numbers("priority>=2^ORDERBYnumber"), ["INC0010001", "INC0010003"])
        self.assertEqual(self.numbers("short_descriptionLIKEdisk"), ["INC0010003"])
        self.assertEqual(
            self.numbers("numberINNC,INC0010002,INC0010001^ORDERBYDESCnumber"),
            ["INC0010002", "INC0010001"],
        )
        self.assertEqual(self.numbers("assigned_toISEMPTY"), ["INC0010002"])
        self.assertEqual(
            self.numbers("assignment_groupISNOTEMPTY^assigned_toISNOTEMPTY^ORDERBYnumber"),
            ["INC0010001", "INC0010003"],
        )
        self.assertEqual(
            self.numbers("sys_updated_on>2026-12-01 09:30:00^ORDERBYsys_updated_on"),
            ["INC0010001", "INC0010002"],
        )
        self.assertEqual(self.numbers("sys_updated_on>=2026-12-01 11:00:00"), ["INC0010002"])

    def test_nq_ors_branches_and_orders_the_whole_result(self):
        self.assertEqual(
            self.numbers("priority<2^NQshort_descriptionLIKEdisk^ORDERBYDESCnumber"),
            ["INC0010003", "INC0010002"],
        )
        self.assertEqual(self.numbers("priority<2^state=7^NQnumber=INC0010003^state=7"), [])

    def test_dot_walk_and_paging(self):
        self.assertEqual(
            self.numbers("assignment_group.name=DB-Ops^ORDERBYnumber"), ["INC0010001", "INC0010003"]
        )
        self.assertEqual(
            self.numbers("ORDERBYnumber", sysparm_limit="1", sysparm_offset="1"), ["INC0010002"]
        )
        self.assertEqual(
            self.numbers("ORDERBYDESCnumber", sysparm_limit="2"), ["INC0010003", "INC0010002"]
        )

    def test_numeric_comparison_is_numeric(self):
        _, doc, _ = self.table("task_sla", sysparm_query="active=true^percentage>=9")
        self.assertEqual(len(doc["result"]), 1)  # "40" >= "9" only as numbers

    def test_invalid_query_term(self):
        self.assertEqual(self.table("incident", sysparm_query="what")[0], 400)

    def test_patch_work_notes_appends_a_journal_row_and_bumps_the_record(self):
        sys_id = "d1000000000000000000000000000002"
        status, doc, _ = self.call(
            "PATCH", f"/api/now/table/incident/{sys_id}", {"work_notes": "checking the deploy"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(doc["result"]["sys_updated_by"], "rw-integration")
        self.assertEqual(doc["result"]["sys_mod_count"], "1")
        self.assertEqual(doc["result"]["sys_updated_on"], "2026-12-01 12:00:00")
        _, journal, _ = self.table(
            "sys_journal_field",
            sysparm_query=f"element_id={sys_id}^element=work_notes^ORDERBYDESCsys_created_on",
        )
        self.assertEqual(journal["result"][0]["value"], "checking the deploy")
        self.assertEqual(journal["result"][0]["sys_created_by"], "rw-integration")

    def test_comments_go_to_the_comments_element(self):
        sys_id = "d1000000000000000000000000000002"
        self.call("PATCH", f"/api/now/table/incident/{sys_id}", {"comments": "hello customer"})
        _, journal, _ = self.table(
            "sys_journal_field", sysparm_query=f"element_id={sys_id}^element=comments"
        )
        self.assertEqual([r["value"] for r in journal["result"]], ["hello customer"])

    def test_resolving_needs_close_fields(self):
        path = "/api/now/table/incident/d1000000000000000000000000000002"
        status, doc, _ = self.call("PATCH", path, {"state": "6"})
        self.assertEqual(status, 403)
        self.assertIn("mandatory", doc["error"]["detail"])
        status, doc, _ = self.call(
            "PATCH", path, {"state": "6", "close_code": "Solved", "close_notes": "rolled back"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(doc["result"]["active"], "false")

    def test_post_creates_an_incident_with_a_number(self):
        status, doc, _ = self.call("POST", "/api/now/table/incident", {"short_description": "new"})
        self.assertEqual(status, 201)
        self.assertEqual(doc["result"]["number"], "INC0010004")
        self.assertEqual(doc["result"]["sys_created_by"], "rw-integration")

    def test_read_only_tables_refuse_writes(self):
        self.assertEqual(self.call("POST", "/api/now/table/sys_user", {"name": "x"})[0], 403)


class OAuth(FixtureTest):
    def grant(self, **over):
        form = {
            "grant_type": "password",
            "client_id": "cid",
            "client_secret": "csecret",
            "username": "rw-integration",
            "password": PASSWORD,
        }
        form.update(over)
        req = urllib.request.Request(
            self.base + "/oauth_token.do", urllib.parse.urlencode(form).encode(), method="POST"
        )
        try:
            with urllib.request.urlopen(req) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as err:
            with err:
                return err.code, json.loads(err.read())

    def test_password_grant_issues_a_bearer_token_for_the_user(self):
        status, doc = self.grant()
        self.assertEqual((status, doc["token_type"]), (200, "Bearer"))
        status, result, _ = self.call(
            "GET", "/api/now/table/sys_user_group", auth="Bearer " + doc["access_token"]
        )
        self.assertEqual(status, 200)
        self.assertEqual(len(result["result"]), 2)

    def test_bad_grants_are_refused(self):
        self.assertEqual(self.grant(password="wrong")[0], 401)
        self.assertEqual(self.grant(client_secret="wrong")[0], 401)
        self.assertEqual(self.grant(grant_type="client_credentials")[0], 400)

    def test_an_unknown_bearer_token_is_refused(self):
        self.assertEqual(self.call("GET", "/api/now/table/incident", auth="Bearer nope")[0], 401)


class Admin(FixtureTest):
    def admin(self, method, path, body=None, token=ADMIN):
        return self.call(method, path, body, auth=None, headers={"X-Fixture-Admin": token})

    def test_admin_needs_the_token(self):
        self.assertEqual(self.admin("POST", "/fixture/incidents", {}, token="wrong")[0], 403)
        self.assertEqual(self.call("POST", "/fixture/incidents", {}, auth=None)[0], 403)

    def test_create_comment_resolve_and_sla(self):
        status, doc, _ = self.admin(
            "POST",
            "/fixture/incidents",
            {
                "short_description": "Replica lag",
                "assignment_group": "DB-Ops",
                "priority": 2,
                "cmdb_ci": "prod-db-01",
            },
        )
        self.assertEqual(status, 201)
        number = doc["number"]
        _, rows, _ = self.table(
            "incident", sysparm_query=f"number={number}", sysparm_display_value="all"
        )
        row = rows["result"][0]
        self.assertEqual(row["assignment_group"]["display_value"], "DB-Ops")
        self.assertEqual(row["cmdb_ci"]["display_value"], "prod-db-01")
        self.assertEqual(row["sys_created_by"]["value"], "customer")

        self.admin(
            "POST", f"/fixture/incidents/{number}/customer-comment", {"text": "still broken"}
        )
        _, journal, _ = self.table(
            "sys_journal_field", sysparm_query=f"element_id={doc['sys_id']}^element=comments"
        )
        self.assertEqual(journal["result"][0]["value"], "still broken")
        self.assertEqual(journal["result"][0]["sys_created_by"], "customer")

        self.admin("POST", f"/fixture/sla/{number}?pct=80")
        _, sla, _ = self.table("task_sla", sysparm_query=f"task={doc['sys_id']}^percentage>=75")
        self.assertEqual(len(sla["result"]), 1)

        self.admin("POST", f"/fixture/incidents/{number}/resolve")
        _, rows, _ = self.table(
            "incident", sysparm_query=f"number={number}", sysparm_display_value="all"
        )
        self.assertEqual(rows["result"][0]["state"]["display_value"], "Resolved")
        self.assertEqual(rows["result"][0]["sys_updated_by"]["value"], "customer")

    def test_unknown_group_and_incident(self):
        self.assertEqual(
            self.admin("POST", "/fixture/incidents", {"assignment_group": "Nope"})[0], 400
        )
        self.assertEqual(self.admin("POST", "/fixture/incidents/INC9/resolve")[0], 404)


class BusinessRule(FixtureTest):
    webhook = True

    def wait(self, count):
        for _ in range(200):
            if len(Receiver.seen) >= count:
                return
            threading.Event().wait(0.01)
        self.fail(f"expected {count} webhook posts, saw {len(Receiver.seen)}")

    def test_an_incident_change_posts_the_sys_id_with_the_bearer_secret(self):
        sys_id = "d1000000000000000000000000000002"
        self.call("PATCH", f"/api/now/table/incident/{sys_id}", {"work_notes": "x"})
        self.wait(1)
        self.assertEqual(Receiver.seen[0], ("Bearer hook-secret", {"sys_id": sys_id}))

    def test_an_admin_change_posts_too(self):
        self.admin_post("/fixture/incidents/INC0010002/customer-comment", {"text": "hi"})
        self.wait(1)
        self.assertEqual(Receiver.seen[0][1], {"sys_id": "d1000000000000000000000000000002"})

    def admin_post(self, path, body):
        return self.call("POST", path, body, auth=None, headers={"X-Fixture-Admin": ADMIN})

    def test_failed_deliveries_are_retried_three_times(self):
        Receiver.fail_first = 5
        self.call(
            "PATCH", "/api/now/table/incident/d1000000000000000000000000000002", {"work_notes": "x"}
        )
        self.wait(3)
        threading.Event().wait(0.2)
        self.assertEqual(len(Receiver.seen), 3)

    def test_a_retry_that_succeeds_stops(self):
        Receiver.fail_first = 1
        self.call(
            "PATCH", "/api/now/table/incident/d1000000000000000000000000000002", {"work_notes": "x"}
        )
        self.wait(2)
        threading.Event().wait(0.2)
        self.assertEqual(len(Receiver.seen), 2)

    def test_other_tables_do_not_trigger_it(self):
        self.admin_post("/fixture/sla/INC0010002?pct=90", {})
        threading.Event().wait(0.2)
        self.assertEqual(Receiver.seen, [])


class SeedTime(unittest.TestCase):
    def test_relative_seed_values(self):
        self.assertEqual(server.resolve_relative("now-2h", NOW), "2026-12-01 10:00:00")
        self.assertEqual(server.resolve_relative("now+90m", NOW), "2026-12-01 13:30:00")
        self.assertEqual(server.resolve_relative("now-3d", NOW), "2026-11-28 12:00:00")
        self.assertEqual(server.resolve_relative("now", NOW), "2026-12-01 12:00:00")
        self.assertEqual(server.resolve_relative("DB-Ops", NOW), "DB-Ops")


if __name__ == "__main__":
    unittest.main()
