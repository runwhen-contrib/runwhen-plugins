# Changelog

## 0.4.0

- Breaking: auth methods `basic` and `oauth-password` read the keys `username` and `password` again, in place of
  0.2.0's one key, `credentials`, holding `<username>:<password>`. That one key was a workaround for papi holding
  one secret key per plugin connection; papi has taken per-field credential references since 468-platform#4567.
  Re-point an existing connection's reference at a Secret (or RunWhen store entries) with the two keys. The
  environment the auth scripts write is unchanged, so tasks and fixtures are too.

## 0.3.0

- Declare the alert subject and its existing event identity field for the conversation v2 SDK. No permission changes.

## 0.2.1

- Use connector/connection terminology in plugin content. No permission changes.

## 0.2.0

- Auth methods `basic` and `oauth-password` read one secret key, `credentials`, holding
  `<username>:<password>`, in place of `username` and `password`. papi holds one key of a plugin connection's
  credential (`credentialRef.keys` is for its generic integration only, E_INPUT_KEYS), so 0.1.0's two-key
  credential could not be connected. The scripts split on the first `:`; a password may contain one.
  Breaking: rewrite an existing Secret as one key.

## 0.1.0

- New plugin for xMatters (Everbridge), REST API v1.
- Connector `xmatters`: credential type `xmatters/api` (`XMATTERS_BASE_URL` with `/api/xm/1`,
  `XMATTERS_USERNAME`, `XMATTERS_AUTH`), auth methods `basic` (a REST Web Service user's user ID and
  password, or an API key as `x-api-key-<key>` and its secret) and `oauth-password` (the same user
  traded for a bearer token with `POST /api/xm/1/oauth2/token`, plus the `clientId` input), both with
  the `instanceUrl` input. Permissions are `{resource, access}` rules; `check` looks the user up with
  `GET /people/{username}?embed=roles` and proves each read rule with one `limit=1` read.
- Discovery: `group`, named by group id, with the `xmGroup` facet (type, status, description, site,
  supervisors), every 30 minutes; `groupTypes` and `maxItems` settings.
- Event `alert.changed` (subject `alert`): a state-diff poll every minute over the open events emits
  `created`, `closed` and `deleted`. Match fields: group, form, plan, priority, submitter; filter
  pushdown for group, form, plan and priority.
- Read-only skills: `xmatters-events` (list-events, get-event, list-event-deliveries), `xmatters-groups`
  (list-groups, get-group, get-on-call) and the explore task `xmatters-explore/api-get`.
