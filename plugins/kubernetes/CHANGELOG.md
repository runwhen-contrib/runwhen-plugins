# Changelog

## 0.7.2

- Connector: the `in-cluster` auth method's setup gains its placement step (`identity`, a `secret`
  step of content `kubeconfig`). papi records a connection's credential only in a `secret` step, so
  without it an in-cluster connection could never verify (`E_INPUT_MISSING`, "no credential has
  been placed yet"). The step offers the one placement the method accepts: the runner's ServiceAccount.

## 0.7.0

- Plugin format v2 (D158 D159 D160 D162): the connector, discovery and platform tasks move out of
  `integration/` and the `*-base` skills into `connectors/`, `discovery/` folders; each item carries its own `lib/`. **Breaking:** task refs
  change (`k8s-base/check-permissions` is `connector-kubernetes/check-permissions`, `k8s-base/discover` is `discovery-kubernetes/discover`; `k8s-base/kubectl` stays and is the `explore: true` task), and the connection is the resource root: resource paths are `kubernetes/connections/<connection>/...`, the
  root type `cluster` and the `root.canonicalKey` outputs are gone.
- `kubectl` is `explore: true`: the agent's read-only fallback.
