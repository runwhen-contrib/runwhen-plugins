# Changelog

## 0.4.0

- `check-permissions` with no rules runs `SELECT 1` instead of returning an empty report without connecting.
  A check that asks no rules now proves the credential: a wrong password, host or database fails it with its
  code.
- Breaking: credential references come from a Kubernetes Secret or the RunWhen store (`accepts: [k8s-secret,
  runwhen-store]`); Vault and file references are no longer accepted. papi binds each plugin field to its own
  reference, so a tag cut before this change fails the SDK that per-field references need.

## 0.3.0

- Plugin format v2 (D158 D159 D160 D162): the connector, discovery and platform tasks move out of
  `integration/` and the `*-base` skills into `connectors/`, `discovery/` folders; each item carries its own `lib/`. **Breaking:** task refs
  change (`pg-base/check-permissions` is `connector-postgres/check-permissions`, `pg-base/discover` is `discovery-postgres/discover`), and the connection is the resource root: resource paths are `postgres/connections/<connection>/...`, the
  root type `instance` and the `root.canonicalKey` outputs are gone.
