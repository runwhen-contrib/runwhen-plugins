"""Build a release snapshot from the explicit snapshot.yaml tag allowlist.

The exporter is plugin-tools' own CLI, so every plugin archive is prepared with
exactly the validation, compilation and archive rules used by git sync.
"""

import argparse
import importlib
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
from datetime import datetime
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "plugins/plugin-tools/skills/plugin-tools/lib"
sys.path.insert(0, str(LIB))

from plugin_tools import cli
from plugin_tools.gitrun import GitRunner, RunDir
from plugin_tools.gitsource import GitSource, SourceSpec
from plugin_tools.runtimes import (
    IMAGE_REFERENCE,
    PLACEHOLDER_DIGEST,
    parse_runtime_yaml,
)
from plugin_tools.semver import compare_versions, parse_semver
from plugin_tools.snapshot import export_snapshot

_NAME = r"[a-z][a-z0-9-]{0,62}"
_PLUGIN_TAG = re.compile(rf"({_NAME})/v(.+)")
_RUNTIME_TAG = re.compile(rf"runtimes/({_NAME})/v(.+)")
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")

# The oldest runtime of each name the platform release this snapshot serves can run.
# papi writes leases whose authPlan carries `materialize`; universal 1.2.0's lease
# schema refuses that, so every task fails inside the runtime (RW-1668). Keep this in
# step with papi's MIN_UNIVERSAL_RUNTIME_VERSION (papi/registry/runtimes.py).
MIN_RUNTIME_VERSIONS = {"universal": "1.3.0"}


class BuildError(Exception):
    """An invalid allowlist or unsuccessful snapshot build."""


class _UniqueLoader(yaml.SafeLoader):
    pass


def _mapping(loader, node):
    result = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node)
        if not isinstance(key, str) or key in result:
            raise BuildError("snapshot.yaml keys must be unique strings")
        result[key] = loader.construct_object(value_node)
    return result


_UniqueLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _mapping)


def _tags(value, pattern, field):
    if not isinstance(value, list) or not value:
        raise BuildError(f"{field} must be a nonempty explicit tag list")
    seen = set()
    for tag in value:
        match = pattern.fullmatch(tag) if isinstance(tag, str) else None
        if not match:
            raise BuildError(f"{field} must contain only full version tags")
        try:
            parse_semver(match[2])
        except ValueError as exc:
            raise BuildError(f"{field}: {exc}") from exc
        if tag in seen:
            raise BuildError(f"{field} contains a duplicate tag: {tag}")
        seen.add(tag)
    return value


def read_config(path):
    try:
        doc = yaml.load(Path(path).read_text(), Loader=_UniqueLoader)
    except (OSError, yaml.YAMLError) as exc:
        raise BuildError(f"cannot read snapshot.yaml: {exc}") from exc
    if not isinstance(doc, dict) or set(doc) != {"plugins", "runtimes", "createdAt"}:
        raise BuildError("snapshot.yaml must contain exactly plugins, runtimes and createdAt")
    plugins = _tags(doc["plugins"], _PLUGIN_TAG, "plugins")
    if isinstance(doc["runtimes"], str):
        relative = Path(doc["runtimes"])
        base = Path(path).resolve().parent
        runtime_path = (base / relative).resolve()
        if not doc["runtimes"] or relative.is_absolute() or not runtime_path.is_relative_to(base):
            raise BuildError("runtimes file must be relative and inside the config directory")
        if not runtime_path.is_file():
            raise BuildError("runtimes file is missing or not a regular file")
    else:
        _tags(doc["runtimes"], _RUNTIME_TAG, "runtimes")
    if not any(tag.startswith("plugin-tools/v") for tag in plugins):
        raise BuildError("plugin-tools must be listed in every snapshot")
    stamp = doc["createdAt"]
    try:
        parsed = datetime.fromisoformat(stamp) if isinstance(stamp, str) else None
    except ValueError:
        parsed = None
    if parsed is None or parsed.tzinfo is None:
        raise BuildError("createdAt must be an ISO-8601 timestamp with a timezone")
    return doc


