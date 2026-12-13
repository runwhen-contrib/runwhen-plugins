"""Exercise conversation scripts with the real SDK, even before CI discovers the new kind."""

import os
import subprocess
import sys
from pathlib import Path

import yaml
from runwhen_capability.plugin.compile import compile_tree
from runwhen_capability.plugin.conversations import render_key, validate_conversations
from runwhen_capability.plugin.tree import load_dir

ROOT = Path(__file__).resolve().parents[2]


def test_real_sdk_recorded_open_post_update_and_reply_round_trip():
    # These are documented synthetic nonsecret fixture identities, never live credentials.
    env = dict(
        os.environ,
        GITHUB_APP_ID="3",
        GITHUB_INSTALLATION_ID="5",
        GITHUB_BOT_USER_ID="8",
        GITHUB_BOT_LOGIN="review-bot[bot]",
        GITHUB_INSTALLATION_STATUS="active",
    )
    units = ["conversation-pull-request/" + operation for operation in ("open", "post", "update")]
    units.append("event-github-activity/refetch")
    for unit in units:
        result = subprocess.run(
            [
                str(Path(sys.executable).with_name("rwtask")),
                "test",
                unit,
                "--plugin-dir",
                str(ROOT),
            ],
            env=env,
            text=True,
            capture_output=True,
            timeout=120,
        )
        assert result.returncode == 0, result.stdout + result.stderr
    tree = load_dir(ROOT)
    assert not validate_conversations(tree)
    compiled = compile_tree(tree)
    assert compiled["conversations"]["pull-request"]["replyable"] is True
    recording = yaml.safe_load(
        (ROOT / "conversations/pull-request/tests/roundtrip/comment.yaml").read_text()
    )
    template = compiled["conversations"]["pull-request"]["conversation"]["key"]
    assert render_key(template, recording["open"]["outputs"]) == render_key(
        template, recording["reply"]["payload"]
    )
    assert render_key(template, recording["reply"]["payload"]) == "example/demo#12"


def test_mismatched_reply_is_rejected_by_real_sdk(tmp_path):
    import shutil

    clone = tmp_path / "github"
    shutil.copytree(ROOT, clone)
    path = clone / "conversations/pull-request/tests/roundtrip/comment.yaml"
    recording = yaml.safe_load(path.read_text())
    recording["reply"]["payload"]["number"] = "13"
    path.write_text(yaml.safe_dump(recording))
    assert any(
        d.code == "E_CONVERSATION_ROUNDTRIP" for d in validate_conversations(load_dir(clone))
    )
