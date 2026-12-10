# Carbon Black App Control

Connects RunWhen to a Carbon Black App Control server (formerly Bit9 / Cb Protection) through its REST API v1
(`/api/bit9platform/v1`): agents read which computers run the App Control agent, whether each is connected to
the server, its policy, enforcement level and agent health, and react when agents disconnect. Nothing in this
plugin writes to App Control.

## Connect

1. In the App Control console, open **Administration › Login Accounts › User Roles** and create a read-only
   role with View computers, View policies, View events and View files and applications (add View login
   accounts and user roles if the check should read the user's exact permissions rather than probe).
2. Create a dedicated user with only that role (**Login Accounts › Users › Add User**), then show or
   generate its API token.
3. Store the token under the key `apiToken` in a Kubernetes Secret, a Vault path or a file. cbapi's
   `credentials.protection` holds the same values: its `token` is `apiToken` and its `url` is `serverUrl`.
4. Create a connection with the `api-token` method and the server URL, scheme and host only
   (`https://appcontrol.example.com`). Set `verifyTls: false` only for a server with a self-signed
   certificate. The check reports each permission granted, partial (some policies), denied or unverified.

## What it adds

| Kind | Name | What |
|---|---|---|
| connector | `carbon-black-app-control` | API-token connection (`X-Auth-Token`); `check` reads the user (`whoAmI`) and its permission flags (`grantedUserPolicyPermission`), and probes one read per permission where those are missing |
| discovery | `carbon-black-app-control` | `computer` and `policy` resources named by App Control id, each computer `governed_by` its policy |
| event | `computer.disconnected` | `created` when an agent stops reaching the server, `closed` when it is back (or deleted or uninstalled), by polling every minute |
| skill | `carbon-black-app-control-computers` | `list-computers`, `get-computer` (connection, last poll, policy, enforcement, health) |
| skill | `carbon-black-app-control-policies` | `list-policies`, `get-policy` (enforcement levels, computer counts, disconnected computers) |
| skill | `carbon-black-app-control-explore` | `api-get`: one GET of an allow-listed REST API v1 object (explore task): events, files, approvals, rules |

## Develop

```
rwtask validate plugins/carbon-black-app-control
python -m pytest plugins/carbon-black-app-control/tests/unit -q
rwtask test connector-carbon-black-app-control --plugin-dir plugins/carbon-black-app-control   # also discovery-..., event-..., each skill
```

Fixtures named `sut-*` were recorded against rw-sut topology 212 (a simulated App Control server, system
`bit9`); the others are hand-written from App Control's REST API documentation, which each file's header says.
