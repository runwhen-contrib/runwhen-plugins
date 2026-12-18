"""search-knowledge and find-similar-incidents: where someone already wrote the fix down.

Both are keyword searches written as encoded queries (`fieldLIKEterm`, joined with `^OR`), which every
instance answers without the Zing text index. A search runs in two steps:

1. every keyword must appear (in any of the searched fields): the best matches, newest first;
2. when that finds fewer than `limit`, any keyword may appear: one page of candidates, ranked by
   how many keywords each one holds, then newest first.

Keywords are words or "quoted phrases". Words shorter than 3 characters are dropped (LIKE on two
letters matches nearly everything), and so is `^`, which would end the encoded query term.
"""

import html
import re

from . import client
from .errors import RwError
from .records import display, value

TERM = re.compile(r'"([^"]*)"|(\S+)')
PUNCTUATION = ".,;:!?()[]{}<>'\"`"
KB_NUMBER = re.compile(r"\bKB\d{7,}\b")
MIN_TERM = 3
MAX_TERMS = 8
TEXT_LIMIT = 4000
DESCRIPTION_LIMIT = 1000
CANDIDATES = client.PAGE_SIZE

KB_SEARCHED = ("short_description", "text", "meta", "number")
KB_FIELDS = [
    "sys_id",
    "number",
    "short_description",
    "text",
    "meta",
    "kb_knowledge_base",
    "kb_category",
    "sys_updated_on",
]
INCIDENT_SEARCHED = ("short_description", "description", "close_notes")
INCIDENT_FIELDS = [
    "sys_id",
    "number",
    "short_description",
    "description",
    "state",
    "priority",
    "cmdb_ci",
    "assignment_group",
    "opened_at",
    "resolved_at",
    "closed_at",
    "close_code",
    "close_notes",
]
RESOLVED_STATES = "6,7"  # Resolved, Closed; Canceled (8) carries no fix
SYS_ID = re.compile(r"^[0-9a-f]{32}$")


def terms(keywords):
    """The distinct search terms in `keywords`, in order, at most MAX_TERMS."""
    if not isinstance(keywords, str):
        raise RwError("invalid_input", "keywords must be a string")
    out, seen = [], set()
    for quoted, word in TERM.findall(keywords):
        text = quoted if quoted else word.strip(PUNCTUATION)
        text = " ".join(text.replace("^", " ").split())
        if len(text) < MIN_TERM or text.casefold() in seen:
            continue
        seen.add(text.casefold())
        out.append(text)
    return out[:MAX_TERMS]


def any_of(fields, words):
    """An encoded query OR group: one of `words` in one of `fields`."""
    return "^OR".join(f"{field}LIKE{word}" for word in words for field in fields)


def all_of(fields, words):
    """Every one of `words`, each in any of `fields`."""
    return "^".join(any_of(fields, [word]) for word in words)


def query(*parts):
    return "^".join(p for p in parts if p)


def matched(row, fields, words):
    """The words a record holds in its searched fields (case-insensitive)."""
    hay = "\n".join(value(row, f) for f in fields).casefold()
    return [w for w in words if w.casefold() in hay]


def clip(text, limit):
    return text if len(text) <= limit else text[: limit - 6].rstrip() + " [...]"


def plain(markup):
    """KB article HTML as plain text: block ends become newlines, tags go, entities decode."""
    text = re.sub(r"(?i)<\s*br\s*/?>|</\s*(p|div|li|tr|h[1-6]|pre|blockquote)\s*>", "\n", markup)
    text = re.sub(r"(?i)<\s*li[^>]*>", "- ", text)
    text = html.unescape(re.sub(r"<[^>]+>", "", text))
    lines = (" ".join(line.split()) for line in text.splitlines())
    return "\n".join(line for line in lines if line)


def rows(ctx, table, encoded, fields, limit):
    """One page of `table`, display values `all`, without reference links (nobody follows them)."""
    params = {
        "sysparm_display_value": "all",
        "sysparm_exclude_reference_link": "true",
        "sysparm_limit": str(limit),
        "sysparm_query": encoded,
        "sysparm_fields": ",".join(fields),
    }
    result, _ = client.call(ctx, "GET", f"table/{table}", params)
    if not isinstance(result, list):
        raise RwError("internal", f"ServiceNow's {table} answer is not a list")
    return result


