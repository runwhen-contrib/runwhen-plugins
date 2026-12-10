# Harness

Connects RunWhen to a Harness NextGen account (Pipelines, Continuous Delivery) for one organization: agents
read pipeline executions with their stages, steps and step parameters, read pipelines and their YAML, and
react when an execution fails or ends. Nothing in this plugin writes to Harness or runs a pipeline.

## Connect

1. In Harness, open **Account Settings › Access Control › Service Accounts › New Service Account**. Bind the
   Organization Viewer role (or a custom role with `core_project_view` and `core_pipeline_view`) on the
   organization's resource group "All Resources Including Child Scopes".
2. On the service account, **API Keys › New API Key › Token**, and copy the token (`sat.<account>.<id>.<secret>`).
3. Store it under the key `platformApiKey` in a Kubernetes Secret, a Vault path or a file.
4. Create a connection with the `api-key` method and the inputs `baseUrl` (scheme and host only:
   `https://app.harness.io`, `https://app3.harness.io`, or a self-managed host), `accountId` and `orgId`.
   The check reports each permission granted, partial (some projects) or denied.

A service account bound only inside some projects cannot list the organization's projects: name them in the
`projects` setting of the check, discovery and both events.

## What it adds

| Kind | Name | What |
|---|---|---|
| connector | `harness` | API key connection (`x-api-key`, `accountIdentifier`); `check` asks Harness' access control (`POST /authz/api/acl`) per project, with a read probe fallback |
| discovery | `harness` | `project` and `pipeline` resources named by identifier, with modules, stages and last execution |
| event | `execution.failed` | An execution ended Failed, Errored, Expired or ApprovalRejected: a poll every minute, plus an optional Pipeline Failed webhook notification |
| event | `execution.completed` | An execution ended in any final status: a poll every minute, plus an optional Pipeline End webhook notification |
| skill | `harness-executions` | `list-executions`, `get-execution` (stages, steps, step parameters, failures) |
| skill | `harness-pipelines` | `list-pipelines`, `get-pipeline` (YAML) |
| skill | `harness-explore` | `api-read`: one GET (or list POST) of an allow-listed read endpoint (explore task) |

Permissions are Harness RBAC permissions (`{permission: core_pipeline_view}`); the plugin needs
`core_project_view` and `core_pipeline_view`.

## Develop

```
rwtask validate plugins/harness
python -m pytest plugins/harness/tests/unit -q
rwtask test connector-harness --plugin-dir plugins/harness     # also discovery-harness, event-harness-execution-failed, harness-executions, ...
```

Fixtures named `sut-*` were recorded against rw-sut topology 212 (a simulated Harness account, scenario
`release-misconfigures-one-app-node`); the others are hand-written from Harness' API reference, which each
file's header says.

## Not yet verified against a live Harness account

The fixtures cover these from the vendor's documentation; a real system may differ.

- The `POST /authz/api/acl` request and response as the plugin sends them.
  - Whether a check with `resourceIdentifier: null` at project scope means "all pipelines in the project".
  - Whether `data.principal` carries `principalIdentifier` and `principalType` for an API key caller.
  - Whether the extra `accountIdentifier` query parameter is accepted. The plugin sends it for gateway
    routing.
- Whether `timeRange.startTime` filters on start time the way the poll assumes it does, and the maximum
  page `size` for the summary and pipeline lists (the plugin uses 100).
- Webhook delivery: that the Authorization header set in a notification rule arrives as is, and the
  exact `eventData` keys. The fixtures' bodies follow the docs' example.
- `denied` and `partial` verdicts from a narrower service account (hand-written today).
- A self-managed install's base path (`/gateway`).
