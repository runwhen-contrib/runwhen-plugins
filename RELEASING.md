# Releasing

Each plugin is released on its own. A release is a git tag
`<plugin>/vX.Y.Z` (or `<plugin>/vX.Y.Z-rc.N` for a release candidate) that
equals the `version` in `plugins/<plugin>/plugin.yaml` (CAP-13). A plugin has
one semver and its skills inherit it; skills carry no version of their own.

## Bump rules (D22)

| Change | Bump |
| --- | --- |
| New type, skill, task, or optional input | minor |
| Removed or renamed type, task, or required input; narrowed output schema | major |
| Script fix | patch |
| Permission increase | minor, flagged in the release notes |

Type names and parents never change after release, and task names change only
in a major (D21). A permission increase is flagged because it needs an admin
preview before it applies (D23).

## Steps

1. Set `version` in `plugins/<plugin>/plugin.yaml` and merge to `main`. Work lands on `v13/plugins`
   first and reaches `main` with the milestone PR; tags are cut from `main` only (the release
   workflow refuses a tag whose commit is not on `main`).
2. Tag the merge commit with an annotated tag:

   ```
   git tag -a <plugin>/vX.Y.Z -m "<plugin> vX.Y.Z: <summary>"
   git push origin <plugin>/vX.Y.Z
   ```

3. The `release` workflow checks the tag against `plugin.yaml`
   (`ci/release_check.py`), runs `rwtask validate` and `rwtask test`, builds the
   archive with `rwtask compile plugins/<plugin> -o dist/`, and attaches it to
   a GitHub release named after the tag. Tags with `-rc.N` are marked
   pre-release.

A tag whose plugin directory is missing, or whose version differs from
`plugin.yaml`, fails the workflow before anything is published.

The SDK the plugins are validated, replayed and compiled with is pinned in
`.github/workflows/plugins.yml` (`SDK_REF`; the repo variable `SDK_REF` overrides it). Every skill
must have recorded fixtures (`skills/<skill>/tests/<task>/*.yaml`): `rwtask test` fails a skill
without them.

## Release plugin snapshots

`snapshot.yaml` is the reviewed allowlist for a release snapshot. Only its exact
plugin tags are included, and `plugin-tools` is required. Missing tags and invalid
plugins fail the entire build; the builder never includes other tags implicitly or
drops a rejected plugin. `createdAt` fixes the snapshot timestamp so the same
allowlist, runtime definitions, source commits, release label and SDK produce the
same tar SHA. `ci/snapshot-runtimes.yaml` pins the published runtime definitions;
placeholder digests are refused.

The snapshot workflow pins SDK `44a10af4b601fb782190831b1844886c9a160e1c`,
matching its papi consumer and accepting the connectionless agent templates in
`core`. This snapshot pin is independent of the mutable `SDK_REF` repository
variable and the per-plugin workflow's default; change it by review together with
the consumer revision.

Build without Docker, from a clone with all tags and the workflow's pinned SDK:

```
python ci/build_snapshot.py --config snapshot.yaml --output-dir dist --release v1
```

The builder reuses `plugin-tools`' exact git-tree, validation, compilation and
archive code used by source sync, then its deterministic ustar exporter. Outputs
are `dist/snapshot.tar` and `dist/snapshot-manifest.json`. The tar contains the
snapshot manifest, compiled index entries, `runtimes.json` and plugin archives by
SHA. The chart imports it before a runner is available. The image includes `cp`
because the chart copies `/snapshot/snapshot.tar` to the import Job's shared
volume; the tar is readable by the Job's non-root user.

After merging the snapshot PR, push a new `snapshot/vN` tag from `main`, or run the
`snapshot` workflow on `main` with `version: vN` (`v1`, `v2`, ...). Before publishing,
the workflow verifies the prebuilt tar with the real pinned papi `load_snapshot`
function in a separate environment using papi's locked SDK and dependencies. It
then publishes
`us-docker.pkg.dev/runwhen-nonprod-shared/private-platform-images/plugin-snapshot:vN`
and attaches `snapshot-manifest.json` to the GitHub release. That manifest records
the immutable image digest, tar SHA and plugin versions. Existing image tags,
release tags and release assets are never replaced; use a new version to retry a
partially published release. No snapshot publish step runs on pull requests.

Repository setup required for the trusted publish job:

- `PLUGIN_SNAPSHOT_PAPI_READ_TOKEN`: a read-only credential for the private
  `project-468/468-platform` checkout. The public repository's `GITHUB_TOKEN`
  cannot read that repo. The immutable consumer revision is `PAPI_REF` in the
  workflow; update it by review when the platform release changes.
- `RUNWHEN_NONPROD_SHARED_WI_PROVIDER` and `RUNWHEN_NONPROD_SHARED_WI_SA`: the
  platform's Google workload identity federation settings, authorized to push to
  the nonprod `private-platform-images` registry.
- Every allowlisted plugin tag must exist upstream, and every runtime definition
  must pin a real published image digest. The first snapshot requires the
  maintainer to merge the release fixes and manually tag `core/v0.1.0`,
  `github/v0.1.1`, `linear/v0.4.1`, `servicenow/v0.3.1`, `slack/v0.1.1` and
  `kubernetes/v0.7.3` from that merge on `main`. Merging alone does not create
  plugin tags. The configured build fails closed until all listed tags exist;
  never substitute a branch or silently omit a plugin.

Before the first official release, the lane may build the same tar from its branch
with `--release v0-<shortsha>` and publish an sdlc-only image with that tag using an
authorized remote image builder. Do not start Docker locally. Once the image
digest is known, repeat the same builder invocation with
`--image <repository>@sha256:<digest>` to stamp the release manifest, and verify
that the tar SHA is unchanged. Only the supervisor merges the sdlc Flux pin; do not
remove the archive ConfigMap until the snapshot image is available and the import
preflight is free of version conflicts.
