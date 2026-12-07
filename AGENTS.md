# Working in runwhen-plugins

Plugins use the v2 layout: `connectors/`, `discovery/`, `events/`, `skills/`, and
`templates/agents/`. Each item owns its code; do not import across kind folders.
Read `CONTRIBUTING.md` and `RELEASING.md` before changing content.

Use Python 3.12 and the real `runwhen-capability` SDK at the immutable `SDK_REF`
in `.github/workflows/plugins.yml`. Never substitute an SDK stub. No Docker is
needed for recorded fixture replay or unit tests. Use synthetic public fixtures.

From the repository root, for a changed plugin:

```
python -m pytest plugins/<plugin>/tests/unit -q
rwtask validate plugins/<plugin>
rwtask compile plugins/<plugin> --out <output-directory>
python ci/papi_register_check.py <output-directory>/<compiled-file>.compiled.json
rwtask test <unit> --plugin-dir plugins/<plugin>
```

Replay every changed unit and existing affected units. Event unit names are
`event-<folder>`, connectors `connector-<folder>`, discovery `discovery-<folder>`,
and skills their folder name. CI discovers these automatically.

Use `ctx.now()` for a reproducible run clock. Keep credentials in materialized
environment variables rather than argv or fixtures. Preserve D64 error codes,
bounded reads and typed outputs. New tasks/types or permissions require a minor
plugin version bump and a CHANGELOG entry. Public PRs target `main`; the
maintainer owns merging and releases. Never use `git stash` in shared worktrees.