def search(ctx, table, base, searched, fields, words, limit, newest):
    """(rows, each with its matched words, best first; True when more may exist)."""
    order = f"^ORDERBYDESC{newest}"
    if not words:
        found = rows(ctx, table, query(base) + order, fields, limit)
        return [(r, []) for r in found], len(found) == limit
    found = rows(ctx, table, query(base, all_of(searched, words)) + order, fields, limit)
    best = [(r, list(words)) for r in found]
    more = len(found) == limit
    if len(best) < limit and len(words) > 1:
        seen = {value(r, "sys_id") for r, _ in best}
        page = rows(ctx, table, query(base, any_of(searched, words)) + order, fields, CANDIDATES)
        more = len(page) == CANDIDATES
        partial = [(r, matched(r, searched, words)) for r in page if value(r, "sys_id") not in seen]
        # sorted() is stable: equal counts keep the server's newest-first order.
        partial = sorted((p for p in partial if p[1]), key=lambda p: -len(p[1]))
        best += partial[: limit - len(best)]
    return best, more


def search_knowledge(ctx, keywords, limit):
    words = terms(keywords)
    if not words:
        raise RwError(
            "invalid_input",
            f"keywords must hold at least one word of {MIN_TERM} or more characters",
        )
    found, more = search(
        ctx,
        "kb_knowledge",
        "workflow_state=published",
        KB_SEARCHED,
        KB_FIELDS,
        words,
        limit,
        "sys_updated_on",
    )
    items = []
    for row, hits in found:
        text = plain(value(row, "text"))
        items.append(
            {
                "number": value(row, "number"),
                "sys_id": value(row, "sys_id"),
                "short_description": value(row, "short_description"),
                "knowledge_base": display(row, "kb_knowledge_base"),
                "category": display(row, "kb_category"),
                "updated": value(row, "sys_updated_on"),
                "matched": hits,
                "text": clip(text, TEXT_LIMIT),
            }
        )
    return {"terms": words, "total": len(items), "more": more, "items": items}


def ci_condition(ctx, ci, incident):
    """(the encoded query for the CI to match, the CI as shown, the incident to leave out)."""
    ci = (ci or "").strip()
    incident = (incident or "").strip()
    skip = ""
    if incident:
        if "^" in incident:
            raise RwError("invalid_input", "incident must be an incident number or sys_id")
        key = "sys_id" if SYS_ID.match(incident) else "number"
        found = rows(ctx, "incident", f"{key}={incident}", ["sys_id", "number", "cmdb_ci"], 1)
        if not found:
            raise RwError("not_found", f"no incident {incident}")
        row = found[0]
        skip = value(row, "sys_id")
        if not ci:
            if not value(row, "cmdb_ci"):
                raise RwError(
                    "invalid_input",
                    f"incident {value(row, 'number') or incident} has no configuration item; "
                    "pass keywords or ci instead",
                )
            return f"cmdb_ci={value(row, 'cmdb_ci')}", display(row, "cmdb_ci"), skip
    if not ci:
        return "", "", skip
    if "^" in ci:
        raise RwError("invalid_input", "ci must not contain '^'")
    if SYS_ID.match(ci):
        return f"cmdb_ci={ci}", ci, skip
    return f"cmdb_ci.name={ci}", ci, skip


def find_similar_incidents(ctx, keywords, ci, incident, days, limit):
    words = terms(keywords)
    if not words and not (ci or "").strip() and not (incident or "").strip():
        raise RwError(
            "invalid_input",
            "pass keywords, a configuration item (ci), or an incident whose configuration item to match",
        )
    on_ci, ci_shown, skip = ci_condition(ctx, ci, incident)
    base = query(
        f"stateIN{RESOLVED_STATES}",
        f"opened_at>=javascript:gs.daysAgoStart({int(days)})",
        on_ci,
        f"sys_id!={skip}" if skip else "",
    )
    found, more = search(
        ctx, "incident", base, INCIDENT_SEARCHED, INCIDENT_FIELDS, words, limit, "opened_at"
    )
    items = []
    for row, hits in found:
        notes = value(row, "close_notes")
        cited = KB_NUMBER.findall(notes + "\n" + value(row, "description"))
        items.append(
            {
                "number": value(row, "number"),
                "sys_id": value(row, "sys_id"),
                "short_description": value(row, "short_description"),
                "state": display(row, "state"),
                "priority": display(row, "priority"),
                "cmdb_ci": display(row, "cmdb_ci"),
                "assignment_group": display(row, "assignment_group"),
                "opened_at": value(row, "opened_at"),
                "resolved_at": value(row, "resolved_at"),
                "closed_at": value(row, "closed_at"),
                "close_code": value(row, "close_code"),
                "close_notes": notes,
                "kb": list(dict.fromkeys(cited)),
                "matched": hits,
                "description": clip(value(row, "description"), DESCRIPTION_LIMIT),
            }
        )
    return {
        "terms": words,
        "ci": ci_shown,
        "days": int(days),
        "total": len(items),
        "more": more,
        "items": items,
    }


__all__ = ["find_similar_incidents", "search_knowledge", "terms"]
