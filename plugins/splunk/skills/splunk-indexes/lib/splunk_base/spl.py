"""SPL as the plugin sends it: a search string normalized, refused when it would write or act, and the indexes a
saved search names. Pure: no I/O.

The search task is read-only, so it refuses every command that writes to an index, a lookup or a file, sends
something (email, alert actions, ServiceNow, a database), runs a script, deletes, or reads the REST API (`| rest`
can read storage/passwords). The check covers every command in the string, subsearches included, after quoted
strings are blanked. Macros (`` `name` ``) are expanded by Splunk and can't be checked here; the identity's role
is the real fence, so give it no write capability (README).
"""

import fnmatch
import re

from .errors import RwError

MAX_QUERY = 20000

DENIED = {
    "collect": "writes events to an index",
    "summaryindex": "writes events to an index",
    "mcollect": "writes metrics to an index",
    "meventcollect": "writes metrics to an index",
    "tscollect": "writes tsidx files",
    "outputlookup": "writes a lookup",
    "outputcsv": "writes a file",
    "outputtext": "writes a field",
    "sendemail": "sends email",
    "sendalert": "runs an alert action",
    "delete": "deletes events",
    "script": "runs a script",
    "run": "runs a script",
    "runshellscript": "runs a script",
    "dump": "writes files",
    "rest": "reads the REST API, including secrets; use the plugin's list tasks",
    "dbxquery": "runs SQL against a database",
    "dbxoutput": "writes to a database",
    "dbxlookup": "queries a database",
    "snowincident": "creates ServiceNow incidents",
    "snowincidentstream": "creates ServiceNow incidents",
    "snowevent": "creates ServiceNow events",
    "snoweventstream": "creates ServiceNow events",
}

_QUOTED = re.compile(r'"(?:\\.|[^"\\])*"')
_COMMAND = re.compile(r"(?:^|[|\[])\s*([A-Za-z_][A-Za-z0-9_]*)")
_GENERATING = re.compile(r"^\s*\|")
_SEARCH = re.compile(r"^\s*search\b", re.IGNORECASE)


def commands(query):
    """The command names of a search string, subsearches included, lowercased. `map` runs the search in its
    quoted argument, so when it is present the quoted strings are read as SPL too."""
    bare = _QUOTED.sub('""', query)
    found = [m.group(1).lower() for m in _COMMAND.finditer(bare)]
    if "map" in found:
        inner = " | ".join(s[1:-1].replace('\\"', '"') for s in _QUOTED.findall(query))
        found += [m.group(1).lower() for m in _COMMAND.finditer(inner)]
    return found


def normalize(query):
    """The search string Splunk is sent: trimmed, `search ` prefixed unless it starts with a generating command
    (`| tstats ...`). Raises invalid_input for an empty or too long string, or one with a refused command."""
    query = str(query or "").strip()
    if not query:
        raise RwError("invalid_input", "query is required: an SPL search such as `index=main error | head 20`")
    if len(query) > MAX_QUERY:
        raise RwError("invalid_input", f"query is longer than {MAX_QUERY} characters")
    if not _GENERATING.match(query) and not _SEARCH.match(query):
        query = "search " + query
    for name in commands(query):
        if name in DENIED:
            raise RwError("invalid_input", f"the search task is read-only: `{name}` {DENIED[name]}")
    return query


# index=foo, index="foo", index = foo*, index IN (a, "b")
_INDEX_EQ = re.compile(r"""(?<![A-Za-z0-9_!])index\s*=\s*("([^"]+)"|'([^']+)'|([A-Za-z0-9_\-*]+))""", re.IGNORECASE)
_INDEX_IN = re.compile(r"""(?<![A-Za-z0-9_])index\s+IN\s*\(([^)]*)\)""", re.IGNORECASE)


def indexes_in(query, known=None):
    """The index names a search names with index=... or index IN (...). With `known` (the index names that exist)
    wildcards are expanded against it and dropped when nothing matches; internal indexes match only a pattern that
    starts with `_`, as in Splunk. Without it, wildcard patterns are returned as written."""
    names = []
    for match in _INDEX_EQ.finditer(query or ""):
        names.append(match.group(2) or match.group(3) or match.group(4))
    for match in _INDEX_IN.finditer(query or ""):
        for part in match.group(1).split(","):
            part = part.strip().strip("\"'")
            if part:
                names.append(part)
    out = []
    for name in names:
        if "*" in name and known is not None:
            matched = [k for k in known if fnmatch.fnmatchcase(k, name) and (name.startswith("_") or not k.startswith("_"))]
        else:
            matched = [name]
        for item in matched:
            if item not in out:
                out.append(item)
    return out
