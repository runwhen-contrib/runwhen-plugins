# Changelog

## 0.4.0

- Credentials are bound per field: the `access-key` and `assume-role` methods declare `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY`
  (and an optional `AWS_SESSION_TOKEN`), each read from its own Kubernetes Secret field or RunWhen store entry. The retired
  `vault`, `papi` and `file` stores are no longer accepted. No permission changes.

## 0.3.0

- Plugin format v2 (D158 D159 D160 D162): the connector, discovery and platform tasks move out of
  `integration/` and the `*-base` skills into `connectors/`, `discovery/` folders; each item carries its own `lib/`. **Breaking:** task refs
  change (`aws-base/discover` is `discovery-aws/discover`), and the connection is the resource root: resource paths are `aws/connections/<connection>/...`, the
  root type `account` and the `root.canonicalKey` outputs are gone.
- A lambda task whose target has no `account` field takes the account from
  `sts get-caller-identity`. discover no longer compares a target account id with the credential's
  account (the target is the connection). Script auth on a v2 connector needs a runtime whose SDK
  is 0.8 or later.
