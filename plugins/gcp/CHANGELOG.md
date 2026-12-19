# Changelog

## 0.4.0

- Breaking: credential references come from a Kubernetes Secret or the RunWhen store (`accepts: [k8s-secret,
  runwhen-store]`); Vault and file references are no longer accepted. papi binds each plugin field to its own
  reference, so a tag cut before this change fails the SDK that per-field references need.

## 0.3.0

- Plugin format v2 (D158 D159 D160 D162): the connector, discovery and platform tasks move out of
  `integration/` and the `*-base` skills into `connectors/`, `discovery/` folders; each item carries its own `lib/`. **Breaking:** task refs
  change (`gcp-base/discover` is `discovery-gcp/discover`), and the connection is the resource root: resource paths are `gcp/connections/<connection>/...`, the
  root type `project` and the `root.canonicalKey` outputs are gone.
- `sa-key` is a script method (`auth/sa-key.py`) instead of native passthrough: it names the
  reference's key file as CLOUDSDK_AUTH_CREDENTIAL_FILE_OVERRIDE. Its `project` input is optional: when
  absent, the key's `project_id` is used; the input wins when given. Both methods export `project` as CLOUDSDK_CORE_PROJECT
  (non-secret), the project of a task whose target has no `project` field. Script auth on a v2
  connector needs a runtime whose SDK is 0.8 or later.
