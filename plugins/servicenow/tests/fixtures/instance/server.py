"""A small ServiceNow Table API emulator for tests and the sdlc proof (stdlib only).

    ADMIN_TOKEN=... BASIC_USER=rw-integration BASIC_PASSWORD=... python3 server.py

Serves GET/POST/PATCH /api/now/table/<table> (and /<sys_id>) for incident, sys_journal_field,
task_sla, change_request, sys_user and sys_user_group (plus the reference tables cmdb_ci and
contract_sla), POST /oauth_token.do (password grant) and the /fixture/* admin endpoints that
drive a proof. State is in memory, loaded from seed.json at start.

Environment: PORT (8080), BASIC_USER / BASIC_PASSWORD (the API user; its sys_user.user_name
is what `sys_updated_by` records), OAUTH_CLIENT_ID / OAUTH_CLIENT_SECRET (enable the password
grant for the same user), ADMIN_TOKEN (the admin endpoints answer 403 without it),
WEBHOOK_URL / WEBHOOK_SECRET (Business-rule emulation: after any incident change, POST
{"sys_id": ...} there with `Authorization: Bearer $WEBHOOK_SECRET`, 3 tries), WEBHOOK_RETRY_DELAY
(seconds between tries, 1.0), SEED (path of the seed file).

Query subset (`sysparm_query`): `^`-joined terms of field=, !=, >, >=, <, <=, LIKE, IN,
ISEMPTY, ISNOTEMPTY, plus ORDERBY<field> and ORDERBYDESC<field>, in branches joined by `^NQ`
(OR); a field may dot-walk one
reference (`assignment_group.name`). Seed values written `now-2h`, `now+90m` or `now-3d` are
resolved against the start time. Times are UTC `YYYY-MM-DD HH:MM:SS`.
"""

import base64
import json
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

TABLES = (
    "incident",
    "sys_journal_field",
    "task_sla",
    "change_request",
    "sys_user",
    "sys_user_group",
    "cmdb_ci",
    "contract_sla",
)
TIME_FORMAT = "%Y-%m-%d %H:%M:%S"
# (table, field) -> the table its sys_id value points at
REFS = {
    ("incident", "assignment_group"): "sys_user_group",
    ("incident", "assigned_to"): "sys_user",
    ("incident", "caller_id"): "sys_user",
    ("incident", "opened_by"): "sys_user",
    ("incident", "cmdb_ci"): "cmdb_ci",
    ("change_request", "assignment_group"): "sys_user_group",
    ("change_request", "cmdb_ci"): "cmdb_ci",
    ("task_sla", "task"): "incident",
    ("task_sla", "sla"): "contract_sla",
}
# the field of a referenced row that is its display value
DISPLAY = {
    "sys_user_group": "name",
    "sys_user": "name",
    "cmdb_ci": "name",
    "incident": "number",
    "change_request": "number",
    "contract_sla": "name",
}
CHOICES = {
    ("incident", "state"): {
        "1": "New",
        "2": "In Progress",
        "3": "On Hold",
        "6": "Resolved",
        "7": "Closed",
        "8": "Canceled",
    },
    ("incident", "priority"): {
        "1": "1 - Critical",
        "2": "2 - High",
        "3": "3 - Moderate",
        "4": "4 - Low",
        "5": "5 - Planning",
    },
    ("change_request", "state"): {
        "-5": "New",
        "-4": "Assess",
        "-3": "Authorize",
        "-2": "Scheduled",
        "-1": "Implement",
        "0": "Review",
        "3": "Closed",
    },
}
NUMBER_PREFIX = {"incident": ("INC", 10000), "change_request": ("CHG", 30000)}
OPERATORS = ("ISNOTEMPTY", "ISEMPTY", "LIKE", "IN", "!=", ">=", "<=", "=", ">", "<")
TERM = re.compile(r"^([a-z0-9_]+(?:\.[a-z0-9_]+)?)(" + "|".join(OPERATORS) + r")(.*)$", re.DOTALL)
RELATIVE = re.compile(r"^now(?:([+-])(\d+)([smhd]))?$")
UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400}


class ApiError(Exception):
    def __init__(self, status, message, detail=""):
        super().__init__(message)
        self.status, self.message, self.detail = status, message, detail


def utc_now():
    return datetime.now(UTC)


def stamp(moment):
    return moment.astimezone(UTC).strftime(TIME_FORMAT)


