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
            check=False,
            env=env,
            text=True,
            capture_output=True,
            timeout=120,
        )
        assert result.returncode == 0, result.stdout + result.stderr
    tree = load_dir(ROOT)
    assert not validate_conversations(tree)
    compiled = compile_tree(tree)
    conversation = compiled["conversations"]["pull-request"]
    assert conversation["replyable"] is True
    for operation in ("open", "post", "update"):
        binding = conversation["operations"][operation]
        assert len(binding) == 1
        assert binding[0]["taskRef"] == "github:conversation-pull-request/" + operation
        assert binding[0]["credentialType"] == "github/app"
    assert conversation["operations"]["open"][0]["inputs"] == {}
    assert conversation["conversation"]["target"]["owner"]["type"] == "string"
    recording = yaml.safe_load(
        (ROOT / "conversations/pull-request/tests/roundtrip/comment.yaml").read_text()
    )
    template = compiled["connectors"]["github"]["definition"]["subjects"]["pull-request"]["key"]
    assert render_key(template, recording["open"]["outputs"]["keyFields"]) == render_key(
        template, recording["reply"]["payload"]
    )
    assert render_key(template, recording["reply"]["payload"]) == "example/demo/12"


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


def test_runtime_mixed_case_open_and_refetched_reply_share_key(monkeypatch, tmp_path):
    from runwhen_capability.plugin.fixtures import load_scenario
    from runwhen_capability.plugin.run import RunSpec, execute, resolve_target
    from runwhen_capability.plugin.shims import ShimSession

    for name, value in {
        "GITHUB_APP_ID": "3",
        "GITHUB_INSTALLATION_ID": "5",
        "GITHUB_BOT_USER_ID": "8",
        "GITHUB_BOT_LOGIN": "review-bot[bot]",
        "GITHUB_INSTALLATION_STATUS": "active",
    }.items():
        monkeypatch.setenv(name, value)
    tree = load_dir(ROOT)
    compiled = compile_tree(tree)

    def replay(ref, path, scope):
        scenario = load_scenario(ROOT / path)
        task = next(t for t in compiled["tasks"] if t["ref"] == ref)
        target = resolve_target(scenario.resource, tree, identity_overrides=scenario.identity)
        with ShimSession.replay(scenario.calls, ["curl"]) as session:
            outcome = execute(
                RunSpec(
                    task=task,
                    files=tree.files,
                    executable=tree.executable,
                    target=target,
                    inputs=scenario.inputs,
                    settings=scenario.settings,
                    now=scenario.now,
                ),
                scope_dir=tmp_path / scope,
                path_prepend=session.path_prepend,
                shim_env=session.env,
            )
            assert not session.mismatches()
            assert not session.unconsumed()
        assert outcome.envelope["status"] == "ok", outcome.log_tail
        return outcome.envelope["outputs"]

    opened = replay(
        "github:conversation-pull-request/open",
        "conversations/pull-request/tests/open/mixed-case.yaml",
        "open",
    )
    replied = replay(
        "github:event-github-activity/refetch",
        "events/github-activity/tests/refetch/mixed-case.yaml",
        "reply",
    )["events"][0]
    template = compiled["connectors"]["github"]["definition"]["subjects"]["pull-request"]["key"]
    assert (
        opened["subject"]
        == replied["subject"]
        == {"type": "pull-request", "key": "Example/Demo/12"}
    )
    assert render_key(template, opened["keyFields"]) == render_key(template, replied["payload"])
