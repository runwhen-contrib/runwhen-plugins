"""Release allowlists build the same bytes as plugin-tools git sync."""

import hashlib
import json
import os
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ci"))
sys.path.insert(0, str(ROOT / "plugins/plugin-tools/skills/plugin-tools/lib"))

from build_snapshot import BuildError, build_snapshot, check_runtime_versions, main
from plugin_tools.archive import FileEntry
from plugin_tools.prepare import prepare

STAMP = "2026-12-11T00:00:00Z"
RUNTIME = "runtimes/universal/v1.3.0"


def git(repo, *args):
    env = {
        **os.environ,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.invalid",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.invalid",
    }
    return subprocess.run(
        ["git", "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *args],
        cwd=repo,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def plugin_tree(name, version):
    return {
        "plugin.yaml": (
            f"apiVersion: runwhen.com/plugin/v1\nname: {name}\nversion: {version}\n"
            f"description: The {name} plugin.\n"
        ).encode(),
        "skills/guide/SKILL.md": (
            b"---\nname: guide\ndescription: Inspect the service when unhealthy.\n---\n"
            b"Read the service status.\n"
        ),
    }


def publish(repo, name, version, *, tag=None):
    for rel, data in plugin_tree(name, version).items():
        p = repo / "plugins" / name / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    git(repo, "add", "plugins/" + name)
    git(repo, "commit", "-qm", "test plugin")
    git(repo, "tag", tag or f"{name}/v{version}")


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    publish(root, "plugin-tools", "1.0.0")
    publish(root, "alpha", "1.0.0")
    publish(root, "unlisted", "1.0.0")
    runtime = root / "runtimes/universal/runtime.yaml"
    runtime.parent.mkdir(parents=True)
    runtime.write_text(
        yaml.safe_dump(
            {
                "name": "universal",
                "version": "1.3.0",
                "image": "example.com/runtime",
                "digests": {"index": "sha256:" + "a" * 64},
                "tools": {"python": "3.12"},
            }
        )
    )
    git(root, "add", "runtimes/universal/runtime.yaml")
    git(root, "commit", "-qm", "test runtime")
    git(root, "tag", RUNTIME)
    return root


def config(tmp_path, **overrides):
    doc = {
        "createdAt": STAMP,
        "plugins": ["plugin-tools/v1.0.0", "alpha/v1.0.0"],
        "runtimes": [RUNTIME],
    }
    doc.update(overrides)
    path = tmp_path / "snapshot.yaml"
    path.write_text(yaml.safe_dump(doc))
    return path


def members(path):
    with tarfile.open(path, "r:") as tf:
        return {m.name: tf.extractfile(m).read() for m in tf}


def test_determinism_allowlist_and_sync_archive_identity(repo, tmp_path):
    cfg = config(tmp_path)
    a, b = tmp_path / "a", tmp_path / "b"
    first = build_snapshot(cfg, a, repo=repo, release="v1")
    second = build_snapshot(cfg, b, repo=repo, release="v1")
    assert first == second
    assert (a / "snapshot.tar").read_bytes() == (b / "snapshot.tar").read_bytes()
    assert (
        first["sha256"] == "sha256:" + hashlib.sha256((a / "snapshot.tar").read_bytes()).hexdigest()
    )
    assert [p["name"] for p in first["plugins"]] == ["alpha", "plugin-tools"]
    assert first["release"] == "v1"
    prepared = prepare({p: FileEntry(v) for p, v in plugin_tree("alpha", "1.0.0").items()})
    alpha = first["plugins"][0]
    assert alpha["sha256"] == prepared.sha256_ref
    assert alpha["tag"] == "alpha/v1.0.0"
    assert alpha["commit"] == git(repo, "rev-parse", "alpha/v1.0.0^{commit}")
    contents = members(a / "snapshot.tar")
    assert contents[f"blobs/sha256/{prepared.sha256}"] == prepared.archive
    assert json.loads(contents["runtimes.json"])["items"][0]["version"] == "1.3.0"
    with tarfile.open(a / "snapshot.tar", "r:") as tf:
        assert tf.getnames()[0] == "snapshot.json"
        assert all(m.uid == m.gid == m.mtime == 0 for m in tf)


@pytest.mark.parametrize(
    "overrides",
    [
        {"plugins": []},
        {"plugins": ["alpha/v1.0.0"]},
        {"plugins": ["all", "plugin-tools/v1.0.0"]},
        {"plugins": ["plugin-tools/v1.0.0", "plugin-tools/v1.0.0"]},
        {"plugins": ["plugin-tools/v1.0.0", "alpha/v1.0"]},
        {"runtimes": []},
        {"runtimes": ["all"]},
        {"createdAt": "yesterday"},
        {"createdAt": "2026-12-11"},
        {"unknown": True},
    ],
)
def test_bad_config_removes_stale_outputs(repo, tmp_path, overrides):
    out = tmp_path / "out"
    out.mkdir()
    for name in ("snapshot.tar", "snapshot-manifest.json"):
        (out / name).write_text("old success")
    with pytest.raises(BuildError):
        build_snapshot(config(tmp_path, **overrides), out, repo=repo)
    assert not (out / "snapshot.tar").exists()
    assert not (out / "snapshot-manifest.json").exists()


def test_missing_tag_fails_without_output(repo, tmp_path):
    cfg = config(tmp_path, plugins=["plugin-tools/v1.0.0", "alpha/v9.0.0"])
    with pytest.raises(BuildError, match="no such tag"):
        build_snapshot(cfg, tmp_path / "out", repo=repo)
    assert not (tmp_path / "out/snapshot.tar").exists()


def test_invalid_listed_plugin_fails_instead_of_silently_excluding(repo, tmp_path):
    publish(repo, "alpha", "9.9.9", tag="alpha/v2.0.0")
    cfg = config(tmp_path, plugins=["plugin-tools/v1.0.0", "alpha/v2.0.0"])
    with pytest.raises(BuildError, match="rejected"):
        build_snapshot(cfg, tmp_path / "out", repo=repo)


def test_invalid_runtime_fails(repo, tmp_path):
    runtime = repo / "runtimes/universal/runtime.yaml"
    runtime.write_text(runtime.read_text().replace("a" * 64, "0" * 64))
    git(repo, "add", "runtimes/universal/runtime.yaml")
    git(repo, "commit", "-qm", "invalid runtime")
    git(repo, "tag", "-f", RUNTIME)
    with pytest.raises(BuildError, match="placeholder"):
        build_snapshot(config(tmp_path), tmp_path / "out", repo=repo)


def test_image_digest_recorded_and_cli(repo, tmp_path):
    cfg = config(tmp_path)
    image = "example.com/platform/plugin-snapshot@sha256:" + "b" * 64
    out = tmp_path / "out"
    assert (
        main(
            [
                "--config",
                str(cfg),
                "--repo",
                str(repo),
                "--output-dir",
                str(out),
                "--release",
                "v1",
                "--image",
                image,
            ]
        )
        == 0
    )
    manifest = json.loads((out / "snapshot-manifest.json").read_bytes())
    assert manifest["image"] == image
    assert manifest["imageDigest"] == "sha256:" + "b" * 64


@pytest.mark.parametrize(
    "image",
    [
        "example.com/image:v1",
        "https://example.com/image@sha256:" + "b" * 64,
        "example.com/image@sha256:" + "0" * 64,
    ],
)
def test_image_requires_real_digest(repo, tmp_path, image):
    with pytest.raises(BuildError, match="image"):
        build_snapshot(config(tmp_path), tmp_path / "out", repo=repo, image=image)


def test_reviewed_runtime_file_is_explicit_and_validated(repo, tmp_path):
    runtime_path = tmp_path / "snapshot-runtimes.yaml"
    runtime_path.write_text(
        yaml.safe_dump(
            [
                {
                    "name": "universal",
                    "version": "1.3.0",
                    "image": "example.com/pinned-runtime",
                    "digests": {"index": "sha256:" + "c" * 64},
                    "tools": {"python": "3.12"},
                }
            ]
        )
    )
    cfg = config(tmp_path, runtimes=runtime_path.name)
    manifest = build_snapshot(cfg, tmp_path / "out", repo=repo)
    assert [(r["name"], r["version"]) for r in manifest["runtimes"]] == [("universal", "1.3.0")]
    assert manifest["runtimes"][0]["digests"] == {"index": "sha256:" + "c" * 64}
    runtime_path.write_text(runtime_path.read_text().replace("c" * 64, "0" * 64))
    with pytest.raises(BuildError, match="placeholder"):
        build_snapshot(cfg, tmp_path / "out", repo=repo)
    assert not (tmp_path / "out/snapshot.tar").exists()


@pytest.mark.parametrize("runtimes", ["/etc/runtime.yaml", "../runtime.yaml", "", "."])
def test_runtime_file_must_be_relative_inside_config_directory(repo, tmp_path, runtimes):
    with pytest.raises(BuildError):
        build_snapshot(config(tmp_path, runtimes=runtimes), tmp_path / "out", repo=repo)


def publish_runtime(repo, version):
    runtime = repo / "runtimes/universal/runtime.yaml"
    doc = yaml.safe_load(runtime.read_text())
    runtime.write_text(yaml.safe_dump({**doc, "version": version}))
    git(repo, "add", "runtimes/universal/runtime.yaml")
    git(repo, "commit", "-qm", f"runtime {version}")
    git(repo, "tag", f"runtimes/universal/v{version}")


def test_runtime_older_than_the_newest_release_fails(repo, tmp_path):
    publish_runtime(repo, "1.4.0")
    with pytest.raises(
        BuildError, match=r"universal 1.3.0 is not the newest released universal runtime \(1.4.0\)"
    ):
        build_snapshot(config(tmp_path), tmp_path / "out", repo=repo)
    assert not (tmp_path / "out/snapshot.tar").exists()
    manifest = build_snapshot(
        config(tmp_path, runtimes=["runtimes/universal/v1.4.0"]), tmp_path / "out", repo=repo
    )
    assert [r["version"] for r in manifest["runtimes"]] == ["1.4.0"]


def test_prereleases_and_other_majors_do_not_count_as_newer(repo, tmp_path):
    publish_runtime(repo, "1.4.0-rc.1")
    publish_runtime(repo, "2.0.0")
    manifest = build_snapshot(config(tmp_path), tmp_path / "out", repo=repo)
    assert [r["version"] for r in manifest["runtimes"]] == ["1.3.0"]


def test_runtime_below_the_platform_floor_fails():
    # universal 1.2.0's lease schema refuses authPlan.materialize (RW-1668).
    with pytest.raises(BuildError, match="universal 1.2.0 is older than 1.3.0"):
        check_runtime_versions([("universal", "1.2.0")], {("universal", 1): "1.2.0"})
    with pytest.raises(BuildError, match="no universal runtime is listed"):
        check_runtime_versions([("other", "1.0.0")], {})
    check_runtime_versions([("universal", "1.3.0")], {("universal", 1): "1.3.0"})


def test_floor_applies_to_a_reviewed_runtime_file(repo, tmp_path):
    runtime_path = tmp_path / "snapshot-runtimes.yaml"
    runtime_path.write_text(
        yaml.safe_dump(
            [
                {
                    "name": "universal",
                    "version": "1.2.0",
                    "image": "example.com/pinned-runtime",
                    "digests": {"index": "sha256:" + "c" * 64},
                    "tools": {"python": "3.12"},
                }
            ]
        )
    )
    with pytest.raises(BuildError, match="older than 1.3.0"):
        build_snapshot(config(tmp_path, runtimes=runtime_path.name), tmp_path / "out", repo=repo)


def test_repository_snapshot_runtimes_meet_the_floor_and_newest_release():
    # The checked-in allowlist itself: a fresh install gets exactly these runtimes.
    from build_snapshot import _listed_runtimes, _released_runtimes, read_config

    cfg = ROOT / "snapshot.yaml"
    check_runtime_versions(_listed_runtimes(read_config(cfg), cfg), _released_runtimes(ROOT))