def resolve_relative(value, start):
    """`now-2h` -> a timestamp relative to `start`; anything else unchanged."""
    if isinstance(value, str):
        match = RELATIVE.match(value)
        if match:
            if not match.group(1):
                return stamp(start)
            seconds = int(match.group(2)) * UNITS[match.group(3)]
            return stamp(start + timedelta(seconds=seconds if match.group(1) == "+" else -seconds))
    return value


def number_or_text(value):
    try:
        return float(value), ""
    except (TypeError, ValueError):
        return 0.0, str(value)


def sort_value(value):
    """Numbers sort as numbers, everything else as text; a missing value sorts first."""
    num, text = number_or_text(value)
    return (1, num, "") if text == "" and value not in ("", None) else (0, 0.0, text)


class Store:
    def __init__(self, clock=utc_now):
        self.clock = clock
        self.lock = threading.RLock()
        self.tables = {name: [] for name in TABLES}
        self.seq = 0
        self.counters = {}
        self.webhook = None  # callable(sys_id) set by the server

    # -- loading -------------------------------------------------------------------------
    def load(self, seed):
        start = self.clock()
        for table, rows in seed.items():
            if table not in self.tables:
                raise ValueError(f"seed names an unknown table {table!r}")
            for row in rows:
                row = {k: resolve_relative(v, start) for k, v in row.items()}
                self._insert(table, row, notify=False)

    def _insert(self, table, row, notify=True):
        row = {k: ("" if v is None else str(v)) for k, v in row.items()}
        row.setdefault("sys_id", uuid.uuid4().hex)
        now = stamp(self.clock())
        for field, value in (
            ("sys_created_on", now),
            ("sys_updated_on", row.get("sys_created_on", now)),
            ("sys_mod_count", "0"),
        ):
            row.setdefault(field, value)
        row.setdefault("sys_created_by", "")
        row.setdefault("sys_updated_by", row["sys_created_by"])
        if table in NUMBER_PREFIX and not row.get("number"):
            prefix, base = NUMBER_PREFIX[table]
            self.counters[table] = max(
                self.counters.get(table, base),
                max((int(r["number"][3:]) for r in self.tables[table]), default=base),
            )
            self.counters[table] += 1
            row["number"] = f"{prefix}{self.counters[table]:07d}"
        self.seq += 1
        row["_seq"] = self.seq
        self.tables[table].append(row)
        if notify and table == "incident":
            self.notify(row["sys_id"])
        return row

    def notify(self, sys_id):
        if self.webhook:
            self.webhook(sys_id)

    # -- reads ---------------------------------------------------------------------------
    def by_id(self, table, sys_id):
        return next((r for r in self.tables[table] if r["sys_id"] == sys_id), None)

    def user_name(self, sys_id_or_name):
        for user in self.tables["sys_user"]:
            if sys_id_or_name in (user["sys_id"], user.get("user_name")):
                return user.get("user_name", "")
        return sys_id_or_name

    def walk(self, table, row, path):
        """The raw value of `field` or `ref.field` on a row."""
        head, _, rest = path.partition(".")
        value = row.get(head, "")
        if not rest:
            return value
        target = REFS.get((table, head))
        other = self.by_id(target, value) if target and value else None
        return other.get(rest, "") if other else ""

    def matches(self, table, row, term):
        match = TERM.match(term)
        if not match:
            raise ApiError(400, f"Invalid query term: {term}")
        path, op, wanted = match.groups()
        got = self.walk(table, row, path)
        if op == "ISEMPTY":
            return got == ""
        if op == "ISNOTEMPTY":
            return got != ""
        if op == "=":
            return got == wanted
        if op == "!=":
            return got != wanted
        if op == "LIKE":
            return wanted.lower() in got.lower()
        if op == "IN":
            return got in wanted.split(",")
        left, right = sort_value(got), sort_value(wanted)
        return {">": left > right, ">=": left >= right, "<": left < right, "<=": left <= right}[op]

    def query(self, table, text):
        # ^NQ starts another OR'd branch of AND'd terms; ORDERBY terms order the whole result.
        branches = [[t for t in part.split("^") if t] for part in (text or "").split("^NQ")]
        orders = [t for terms in branches for t in terms if t.startswith("ORDERBY")]
        branches = [[t for t in terms if not t.startswith("ORDERBY")] for terms in branches]
        rows = [
            r
            for r in self.tables[table]
            if any(all(self.matches(table, r, t) for t in terms) for terms in branches)
        ]
        rows.sort(key=lambda r: r["_seq"])
        # Stable sorts, least significant ORDERBY first, so a later ORDERBY breaks the ties of an
        # earlier one and insertion order breaks the rest.
        for order in reversed(orders):
            desc = order.startswith("ORDERBYDESC")
            field = order[len("ORDERBYDESC" if desc else "ORDERBY") :]
            rows.sort(key=lambda r: sort_value(self.walk(table, r, field)), reverse=desc)
        return rows

    # -- shape ---------------------------------------------------------------------------
    def shape(self, table, row, display, fields):
        out = {}
        for name, value in row.items():
            if name.startswith("_") or (fields and name not in fields):
                continue
            ref = REFS.get((table, name))
            shown = value
            if ref:
                other = self.by_id(ref, value) if value else None
                shown = other.get(DISPLAY[ref], "") if other else ""
                raw = {"link": f"/api/now/table/{ref}/{value}", "value": value} if value else ""
            else:
                shown = CHOICES.get((table, name), {}).get(value, value)
                raw = value
            if display == "all":
                out[name] = {"value": value, "display_value": shown}
                if ref and value:
                    out[name]["link"] = raw["link"]
            elif display == "true":
                out[name] = shown
            else:
                out[name] = raw
        return out

    # -- writes --------------------------------------------------------------------------
    def create(self, table, body, user):
        if table not in ("incident", "sys_journal_field", "task_sla", "change_request"):
            raise ApiError(403, "Operation Failed", f"{table} is read-only here")
        row = dict(body)
        for key in ("work_notes", "comments"):
            row.pop(key, None)
        row.setdefault("sys_created_by", user)
        row.setdefault("sys_updated_by", user)
        if table == "incident":
            row.setdefault("state", "1")
            row.setdefault("active", "true")
            row.setdefault("opened_at", stamp(self.clock()))
        created = self._insert(table, row)
        for key in ("work_notes", "comments"):
            if body.get(key):
                self.journal(created, key, body[key], user)
        return created

    def journal(self, incident, element, text, user):
        return self._insert(
            "sys_journal_field",
            {
                "element": element,
                "element_id": incident["sys_id"],
                "name": "incident",
                "value": text,
                "sys_created_by": user,
            },
            notify=False,
        )

    def update(self, table, row, body, user):
        if table not in ("incident", "task_sla", "change_request"):
            raise ApiError(403, "Operation Failed", f"{table} is read-only here")
        if table == "incident":
            state = body.get("state", row.get("state"))
            merged = {**row, **{k: str(v) for k, v in body.items()}}
            if str(state) in ("6", "7") and not (
                merged.get("close_code") and merged.get("close_notes")
            ):
                raise ApiError(
                    403,
                    "Operation Failed",
                    "The following mandatory fields are not filled in: Resolution code, "
                    "Resolution notes",
                )
        for key, value in body.items():
            if key in ("work_notes", "comments"):
                if table == "incident" and value:
                    self.journal(row, key, str(value), user)
            elif key not in ("sys_id", "number", "_seq"):
                row[key] = "" if value is None else str(value)
        if table == "incident" and str(row.get("state")) in ("6", "7", "8"):
            row["active"] = "false"
        row["sys_updated_on"] = stamp(self.clock())
        row["sys_updated_by"] = user
        row["sys_mod_count"] = str(int(row.get("sys_mod_count") or 0) + 1)
        if table == "incident":
            self.notify(row["sys_id"])
        return row


