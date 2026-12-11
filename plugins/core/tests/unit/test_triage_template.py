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
    assert yaml.safe_load(files["subscriptions.yaml"]) == [{"chat": {"access": "members"}, "enabled": True}]
    assert template["params"] == {"params": [], "approvals": []}
