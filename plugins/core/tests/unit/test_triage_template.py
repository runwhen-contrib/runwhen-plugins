"""The default agent's authored configuration survives plugin compilation."""

from pathlib import Path

import yaml
from runwhen_capability.plugin.compile import compile_tree
from runwhen_capability.plugin.tree import load_dir


PLUGIN = Path(__file__).resolve().parents[2]


def test_triage_template_compiles_with_chat_and_four_starters():
    compiled = compile_tree(load_dir(PLUGIN))
    template = compiled["agents"]["triage"]
    files = template["files"]
    front = yaml.safe_load(files["agent.md"].split("---", 2)[1])

    assert front["models"]["primary"] == "chat"
    assert len(front["starters"]) == 4
    assert len({starter["title"] for starter in front["starters"]}) == 4
    assert all(starter["title"].strip() and starter["hint"].strip() for starter in front["starters"])
    subscriptions = yaml.safe_load(files["subscriptions.yaml"])
    assert subscriptions[0] == {"chat": {"access": "members"}, "enabled": True}
    assert template["params"] == {"params": [], "approvals": []}


def test_daily_digest_is_an_off_by_default_weekday_schedule_with_no_delivery():
    compiled = compile_tree(load_dir(PLUGIN))
    subscriptions = yaml.safe_load(compiled["agents"]["triage"]["files"]["subscriptions.yaml"])
    digests = [sub for sub in subscriptions if "schedule" in sub]

    assert len(subscriptions) == 2
    assert len(digests) == 1
    digest = digests[0]
    assert "name" not in digest  # papi accepts names on manual subscriptions only
    assert digest["schedule"] == "0 11 * * 1-5"
    assert digest["session"] == "fresh"
    assert digest["enabled"] is False
    # Recipients and conversations are added by an admin when turning it on, never by the template.
    assert "conversations" not in digest
    assert "notifications" not in digest


def test_daily_digest_prompt_requires_counts_from_lookups_and_marks_quiet_days():
    compiled = compile_tree(load_dir(PLUGIN))
    subscriptions = yaml.safe_load(compiled["agents"]["triage"]["files"]["subscriptions.yaml"])
    prompt = next(sub for sub in subscriptions if "schedule" in sub)["prompt"]

    assert "{{" not in prompt  # a schedule has no subject or fields to render
    assert len(prompt) <= 8192
    for required in ("query skills", "query connections", "deliver_report", "nothing_new=true", "450 words"):
        assert required in prompt
    flat = " ".join(prompt.split())
    assert "Never state how many plugins are installed" in flat
    # deliver_report accepts only runs this session started; a read-only digest starts none.
    assert "Leave `evidence` empty" in flat
