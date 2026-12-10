# Changelog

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