def _image_digest(image):
    if image is None:
        return None
    repository, sep, digest = image.partition("@")
    if (
        not sep
        or not IMAGE_REFERENCE.fullmatch(repository)
        or not _DIGEST.fullmatch(digest)
        or digest == PLACEHOLDER_DIGEST
    ):
        raise BuildError("image must be a repository@sha256:<digest> reference")
    return digest


def _release_manifest(path, sha, image):
    with tarfile.open(path, "r:") as tf:
        snapshot = json.load(tf.extractfile("snapshot.json"))
        plugins = []
        for plugin in snapshot["plugins"]:
            index = json.load(tf.extractfile(f"index/{plugin['name']}/{plugin['version']}.json"))
            plugins.append(
                {
                    **plugin,
                    "sha256": index["archive"]["sha256"],
                    "tag": index["source"]["tag"],
                    "commit": index["source"]["commit"],
                }
            )
        runtimes = json.load(tf.extractfile("runtimes.json"))["items"]
    manifest = {
        "release": snapshot["release"],
        "sha256": "sha256:" + sha,
        "plugins": plugins,
        "runtimes": runtimes,
    }
    if image is not None:
        manifest.update(image=image, imageDigest=_image_digest(image))
    return manifest


def _verify_papi(path, sha, backend):
    backend = Path(backend).resolve()
    if not (backend / "papi/plugins/snapshot_import.py").is_file():
        raise BuildError("--verify-papi must point to backend-services-v2")
    sys.path.insert(0, str(backend))
    module = importlib.import_module("papi.plugins.snapshot_import")
    module.load_snapshot(path, sha)


def _runtime_file(path):
    raw = yaml.load(path.read_text(), Loader=_UniqueLoader)
    if not isinstance(raw, list) or not raw:
        raise BuildError("runtimes file must contain a nonempty list of runtime specs")
    specs = []
    seen = set()
    for item in raw:
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("name"), str)
            or not isinstance(item.get("version"), str)
        ):
            raise BuildError("each runtime must declare name and version")
        spec = parse_runtime_yaml(yaml.safe_dump(item).encode(), item["name"], item["version"])
        if (spec.name, spec.major) in seen:
            raise BuildError("runtimes file must list only one version per runtime major")
        seen.add((spec.name, spec.major))
        specs.append(spec)
    return specs


def _export(args, config):
    doc = read_config(config)
    if not isinstance(doc["runtimes"], str):
        return cli.export(args)
    runtimes = _runtime_file(Path(config).resolve().parent / doc["runtimes"])
    spec = SourceSpec.parse(
        {
            "id": args.source_id,
            "url": args.repo_url,
            "tagPattern": args.tag_pattern,
            "path": args.path,
        }
    )
    with RunDir() as run_dir:
        git = GitSource(spec, GitRunner(run_dir, gitdir=cli._git_dir(args.repo), url=spec.url))
        plugins, runtime_tags = cli.select_tags(git, args.tags)
        versions, _, rejected = cli._build(git, spec, plugins, runtime_tags)
        if rejected:
            raise BuildError(
                "listed tags were rejected:\n"
                + "\n".join(f"{tag}: {code}: {detail}" for tag, code, detail in rejected)
            )
        with Path(args.output).open("wb") as output:
            return export_snapshot(
                output,
                versions,
                runtimes,
                release=args.release,
                now=cli._parse_created_at(args.created_at),
            )


def _listed_runtimes(doc, config):
    """(name, version) of every runtime a snapshot carries."""
    if isinstance(doc["runtimes"], str):
        specs = _runtime_file(Path(config).resolve().parent / doc["runtimes"])
        return [(spec.name, spec.version) for spec in specs]
    return [tuple(_RUNTIME_TAG.fullmatch(tag).groups()) for tag in doc["runtimes"]]


def _released_runtimes(repo):
    """{(name, major): newest released version} from the repository's runtime tags."""
    try:
        out = subprocess.run(
            ["git", "tag", "--list", "runtimes/*"],
            cwd=repo,
            check=True,
            capture_output=True,
            text=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError) as exc:
        raise BuildError(f"cannot list runtime tags: {exc}") from exc
    newest = {}
    for tag in out.split():
        match = _RUNTIME_TAG.fullmatch(tag)
        if not match:
            continue
        name, version = match.groups()
        try:
            major, _, _, prerelease = parse_semver(version)
        except ValueError:
            continue
        if prerelease is not None:
            continue
        key = (name, major)
        if key not in newest or compare_versions(version, newest[key]) > 0:
            newest[key] = version
    return newest


