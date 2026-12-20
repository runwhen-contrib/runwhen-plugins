# Changelog

## 0.2.0

- `check` with no rules fails with not_found when `whoAmI` gives no user and the default read
  (`GET computer?limit=1`) answers 404, instead of passing: nothing proved the token.
- Declare the computer subject and its existing event identity field for the conversation v2 SDK. No permission changes.

## 0.1.1

- Use connector/connection terminology in plugin content. No permission changes.

## 0.1.0

- New plugin for Carbon Black App Control (formerly Bit9), REST API v1.
- Connector `carbon-black-app-control`: credential type `carbon-black-app-control/api-token`
  (`CBAC_SERVER_URL`, `CBAC_API_TOKEN`, `CBAC_VERIFY_TLS`), auth method `api-token` (a console user's API
  token from a Secret, Vault or a file, plus the `serverUrl` and `verifyTls` inputs). Permissions are console
  permissions (`{permission: View computers}`); `check` reads the user's permission flags with `whoAmI` and
  `grantedUserPolicyPermission` and falls back to one `limit=1` read per permission.
- Discovery: `computer` (not deleted or uninstalled) and `policy`, named by id, with `governed_by` edges,
  every 30 minutes; `computerFilter` and `maxItems` settings.
- Event `computer.disconnected` (subject `computer`): a state-diff poll every minute emits `created`, `closed`
  and `deleted`. Match fields: policy, computerName, domain, computerTag (policy and computerTag push down).
- Read-only skills: `carbon-black-app-control-computers` (list-computers, get-computer),
  `carbon-black-app-control-policies` (list-policies, get-policy) and the explore task
  `carbon-black-app-control-explore/api-get`.
