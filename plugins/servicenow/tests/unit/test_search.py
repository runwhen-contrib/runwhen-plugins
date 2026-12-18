"""search-knowledge and find-similar-incidents: the encoded queries they send and how they rank what
comes back, against a fake curl that answers from canned rows."""

import json
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from snow_ticket_ops import search
from snow_ticket_ops.errors import RwError


def row(**fields):
    return {k: {"value": v, "display_value": v} for k, v in fields.items()}


class Ctx:
    """ctx.run answers each Table API call with `answer(table, params)`; `seen` keeps the params."""

    def __init__(self, answer):
        self.answer = answer
        self.seen = []

    def run(self, argv, timeout=None, check=False):
        url = argv[argv.index("--expand-url") + 1]
        parts = urlsplit(url.replace("{{SNOW_INSTANCE_URL:trim}}", "https://x"))
        params = {k: v[0] for k, v in parse_qs(parts.query).items()}
        table = parts.path.rsplit("/", 1)[-1]
        self.seen.append((table, params))
        body = {"result": self.answer(table, params)}
        return SimpleNamespace(returncode=0, stdout=json.dumps(body) + "\n200", stderr="")


def test_terms_keep_words_and_phrases_and_drop_short_words_carets_and_repeats():
    got = search.terms('Luna "socket  timeout" hsm^x to HSM (netscaler), a')
    assert got == ["Luna", "socket timeout", "hsm x", "HSM", "netscaler"]
    assert search.terms("luna LUNA Luna") == ["luna"]
    assert len(search.terms(" ".join(f"word{i}" for i in range(20)))) == search.MAX_TERMS


def test_terms_refuse_a_non_string():
    with pytest.raises(RwError) as exc:
        search.terms(["luna"])
    assert exc.value.code == "invalid_input"


def test_all_of_ands_one_or_group_per_word():
    q = search.all_of(("a", "b"), ["x", "y"])
    assert q == "aLIKEx^ORbLIKEx^aLIKEy^ORbLIKEy"
    assert search.any_of(("a", "b"), ["x", "y"]) == "aLIKEx^ORbLIKEx^ORaLIKEy^ORbLIKEy"


def test_plain_turns_article_html_into_lines():
    html = "<h2>Fix</h2><p>Restart&nbsp;the <b>Luna</b> client.</p><ul><li>one</li><li>two</li></ul>x<br/>y"
    assert search.plain(html) == "Fix\nRestart the Luna client.\n- one\n- two\nx\ny"


def test_knowledge_search_returns_full_matches_and_skips_the_any_word_query_when_enough():
    kb = row(
        sys_id="1" * 32,
        number="KB0010214",
        short_description="BlueField-3 reflash: post-flash checklist",
        text="<p>Set the MTU to 9000 after a reflash.</p>",
        sys_updated_on="2026-11-01 10:00:00",
    )
    ctx = Ctx(lambda table, params: [kb])
    out = search.search_knowledge(ctx, "mtu reflash", 1)
    assert [i["number"] for i in out["items"]] == ["KB0010214"]
    assert out["items"][0]["matched"] == ["mtu", "reflash"]
    assert out["items"][0]["text"] == "Set the MTU to 9000 after a reflash."
    assert len(ctx.seen) == 1
    table, params = ctx.seen[0]
    assert table == "kb_knowledge"
    assert params["sysparm_query"].startswith(
        "workflow_state=published^short_descriptionLIKEmtu^OR"
    )
    assert params["sysparm_query"].endswith("^ORDERBYDESCsys_updated_on")
    assert params["sysparm_limit"] == "1"


def test_knowledge_search_fills_with_partial_matches_ranked_by_how_many_words_they_hold():
    full = row(sys_id="a" * 32, number="KB1", short_description="luna netscaler", text="")
    one = row(sys_id="b" * 32, number="KB2", short_description="netscaler only", text="")
    two = row(sys_id="c" * 32, number="KB3", short_description="luna hsm", text="netscaler")

    def answer(table, params):
        if "^ORshort_descriptionLIKEnetscaler" in params["sysparm_query"]:
            return [full, one, two]  # the any-word query, newest first
        return [two]  # every word

    ctx = Ctx(answer)
    out = search.search_knowledge(ctx, "luna netscaler hsm", 5)
    assert [(i["number"], i["matched"]) for i in out["items"]] == [
        ("KB3", ["luna", "netscaler", "hsm"]),
        ("KB1", ["luna", "netscaler"]),
        ("KB2", ["netscaler"]),
    ]
    assert [p["sysparm_limit"] for _, p in ctx.seen] == ["5", "100"]
    assert out["more"] is False


