"""The issue-agent template turns chat on for members.

papi admits an event a person caused only when the agent passes chat_denial (468-platform
shared/services/agent_identity.py: chat enabled, not paused, the actor a member, or an admin when
access is admins). papi sets an agent's chat_enabled from its subscriptions' chat entry, so a template
without one makes a chat-disabled agent, and every issue a person files is refused actor_chat_denied.
"""

import json
from pathlib import Path

import jsonschema
import yaml
from runwhen_capability.contracts import schema
from runwhen_capability.plugin.compile import compile_tree
from runwhen_capability.plugin.tree import load_dir

PLUGIN = Path(__file__).resolve().parents[2]
PARAMS = {"connection": "linear-sut", "teams": ["OPS", "ENG"]}


def rendered(text):
    """The subscriptions as papi renders them: each '{{params.<name>}}' value replaced by the param."""
    for name, value in PARAMS.items():
        text = text.replace("'{{params.%s}}'" % name, json.dumps(value))
        text = text.replace("{{params.%s}}" % name, value if isinstance(value, str) else json.dumps(value))
    return yaml.safe_load(text)


def test_the_compiled_and_rendered_template_declares_chat_for_members():
    files = compile_tree(load_dir(PLUGIN))["agents"]["issue-agent"]["files"]
    subscriptions = rendered(files["subscriptions.yaml"])
    jsonschema.validate(subscriptions, schema("agent-subscriptions"))
    chats = [s for s in subscriptions if "chat" in s]
    assert chats == [{"chat": {"access": "members"}, "enabled": True}]


def test_the_issue_subscription_works_up_to_five_issues_at_once():
    files = compile_tree(load_dir(PLUGIN))["agents"]["issue-agent"]["files"]
    [event] = [s for s in rendered(files["subscriptions.yaml"]) if "event" in s]
    assert event == {
        "event": "linear-sut/issue.changed",
        "match": {"teamKey": ["OPS", "ENG"]},
        "session": "continuous",
        "concurrency": 5,
        "conversations": ["source"],
    }
