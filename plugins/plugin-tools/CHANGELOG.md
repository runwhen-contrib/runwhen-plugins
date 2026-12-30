# Changelog

## 2.3.2

- Token git syncs can authenticate. `GIT_ASKPASS` was the command line
  `<python> -I <path>/askpass.py`, but git execs `GIT_ASKPASS` as a single program path, not through
  a shell, so every sync through a connection with a credential failed with `cannot exec
  '<python> -I .../askpass.py': No such file or directory` and then `could not read Username`
  (sdlc, 2026-12-30, RW-1725). Public syncs never call askpass, so they were unaffected. Each run now
  writes a two-line executable wrapper into its private run directory (mode 0700, removed with it)
  and points `GIT_ASKPASS` at that file.

## 2.3.1

- The git connector's `token` auth method reads the credential fields under the names the platform
  gives them. papi requires a token connection's credential reference to name the credential type's
  variables camel-cased (`gitToken`, `gitUsername`, `gitAuthMethod`), whether a field comes from a
  Kubernetes Secret or papi's store, and the runner materializes each field as a file of that name.
  The auth script accepted only `token`, `GIT_TOKEN` or `value`, so every sync through a token
  connection made with the v4 org connections API failed with `invalid_input: the credential
  reference must hold exactly one of the keys ...`. The script now also accepts `gitToken`, and takes
  the user name from the reference's `gitUsername` (or `GIT_USERNAME`) when the connection has no
  `username` input.

## 2.3.0

- No change to the sync or validate-upload tasks. This release moves the SDK that gates the release
  (validate, replay, compile) from the reviewed credential-free commit to runwhen-capability main
  (`40ca1aba26184ac068c7169a72f94c648435e4af`), so the plugin is checked against the schema it is
  expected to sync: subjects, conversation v2 and per-field credential references.
- Sync validates and compiles each source tag with the SDK installed in the task runtime
  (`universal@1`), not with the SDK that released this plugin. A registry that must accept plugins
  declaring `subjects` (servicenow 2.x, zabbix, bigpanda, splunk 0.2.x and aws 0.4.x) needs a
  universal runtime image built on that SDK commit or a later one; plugin-tools 2.2.0 or 2.3.0 on
  an older runtime rejects them with `E_SCHEMA: 'subjects' is not a key of this file`.

## 2.2.0

- Add the git connector’s public auth method: the same sync task reads public repositories without
  a token. Explicit public access ignores ambient tokens, credential helpers, askpass and global or
  system git configuration. Missing repositories and repositories requiring sign-in give an actionable
  error directing the admin to a token connection.
- The public method requires SDK support for the explicit `none` credential reference in both the
  platform and the task runtime; update the universal runtime SDK before using it.

## 2.1.0

- Accept platform source UUIDs that begin with a digit in both the sync task schema and git-source
  parser; plugin-name rules stay unchanged.

- Sync accepts real registered dependency definitions and resolves direct `requires` ranges before
  SDK validation/compilation. Agent templates can subscribe to genuine events from required plugins.
- Dependency inputs are bounded to 256 documents / 16 MiB; missing compatible versions reject the
  source tag with an actionable error. Sync dependency sources before their consumers.
- Requires the cross-plugin template SDK commit `ca4b7bf91d4b5497640efca50076fc2923afed54` (or its
  merged equivalent) in `universal@1`; a package version string alone does not establish compatibility.

## 2.0.0

- Plugin format v2 (D158 D159 D160): `integration/` becomes `connectors/git/`. **Breaking:** the root type
  `repository` is gone (the connection is the root, D160). `sync` and `validate-upload` stay in
  `skills/plugin-tools`; there is no discovery.
