# Release plugin snapshots

`snapshot.yaml` is the reviewed allowlist for a release snapshot. Only its exact
plugin tags are included, and `plugin-tools` is required. Missing tags and invalid
plugins fail the entire build; the builder never includes other tags implicitly or
drops a rejected plugin. `createdAt` fixes the snapshot timestamp so the same
allowlist, runtime definitions, source commits, release label and SDK produce the
same tar SHA. `runtimes` lists released runtime tags (`runtimes/universal/vX.Y.Z`),
whose `runtime.yaml` pins the published image digests; it may instead name a reviewed
runtimes file such as `ci/snapshot-runtimes.yaml`. Placeholder digests are refused.

A fresh install that takes its plugins from the snapshot gets exactly these runtimes,
so the builder refuses a runtime that is older than the platform can run or older than
the newest released runtime of its name and major. The floor is `MIN_RUNTIME_VERSIONS`
in `ci/build_snapshot.py` (universal 1.3.0: papi's leases carry `authPlan.materialize`,
which 1.2.0's lease schema refuses, RW-1668) and matches papi's
`MIN_UNIVERSAL_RUNTIME_VERSION` (`backend-services-v2/papi/registry/runtimes.py`). Raise both together. Tagging a new runtime therefore
fails the next snapshot build until `snapshot.yaml` names it.

The snapshot workflow pins SDK `373da830afb85e8635780706ccce7a4fe5e1535a`,
matching its papi consumer (per-field credential references, subjects, conversation v2, subscription concurrency and the
connectionless agent templates in `core`). Plugin tags that predate per-field credential
references (vault, papi or file stores) fail this SDK, so an allowlist can only name tags cut
from the per-field format. This snapshot pin is independent of the mutable `SDK_REF` repository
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
if `PLUGIN_SNAPSHOT_PAPI_READ_TOKEN` is set, the workflow verifies the prebuilt tar
with the real pinned papi `load_snapshot` function in a separate environment using
papi's locked SDK and dependencies. It then publishes
`us-docker.pkg.dev/runwhen-nonprod-shared/private-platform-images/plugin-snapshot:vN`
and attaches `snapshot-manifest.json` to the GitHub release. That manifest records
the immutable image digest, tar SHA and plugin versions. Existing image tags,
release tags and release assets are never replaced; use a new version to retry a
partially published release. No snapshot publish step runs on pull requests.

Repository setup required for the trusted publish job:

- `PLUGIN_SNAPSHOT_PAPI_READ_TOKEN` (optional): a read-only credential for the
  private `project-468/468-platform` checkout. Without it the job warns and skips
  the pre-publication consumer check; papi still runs the same checks before it
  imports a snapshot. The public repository's `GITHUB_TOKEN`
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
