# Changelog

## 2.0.0

- Plugin format v2 (D158 D159 D160): `integration/` becomes `connectors/git/`. **Breaking:** the root type
  `repository` is gone (the connection is the root, D160). `sync` and `validate-upload` stay in
  `skills/plugin-tools`; there is no discovery.