def make_webhook_sender(url, secret, delay):
    """The Business-rule emulation: POST {"sys_id": ...} to `url`, off-thread, 3 tries."""

    def send(sys_id):
        def run():
            request_body = json.dumps({"sys_id": sys_id}).encode()
            headers = {"Content-Type": "application/json"}
            if secret:
                headers["Authorization"] = f"Bearer {secret}"
            for attempt in range(3):
                try:
                    req = urllib.request.Request(url, request_body, headers, method="POST")
                    with urllib.request.urlopen(req, timeout=10) as resp:
                        if 200 <= resp.status < 300:
                            return
                except urllib.error.HTTPError as err:
                    err.close()
                except (urllib.error.URLError, OSError):
                    pass
                if attempt < 2:
                    time.sleep(delay)

        threading.Thread(target=run, daemon=True).start()

    return send


class App:
    def __init__(self, store, env):
        self.store = store
        self.basic_user = env.get("BASIC_USER", "")
        self.basic_password = env.get("BASIC_PASSWORD", "")
        self.client_id = env.get("OAUTH_CLIENT_ID", "")
        self.client_secret = env.get("OAUTH_CLIENT_SECRET", "")
        self.admin_token = env.get("ADMIN_TOKEN", "")
        self.tokens = {}

    def authenticate(self, header):
        """The user_name the request acts as, or None."""
        scheme, _, value = (header or "").partition(" ")
        if scheme.lower() == "basic":
            try:
                user, _, password = base64.b64decode(value).decode().partition(":")
            except ValueError:
                return None
            if self.basic_user and user == self.basic_user and password == self.basic_password:
                return user
        if scheme.lower() == "bearer":
            return self.tokens.get(value)
        return None

    def token(self, form):
        if not self.client_id or form.get("client_id") != self.client_id:
            raise ApiError(401, "invalid_client")
        if form.get("client_secret") != self.client_secret:
            raise ApiError(401, "invalid_client")
        if form.get("grant_type") != "password":
            raise ApiError(400, "unsupported_grant_type")
        if form.get("username") != self.basic_user or form.get("password") != self.basic_password:
            raise ApiError(401, "access_denied")
        value = secrets.token_hex(16)
        self.tokens[value] = form["username"]
        return {
            "access_token": value,
            "refresh_token": secrets.token_hex(16),
            "scope": "useraccount",
            "token_type": "Bearer",
            "expires_in": 1799,
        }

    # -- Table API -----------------------------------------------------------------------
    def table(self, method, parts, params, body, user):
        table = parts[0]
        if table not in TABLES:
            raise ApiError(404, "Invalid table", f"Table {table} does not exist")
        display = params.get("sysparm_display_value", "false")
        fields = [f for f in params.get("sysparm_fields", "").split(",") if f]
        with self.store.lock:
            if len(parts) == 2:
                row = self.store.by_id(table, parts[1])
                if row is None:
                    raise ApiError(
                        404,
                        "No Record found",
                        "Record doesn't exist or ACL restricts the record retrieval",
                    )
                if method == "PATCH":
                    self.store.update(table, row, body, user)
                elif method != "GET":
                    raise ApiError(405, "Method not allowed")
                return 200, {"result": self.store.shape(table, row, display, fields)}, {}
            if method == "POST":
                row = self.store.create(table, body, user)
                return 201, {"result": self.store.shape(table, row, display, fields)}, {}
            if method != "GET":
                raise ApiError(405, "Method not allowed")
            rows = self.store.query(table, params.get("sysparm_query", ""))
            try:
                limit = int(params.get("sysparm_limit", 10000))
                offset = int(params.get("sysparm_offset", 0))
            except ValueError:
                raise ApiError(400, "sysparm_limit and sysparm_offset must be integers") from None
            page = rows[offset : offset + limit]
            result = [self.store.shape(table, r, display, fields) for r in page]
            return 200, {"result": result}, {"X-Total-Count": str(len(rows))}

    # -- admin ---------------------------------------------------------------------------
    def admin(self, method, parts, params, body):
        store = self.store
        with store.lock:
            if parts == ["incidents"] and method == "POST":
                groups = [
                    g
                    for g in store.tables["sys_user_group"]
                    if g["name"] == body.get("assignment_group")
                ]
                if not groups:
                    raise ApiError(400, "Unknown assignment_group")
                row = {
                    "short_description": body.get("short_description", "Fixture incident"),
                    "description": body.get("description", ""),
                    "assignment_group": groups[0]["sys_id"],
                    "priority": str(body.get("priority", "3"))[:1],
                    "category": body.get("category", "software"),
                    "caller_id": self._user_id("customer"),
                    "sys_created_by": "customer",
                }
                if body.get("cmdb_ci"):
                    cis = [c for c in store.tables["cmdb_ci"] if c["name"] == body["cmdb_ci"]]
                    row["cmdb_ci"] = cis[0]["sys_id"] if cis else ""
                created = store.create("incident", row, "customer")
                return 201, {"number": created["number"], "sys_id": created["sys_id"]}
            if len(parts) == 3 and parts[0] == "incidents":
                incident = next(
                    (r for r in store.tables["incident"] if r["number"] == parts[1]), None
                )
                if incident is None:
                    raise ApiError(404, "No such incident")
                if parts[2] == "customer-comment" and method == "POST":
                    store.update(
                        "incident", incident, {"comments": body.get("text", "")}, "customer"
                    )
                    return 200, {"number": incident["number"]}
                if parts[2] == "resolve" and method == "POST":
                    store.update(
                        "incident",
                        incident,
                        {
                            "state": "6",
                            "close_code": body.get("close_code", "Solved (Permanently)"),
                            "close_notes": body.get("close_notes", "Resolved by the customer"),
                        },
                        "customer",
                    )
                    return 200, {"number": incident["number"]}
            if len(parts) == 2 and parts[0] == "sla" and method == "POST":
                incident = next(
                    (r for r in store.tables["incident"] if r["number"] == parts[1]), None
                )
                if incident is None:
                    raise ApiError(404, "No such incident")
                if "pct" not in params:
                    raise ApiError(400, "pct is required")
                sla = next(
                    (r for r in store.tables["task_sla"] if r["task"] == incident["sys_id"]), None
                )
                if sla is None:
                    named = store.tables["contract_sla"]
                    sla = store.create(
                        "task_sla",
                        {
                            "task": incident["sys_id"],
                            "sla": named[0]["sys_id"] if named else "",
                            "active": "true",
                        },
                        "system",
                    )
                store.update("task_sla", sla, {"percentage": params["pct"]}, "system")
                return 200, {"number": incident["number"], "percentage": sla["percentage"]}
        raise ApiError(404, "Unknown admin endpoint")

    def _user_id(self, user_name):
        user = next(
            (u for u in self.store.tables["sys_user"] if u.get("user_name") == user_name), None
        )
        return user["sys_id"] if user else ""


