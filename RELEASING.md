# Releasing

Each plugin is released on its own. A release is a git tag
`<plugin>/vX.Y.Z` (or `<plugin>/vX.Y.Z-rc.N` for a release candidate) that
equals the `version` in `plugins/<plugin>/plugin.yaml` (CAP-13). A plugin has
one semver and its skills inherit it; skills carry no version of their own.

For release snapshots, see [Release plugin snapshots](RELEASE-SNAPSHOTS.md).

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

## First snapshot release set

Merging a version bump does not create a tag. After this release PR merges, a
maintainer tags its merge commit on `main` (the existing release workflow runs
only when tags are pushed):

```sh
git fetch origin main
release_commit=$(git rev-parse origin/main)
git tag -a core/v0.1.0 "$release_commit" -m "core v0.1.0: first release"
git tag -a github/v0.1.1 "$release_commit" -m "github v0.1.1: current agent schema"
git tag -a linear/v0.4.1 "$release_commit" -m "linear v0.4.1: current agent schema"
git tag -a servicenow/v0.3.1 "$release_commit" -m "servicenow v0.3.1: current agent schema"
git tag -a slack/v0.1.1 "$release_commit" -m "slack v0.1.1: current agent schema"
git tag -a kubernetes/v0.7.3 "$release_commit" -m "kubernetes v0.7.3: release existing in-cluster credential fix"
git push origin core/v0.1.0
git push origin github/v0.1.1
git push origin linear/v0.4.1
git push origin servicenow/v0.3.1
git push origin slack/v0.1.1
git push origin kubernetes/v0.7.3
```

First confirm that `origin/main` contains the reviewed release PR, that the six
manifest versions still match, and that none of these tags already exists. Never
move an existing release tag. Wait for all six `release` workflow runs to succeed
before building the snapshot. Push each tag separately: GitHub suppresses push
events when more than three tags are pushed together. Core 0.1.0 and Kubernetes 0.7.3 are already authored
on `main`; this release PR preserves their content exactly.

The first snapshot release jobs pinned these six plugins to SDK
`44a10af4b601fb782190831b1844886c9a160e1c`, matching the snapshot consumer's
schema. Those release tags and their existing assets are immutable. Current PR
validation uses the connector-aware SDK pin described below.

The SDK the plugins are validated, replayed and compiled with is pinned in
`.github/workflows/plugins.yml` (`SDK_REF`, one immutable merged SDK commit for all PR jobs).
That SDK includes connector contracts and dependency-aware templates. Release jobs retain their
original immutable pins, including plugin-tools' dependency-aware SDK. Every skill
must have recorded fixtures (`skills/<skill>/tests/<task>/*.yaml`): `rwtask test` fails a skill
without them.