def test_knowledge_search_needs_a_real_keyword():
    with pytest.raises(RwError) as exc:
        search.search_knowledge(Ctx(lambda *_: []), "a to", 5)
    assert exc.value.code == "invalid_input"


def test_similar_incidents_search_closed_incidents_and_list_the_kb_their_notes_cite():
    inc = row(
        sys_id="d" * 32,
        number="INC0009412",
        short_description="stalls on long completions",
        state="Closed",
        close_notes="Re-applied MTU 9000 and added the step to KB0010214.",
        opened_at="2026-12-01 10:00:00",
    )
    ctx = Ctx(lambda table, params: [inc])
    out = search.find_similar_incidents(ctx, "mtu", "", "", 30, 10)
    assert out["items"][0]["kb"] == ["KB0010214"]
    assert out["items"][0]["matched"] == ["mtu"]
    ((table, params),) = ctx.seen
    assert table == "incident"
    assert params["sysparm_query"] == (
        "stateIN6,7^opened_at>=javascript:gs.daysAgoStart(30)"
        "^short_descriptionLIKEmtu^ORdescriptionLIKEmtu^ORclose_notesLIKEmtu^ORDERBYDESCopened_at"
    )


def test_similar_incidents_match_an_incidents_ci_and_leave_it_out():
    me = row(sys_id="e" * 32, number="INC1", cmdb_ci="f" * 32)
    me["cmdb_ci"]["display_value"] = "osl1-r07-gpu01-bf3"

    def answer(table, params):
        return [me] if params["sysparm_query"] == "number=INC1" else []

    ctx = Ctx(answer)
    out = search.find_similar_incidents(ctx, "", "", "INC1", 365, 10)
    assert out["ci"] == "osl1-r07-gpu01-bf3"
    query = ctx.seen[-1][1]["sysparm_query"]
    assert f"^cmdb_ci={'f' * 32}^sys_id!={'e' * 32}^ORDERBYDESCopened_at" in query
    assert out["total"] == 0 and out["more"] is False


@pytest.mark.parametrize(
    ("ci", "term"),
    [("osl1-r07-gpu01-bf3", "cmdb_ci.name=osl1-r07-gpu01-bf3"), ("f" * 32, "cmdb_ci=" + "f" * 32)],
)
def test_similar_incidents_take_a_ci_by_name_or_sys_id(ci, term):
    ctx = Ctx(lambda *_: [])
    search.find_similar_incidents(ctx, "", ci, "", 365, 10)
    assert f"^{term}^ORDERBY" in ctx.seen[0][1]["sysparm_query"]


def test_similar_incidents_need_keywords_or_a_ci():
    with pytest.raises(RwError) as exc:
        search.find_similar_incidents(Ctx(lambda *_: []), "", "", "", 365, 10)
    assert exc.value.code == "invalid_input"


def test_the_credential_stays_out_of_argv():
    calls = []

    class Recording(Ctx):
        def run(self, argv, timeout=None, check=False):
            calls.append(argv)
            return super().run(argv, timeout, check)

    search.search_knowledge(Recording(lambda *_: []), "luna", 5)
    assert calls and all("Authorization: {{SNOW_AUTH:trim}}" in argv for argv in calls)


def test_searches_ask_for_no_reference_links():
    ctx = Ctx(lambda *_: [])
    search.find_similar_incidents(ctx, "mtu reflash", "", "", 365, 10)
    assert [p["sysparm_exclude_reference_link"] for _, p in ctx.seen] == ["true", "true"]


def test_an_unknown_incident_is_not_found():
    with pytest.raises(RwError) as exc:
        search.find_similar_incidents(Ctx(lambda *_: []), "", "", "INC404", 365, 10)
    assert exc.value.code == "not_found"
