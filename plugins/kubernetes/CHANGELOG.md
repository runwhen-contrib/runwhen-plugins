# Changelog

## 0.7.4

- Use connector/connection terminology in plugin content. No permission changes.

## 0.7.3

- Give the in-cluster auth method an explicit credential placement step before verification,
  so the runner's ServiceAccount identity is recorded and the connection can verify instead of
  failing with `E_INPUT_MISSING` ("no credential has been placed yet"). No permission changes.

## 0.7.2

- Page CRD discovery through the Kubernetes API and hash each page before loading the next,
  keeping schema-heavy inventories within executor memory limits. A failed, truncated or
  timed-out page never marks its partition complete. No permission changes.

## 0.7.0

- Plugin format v2 (D158 D159 D160 D162): the connector, discovery and platform tasks move out of
  `integration/` and the `*-base` skills into `connectors/`, `discovery/` folders; each item carries its own `lib/`. **Breaking:** task refs
  change (`k8s-base/check-permissions` is `connector-kubernetes/check-permissions`, `k8s-base/discover` is `discovery-kubernetes/discover`; `k8s-base/kubectl` stays and is the `explore: true` task), and the connection is the resource root: resource paths are `kubernetes/connections/<connection>/...`, the
  root type `cluster` and the `root.canonicalKey` outputs are gone.
- `kubectl` is `explore: true`: the agent's read-only fallback.
