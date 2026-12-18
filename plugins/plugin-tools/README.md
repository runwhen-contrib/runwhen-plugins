# plugin-tools

Registry tooling run by the platform on the platform runner (org-scope runs, `universal@1`).

## Dependency compilation

The platform supplies `dependencies` to `sync`: genuine compiled documents from available registry
versions visible to the source. The compiler indexes each document by its checked identity, selects
the highest version satisfying each direct plugin `requires` range (excluding `platform`), checks
each selected document with the SDK and passes its connector/event definitions through SDK
validation and compilation. An undeclared event owner,
unknown event or wrong connection-slot connector still fails SDK validation.

Sync dependency sources before the dependent source. Missing compatible definitions reject that tag;
there is no fallback event definition or validation bypass. The input accepts at most 256 documents
and 16 MiB of compact UTF-8 JSON, rejects conflicting definitions for one identity, and fails oversized
inputs without truncating. No additional credentials or external fetches are introduced.

Deploy with the cross-plugin-template SDK commit `ca4b7bf91d4b5497640efca50076fc2923afed54` (or
its merged equivalent) in `universal@1`. Register `plugin-tools@2.1.0` before deploying the papi
producer of the optional `dependencies` input, because org-run inputs use the registered task schema.

## Public git access

A source still requires a git connection. Choose the connector's `public` auth method with the
explicit `{kind: none}` credential reference for a public repository; it produces `git/https-token`
without a token and uses the same `sync` task as the token method. A public connection is shared
across public sources and has no access check: an unreadable repository fails that source's sync.

The public auth script marks the task environment explicitly so ambient `GIT_TOKEN` values are
ignored. Git runs with a private home, no global/system configuration, no credential helper or
askpass, no inherited git configuration variables, and no prompt. A missing repository or one
requiring sign-in asks for a token connection. Token connections keep using their materialized token.

Public access requires SDK support for the explicit `none` reference in the platform and task
runtime. The currently pinned universal runtime SDK does not yet support that reference; update
the runtime SDK before using the public auth method.

## SDK and runtime

`sync` and `validate-upload` validate and compile with the SDK installed in the task runtime
(`universal@1`). The plugin's own release is gated separately, by the SDK pinned for its tag in the
release workflow. A plugin that declares subjects, conversation v2 or per-field credential
references is accepted only when the universal runtime registered with the platform was built on
an SDK that knows them (runwhen-capability `40ca1aba26184ac068c7169a72f94c648435e4af` or later);
older runtimes reject it with `E_SCHEMA`. Update the runtime, not this plugin, to change what sync
accepts.

## Tasks

The source `id` accepts lower-case letters, digits and hyphens, beginning with a letter or digit
(up to 63 characters), including the platform's UUID source IDs. Plugin names still begin with a letter.

- `sync` (runnable): lists a git source's tags, validates and compiles each new plugin version
  with the SDK, builds its deterministic archive and returns a manifest.
  - Credential: `git/https-token` only, produced by either `public` or `token` auth. `git/github-app` is defined in the connector but unused
    (a task cannot accept either of two credential types).
  - `maxVersions` is at most 20 (a larger value is clamped): there are 20 archive slots.
- `validate-upload` (**NOT RUNNABLE YET**): the upload's bytes are only reachable through the
  runner relay, which a task script cannot use, so the task fails with a `dependency` error. The
  validate/build code (`plugin_tools.upload.run_validate`) is kept and tested with bytes fed directly.

## Where things land in the run result

The run result is the SDK result envelope (`result-envelope`), whose `outputs` map holds:

- `outputs.manifest`: the sync manifest, schema `plugins.runwhen.com/sync-result/v1`
  (`skills/plugin-tools/schemas/sync-result.v1.json`), at most 1 MiB. Each `versions[]` entry has
  `archive: {sha256, size, files}` and `artifact: "archiveK"`.
- `outputs.archive1` .. `outputs.archive20`: `{artifact: "art_…", contentType: "application/x-tar",
  size}` for each slot written, in order; unused slots are absent. The bytes of
  `versions[i].artifact` are that artifact; their sha256 is `versions[i].archive.sha256`.

Archives travel as declared artifact outputs because a V13 script has no relay: the host uploads
`$RW_OUT/<name>` after the script exits (SDK `plugin/run.py` `_collect_artifacts`,
`plugin/lease.py` `relay_uploader`).

## Snapshot export

`PYTHONPATH=skills/plugin-tools/lib python -m plugin_tools.cli snapshot export --tags all -o snapshot.tar`
