"""check: what the connection's xMatters user may read, one verdict per declared rule.

A rule is read access to one API resource, `{resource: events, access: read}`. xMatters grants
access through roles (REST Web Service User, Company Supervisor, ...) whose abilities the API does
not list, and enforces it per endpoint with HTTP 403. So the check first looks the connection's
own user up (`GET /people/{username}?embed=roles`) for its identity and roles, which go into the
evidence and the `principal` output, then proves each resource with one `limit=1` read: 200
granted, 403 denied, 404 (an endpoint this instance does not have) unverified. user-deliveries
and audits read historical data (the ability.act.HistoricalDataAccess permission) and need an
event to read, on-call needs a group: they are probed with the first event or group the other
probes returned, and are unverified when there is none. Write rules are unverified: the check
never writes.
"""

from runwhen_capability import permissions
from runwhen_capability.contracts import permission_hash

from . import client
from .errors import RwError
from .util import full_name, stamp

MAX_RULES = 500
API_KEY_PREFIX = "x-api-key-"
SIMPLE = {
    "events": ("events", {"limit": 1}),
    "groups": ("groups", {"limit": 1}),
    "people": ("people", {"limit": 1}),
    "roles": ("roles", {"limit": 1}),
    "forms": ("forms", {"limit": 1}),
    "plans": ("plans", {"limit": 1}),
}
NEEDS_EVENT = ("user-deliveries", "audits")
NEEDS_GROUP = ("on-call",)
DEFAULT_PROBE = "events"  # probed when no rule names a resource, so a check always proves the credential


def _entry(rule, verdict, evidence):
    try:
        return permissions.verdict(rule, verdict, evidence=evidence)
    except RwError:
        plain = {str(k): str(v) for k, v in rule.items()}
        return {"hash": permission_hash(plain), "rule": plain, "verdict": verdict, "evidence": evidence}


def _parse(rule):
    """(resource, access) of an xMatters rule, or (None, None)."""
    if not set(rule) <= {"resource", "access"} or not isinstance(rule.get("resource"), str):
        return None, None
    access = rule.get("access", "read")
    if access not in ("read", "write"):
        return None, None
    return rule["resource"].strip(), access


def lookup(ctx, username):
    """The connection's own person with roles (GET /people/{username}?embed=roles, the username
    expanded by curl from XMATTERS_USERNAME), or None when the user cannot be looked up: an API
    key (`x-api-key-...` is not a person), or a web login that is not the user's targetName (403,
    404). Raises on 401 and transport errors."""
    if username and username.lower().startswith(API_KEY_PREFIX):
        return None
    try:
        return client.get(ctx, f"people/{client.SELF}", {"embed": ["roles"]})
    except RwError as exc:
        if client.status_of(exc) in (403, 404):
            return None
        raise


def principal_of(person, username):
    if person is None:
        return {"source": "credential", "targetName": username or "", "roles": []}
    roles = (person.get("roles") or {}).get("data") if isinstance(person.get("roles"), dict) else []
    return {
        "source": "lookup",
        "targetName": str(person.get("targetName") or username or ""),
        "id": str(person.get("id") or ""),
        "name": full_name(person),
        "status": str(person.get("status") or ""),
        "licenseType": str(person.get("licenseType") or ""),
        "roles": sorted({str(r.get("name")) for r in roles or [] if isinstance(r, dict) and r.get("name")}),
    }


class Prober:
    """Runs each probe once and remembers the first event and group id it saw."""

    def __init__(self, ctx, who):
        self.ctx = ctx
        self.who = who
        self.results = {}
        self.event_id = None
        self.group_id = None

    def _read(self, path, params, shown):
        try:
            doc = client.get(self.ctx, path, params)
        except RwError as exc:
            status = client.status_of(exc)
            if status == 403:
                return "denied", f"{shown} was refused for {self.who} (HTTP 403): {exc}", None
            if status == 404:
                return "unverified", f"{shown} answered 404: this instance does not serve it ({exc})", None
            raise
        return "granted", f"{shown} answered for {self.who}", doc

    def _first_id(self, doc):
        rows = (doc or {}).get("data") if isinstance(doc, dict) else None
        for row in rows or []:
            if isinstance(row, dict) and row.get("id"):
                return str(row["id"])
        return None

    def probe(self, resource):
        if resource in self.results:
            return self.results[resource]
        if resource in SIMPLE:
            path, params = SIMPLE[resource]
            verdict, evidence, doc = self._read(path, params, f"GET /{path}?limit=1")
            if resource == "events":
                self.event_id = self._first_id(doc)
            if resource == "groups":
                self.group_id = self._first_id(doc)
        elif resource in NEEDS_EVENT:
            if "events" not in self.results:
                self.probe("events")
            if not self.event_id:
                events_verdict = self.results["events"][0]
                why = "returned none" if events_verdict == "granted" else f"was {events_verdict}"
                verdict, evidence = "unverified", f"{resource} is probed on an event and GET /events {why}"
            elif resource == "user-deliveries":
                path = f"events/{self.event_id}/user-deliveries"
                verdict, evidence, _ = self._read(
                    path, {"at": stamp(self.ctx.now()), "limit": 1}, f"GET /{path}?at=<now>&limit=1"
                )
            else:
                verdict, evidence, _ = self._read(
                    "audits", {"eventId": self.event_id, "limit": 1}, f"GET /audits?eventId={self.event_id}&limit=1"
                )
        elif resource in NEEDS_GROUP:
            if "groups" not in self.results:
                self.probe("groups")
            if not self.group_id:
                groups_verdict = self.results["groups"][0]
                why = "returned none" if groups_verdict == "granted" else f"was {groups_verdict}"
                verdict, evidence = "unverified", f"on-call is probed on a group and GET /groups {why}"
            else:
                verdict, evidence, _ = self._read(
                    "on-call",
                    {"groups": [self.group_id], "membersPerShift": 1},
                    f"GET /on-call?groups={self.group_id}",
                )
        else:
            return None
        self.results[resource] = (verdict, evidence)
        return self.results[resource]


def check(ctx, rules, username):
    if not isinstance(rules, list) or len(rules) > MAX_RULES:
        raise RwError("invalid_input", f"rules must be a list of at most {MAX_RULES} rules")
    if any(not isinstance(r, dict) or not r for r in rules):
        raise RwError("invalid_input", "every rule must be a non-empty object")
    rules = [dict(r) for r in rules]

    person = lookup(ctx, username)
    principal = principal_of(person, username)
    who = principal["targetName"] or "the connection's user"
    if principal["roles"]:
        who += f" (roles: {', '.join(principal['roles'])})"
    prober = Prober(ctx, who)
    if person is not None:
        prober.results["people"] = ("granted", f"GET /people/{principal['targetName']}?embed=roles answered for {who}")

    wanted = [r for r in (_parse(rule) for rule in rules) if r[0] and r[1] == "read"]
    if not any(resource in SIMPLE or resource in NEEDS_EVENT or resource in NEEDS_GROUP for resource, _ in wanted):
        prober.probe(DEFAULT_PROBE)

    out = []
    for rule in rules:
        resource, access = _parse(rule)
        if resource is None:
            out.append(_entry(rule, "unverified", "not evaluated: not an xMatters {resource, access} rule"))
        elif access == "write":
            out.append(_entry(rule, "unverified", f"write access to {resource} is not probed: the check never writes"))
        else:
            result = prober.probe(resource)
            if result is None:
                out.append(_entry(rule, "unverified", f"{resource} has no read probe"))
            else:
                out.append(_entry(rule, *result))
    return {"access": {"checkedAt": stamp(ctx.now()), "rules": out}, "principal": principal}
