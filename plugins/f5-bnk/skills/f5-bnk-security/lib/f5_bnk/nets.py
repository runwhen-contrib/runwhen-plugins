"""CIDR and address helpers (stdlib ipaddress only)."""

import ipaddress


def network(text):
    """ip_network for a CIDR or a bare address (strict=False), or None."""
    if not isinstance(text, str) or not text.strip():
        return None
    try:
        return ipaddress.ip_network(text.strip(), strict=False)
    except ValueError:
        return None


def address(text):
    """ip_address for 'a.b.c.d', 'a.b.c.d:port' or '[v6]:port', or None."""
    if not isinstance(text, str) or not text.strip():
        return None
    s = text.strip()
    if s.startswith("[") and "]" in s:
        s = s[1 : s.index("]")]
    elif s.count(":") == 1:
        s = s.split(":", 1)[0]
    try:
        return ipaddress.ip_address(s)
    except ValueError:
        return None


def contains(outer, inner):
    """Whether CIDR or address `inner` lies inside CIDR `outer` (None when either is unparsable)."""
    o, i = network(outer), network(inner)
    if o is None or i is None or o.version != i.version:
        return None if (o is None or i is None) else False
    return i.subnet_of(o)


def covered(inner, outers):
    """Whether `inner` lies inside any CIDR of `outers`: True / False, None when nothing parses."""
    results = [contains(o, inner) for o in outers or []]
    if any(r is True for r in results):
        return True
    if any(r is False for r in results):
        return False
    return None


def overlaps(a, b):
    na, nb = network(a), network(b)
    if na is None or nb is None or na.version != nb.version:
        return False
    return na.overlaps(nb)
