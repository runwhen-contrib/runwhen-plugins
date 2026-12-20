# Changelog

## 0.4.0

- Breaking: credential references come from a Kubernetes Secret or the RunWhen store (`accepts: [k8s-secret,
  runwhen-store]`); Vault and file references are no longer accepted. papi binds each plugin field to its own
  reference, so a tag cut before this change fails the SDK that per-field references need.

## 0.3.0

- Plugin format v2 (D158 D159 D160 D162): the connector, discovery and platform tasks move out of
  `integration/` and the `*-base` skills into `connectors/`, `discovery/` folders; each item carries its own `lib/`. **Breaking:** task refs
  change (`azure-base/discover` is `discovery-azure/discover`), and the connection is the resource root: resource paths are `azure/connections/<connection>/...`, the
  root type `subscription` and the `root.canonicalKey` outputs are gone.
- Both auth methods export the `subscriptionId` input as AZURE_SUBSCRIPTION_ID (non-secret), the
  subscription of a task whose target has no `subscription` field. Script auth on a v2 connector
  needs a runtime whose SDK is 0.8 or later.