def check_runtime_versions(listed, released, minimums=MIN_RUNTIME_VERSIONS):
    """Refuse a snapshot whose runtime is older than the platform's floor or the newest release.

    A fresh install that takes its plugins from a snapshot gets exactly these runtimes,
    so an old one here is a platform on which every task fails. `released` is
    {(name, major): newest released version}; a runtime must be the newest release of
    its major, so a new runtime tag is a snapshot change, not something to forget.
    """
    problems = []
    names = {name for name, _ in listed}
    for name, version in listed:
        floor = minimums.get(name)
        if floor is not None and compare_versions(version, floor) < 0:
            problems.append(
                f"{name} {version} is older than {floor}, the oldest the platform can run"
            )
        newest = released.get((name, parse_semver(version)[0]))
        if newest is not None and compare_versions(version, newest) < 0:
            problems.append(
                f"{name} {version} is not the newest released {name} runtime ({newest})"
            )
    for name, floor in minimums.items():
        if name not in names:
            problems.append(f"no {name} runtime is listed; the platform needs {name} >= {floor}")
    if problems:
        raise BuildError("snapshot runtimes are too old:\n" + "\n".join(problems))


def build_snapshot(config, output_dir, *, repo=ROOT, release=None, image=None, verify_papi=None):
    """Build both output files, refusing the whole allowlist if any listed tag fails.

    Remove prior outputs before validation, and publish files only after export and
    optional consumer verification succeed. An unsuccessful build cannot leave an
    old success manifest next to an absent or unrelated tar.
    """
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    for name in ("snapshot.tar", "snapshot-manifest.json"):
        (out / name).unlink(missing_ok=True)
    try:
        doc = read_config(config)
        check_runtime_versions(_listed_runtimes(doc, config), _released_runtimes(repo))
        _image_digest(image)
        with tempfile.TemporaryDirectory(prefix=".snapshot-", dir=out) as temporary:
            staging = Path(temporary)
            tar = staging / "snapshot.tar"
            argv = [
                "snapshot",
                "export",
                "--repo",
                str(repo),
                "--tags",
                ",".join(
                    [
                        *doc["plugins"],
                        *(doc["runtimes"] if isinstance(doc["runtimes"], list) else []),
                    ]
                ),
                "--created-at",
                doc["createdAt"],
                "-o",
                str(tar),
            ]
            if release is not None:
                argv.extend(["--release", release])
            sha = _export(cli._parser().parse_args(argv), config)
            if verify_papi is not None:
                _verify_papi(tar, "sha256:" + sha, verify_papi)
            manifest = _release_manifest(tar, sha, image)
            manifest_path = staging / "snapshot-manifest.json"
            manifest_path.write_text(json.dumps(manifest, sort_keys=True, indent=2) + "\n")
            # NamedTemporaryFile is 0600; the chart's nonroot copy initContainer
            # must be able to read the image's snapshot tar.
            tar.chmod(0o644)
            os.replace(tar, out / tar.name)
            os.replace(manifest_path, out / manifest_path.name)
            return manifest
    except BaseException as exc:
        for name in ("snapshot.tar", "snapshot-manifest.json"):
            (out / name).unlink(missing_ok=True)
        if isinstance(exc, (BuildError, KeyboardInterrupt, SystemExit)):
            raise
        raise BuildError(str(exc)) from exc


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=ROOT / "snapshot.yaml")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--repo", type=Path, default=ROOT)
    parser.add_argument("--release")
    parser.add_argument("--image", help="published image repository@sha256:<digest>")
    parser.add_argument(
        "--verify-papi", type=Path, help="pinned consumer backend-services-v2 directory"
    )
    args = parser.parse_args(argv)
    try:
        manifest = build_snapshot(
            args.config,
            args.output_dir,
            repo=args.repo,
            release=args.release,
            image=args.image,
            verify_papi=args.verify_papi,
        )
    except BuildError as exc:
        print(f"snapshot build failed: {exc}", file=sys.stderr)
        return 1
    print(f"{manifest['sha256']}  {args.output_dir / 'snapshot.tar'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
