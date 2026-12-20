# Changelog

## 0.2.0

- `check` with no rules fails when `GET /ng/api/projects`, the only call such a check makes, answers 404
  (not_found) or a 403 without Harness' JSON error (permission_denied), instead of passing: a wrong URL, gateway
  or proxy answers those too. Harness' own 403 still passes (it accepted the key).
- Declare the execution subject and its existing event identity field for the conversation v2 SDK. No permission changes.

## 0.1.1

- Events `execution.failed` and `execution.completed` poll only: papi refuses a webhook source without a
  `ref` until D143, and the re-fetch needs both the execution id and the project. The webhook tasks stay for
  when it does (papi refused 0.1.0's upload).

## 0.1.0

- New plugin for Harness NextGen (Pipelines, Continuous Delivery), one organization per connection.
- Connector `harness`: credential type `harness/api-key` (`HARNESS_ENDPOINT`, `HARNESS_ACCOUNT_ID`,
  `HARNESS_ORG_ID`, `HARNESS_PLATFORM_API_KEY`), auth method `api-key` (a service account token or personal
  access token from a Secret, Vault or a file, plus the `baseUrl`, `accountId` and `orgId` inputs).
  Permissions are RBAC permissions (`{permission: core_pipeline_view}`); `check` asks `POST /authz/api/acl`
  for every project and reports granted, partial or denied, and falls back to one read per probe-able
  permission where the access check is missing.
- Discovery: `project` and `pipeline`, named by identifier, every 30 minutes; `projects` and `maxPipelines`
  settings.
- Events `execution.failed` and `execution.completed` (subject `execution`): a poll every minute emits
  `created` when an execution ends; optional Pipeline Failed / Pipeline End webhook notifications. Match
  fields: project, pipeline, status, module, environment.
- Read-only skills: `harness-executions` (list-executions, get-execution), `harness-pipelines`
  (list-pipelines, get-pipeline) and the explore task `harness-explore/api-read`.
