# Changelog

## 0.3.0

- Plugin format v2 (D158 D159 D160 D162): the connector, discovery and platform tasks move out of
  `integration/` and the `*-base` skills into `connectors/`, `discovery/` folders; each item carries its own `lib/`. **Breaking:** task refs
  change (`pg-base/check-permissions` is `connector-postgres/check-permissions`, `pg-base/discover` is `discovery-postgres/discover`), and the connection is the resource root: resource paths are `postgres/connections/<connection>/...`, the
  root type `instance` and the `root.canonicalKey` outputs are gone.
