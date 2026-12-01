# Changelog

## 0.3.0

- Plugin format v2 (D158 D159 D160 D162): the connector, discovery and platform tasks move out of
  `integration/` and the `*-base` skills into `connectors/`, `discovery/` folders; each item carries its own `lib/`. **Breaking:** task refs
  change (`gcp-base/discover` is `discovery-gcp/discover`), and the connection is the resource root: resource paths are `gcp/connections/<connection>/...`, the
  root type `project` and the `root.canonicalKey` outputs are gone.