class Handler(BaseHTTPRequestHandler):
    app = None
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _send(self, status, doc, extra=None):
        data = json.dumps(doc).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json;charset=UTF-8")
        self.send_header("Content-Length", str(len(data)))
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(data)

    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(length) if length else b""

    def _handle(self, method):
        raw = self._body()
        parsed = urllib.parse.urlsplit(self.path)
        params = dict(urllib.parse.parse_qsl(parsed.query, keep_blank_values=True))
        parts = [p for p in parsed.path.split("/") if p]
        try:
            if parsed.path == "/oauth_token.do" and method == "POST":
                form = dict(urllib.parse.parse_qsl(raw.decode(), keep_blank_values=True))
                return self._send(200, self.app.token(form))
            body = {}
            if raw:
                try:
                    body = json.loads(raw)
                except ValueError:
                    raise ApiError(400, "Request body is not valid JSON") from None
                if not isinstance(body, dict):
                    raise ApiError(400, "Request body must be a JSON object")
            if parts[:1] == ["fixture"]:
                token = self.headers.get("X-Fixture-Admin", "")
                if not self.app.admin_token or not secrets.compare_digest(
                    token, self.app.admin_token
                ):
                    raise ApiError(403, "Forbidden", "X-Fixture-Admin is missing or wrong")
                status, doc = self.app.admin(method, parts[1:], params, body)
                return self._send(status, doc)
            if parts[:3] == ["api", "now", "table"] and len(parts) in (4, 5):
                user = self.app.authenticate(self.headers.get("Authorization"))
                if user is None:
                    raise ApiError(
                        401, "User Not Authenticated", "Required to provide Auth information"
                    )
                status, doc, extra = self.app.table(method, parts[3:], params, body, user)
                return self._send(status, doc, extra)
            raise ApiError(404, "Not Found")
        except ApiError as exc:
            self._send(
                exc.status,
                {"error": {"message": exc.message, "detail": exc.detail}, "status": "failure"},
            )

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def do_PATCH(self):
        self._handle("PATCH")


def build(env, clock=utc_now):
    """(store, app) from the environment, seeded from SEED or the seed.json beside this file."""
    store = Store(clock)
    seed = Path(env.get("SEED") or Path(__file__).with_name("seed.json"))
    store.load(json.loads(seed.read_text(encoding="utf-8")))
    url = env.get("WEBHOOK_URL")
    if url:
        delay = float(env.get("WEBHOOK_RETRY_DELAY", "1.0"))
        store.webhook = make_webhook_sender(url, env.get("WEBHOOK_SECRET", ""), delay)
    return store, App(store, env)


def serve(env=None, host="0.0.0.0"):
    env = os.environ if env is None else env
    _, app = build(env)
    handler = type("BoundHandler", (Handler,), {"app": app})
    return ThreadingHTTPServer((host, int(env.get("PORT", "8080"))), handler)


if __name__ == "__main__":
    serve().serve_forever()
