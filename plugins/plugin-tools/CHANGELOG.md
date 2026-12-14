# Changelog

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
