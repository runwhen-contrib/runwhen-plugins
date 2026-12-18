"""Statement text as the skills report it: literals replaced by `?`, comments and identifiers kept, cut to a limit.

A running statement can carry customer data in its literals (an element id, a client code, a payload). The skills
show its shape the way performance_schema's DIGEST_TEXT does, so the reader still sees what runs (and any comment
that says who runs it and why) without the values.
"""

import re

LIMIT = 1024
_TOKEN = re.compile(r"/\*.*?\*/|--[^\n]*|#[^\n]*|'(?:[^'\\]|\\.|'')*'|\"(?:[^\"\\]|\\.)*\"|`[^`]*`|"
                    r"\b0x[0-9a-fA-F]+\b|\b[xX]'[0-9a-fA-F]*'|\b\d+(?:\.\d+)?(?:[eE][-+]?\d+)?\b", re.S)


def normalize(sql, limit=LIMIT):
    """`sql` with string, number and hex literals replaced by ?, whitespace collapsed, cut to `limit` characters.
    None stays None."""
    if sql is None:
        return None

    def sub(m):
        tok = m.group(0)
        if tok.startswith(("/*", "--", "#", "`")):
            return tok
        if tok.startswith('"'):
            return "?"
        return "?"

    text = " ".join(_TOKEN.sub(sub, str(sql)).split())
    return text if len(text) <= limit else text[: limit - 3] + "..."
