---
name: harness-explore
description: >-
  Read any allow-listed Harness NextGen read endpoint and get the raw JSON: projects, organizations,
  pipelines (list and get), executions (summary list, v1 and v2 detail), input sets, triggers, CD services,
  environments, infrastructures and connectors, with any query parameters (and a filter body for the two
  POST list endpoints). Use when no other Harness skill fits, or to explore before a specific skill exists.
  Read-only; never reaches secrets, API keys, users or anything that writes.
runwhen:
  appliesTo:
    types: [harness]
  tags: [harness, explore, api]
---

## When to use

- The question needs a field or endpoint the other skills do not expose: a pipeline's triggers
  (`pipeline/api/triggers?targetIdentifier=<pipeline>&projectIdentifier=<p>`), its input sets
  (`pipeline/api/inputSets?pipelineIdentifier=<pipeline>&projectIdentifier=<p>`), a CD service or
  environment definition (`ng/api/servicesV2/<id>`, `ng/api/environmentsV2/<id>`), an execution's raw
  graph for one stage (`pipeline/api/pipelines/execution/v2/<id>` with `stageNodeId`), or an execution
  filter the executions skill does not build (`moduleProperties`, `triggerTypes`, `pipelineTags`).
- Paging: Harness pipeline lists take `page` and `size`; NG lists (`ng/api/...`) take `pageIndex` and
  `pageSize`.

## What it tells you

- `data` is Harness' `data` unchanged, except that long lists are cut from the end to stay under
  `maxBytes`; `truncated` and `omitted` say what was cut.
- accountIdentifier and orgIdentifier always come from the connection. Most endpoints also need
  `projectIdentifier` in `params`.
- Errors come back as task errors with Harness' message: `invalid_input` for a bad parameter,
  `permission_denied` when the key's roles do not cover the resource, `not_found` for an id that does
  not exist.

## Endpoints

| Method | Path | Needs |
|---|---|---|
| GET | ng/api/projects, ng/api/projects/{id}, ng/api/organizations, ng/api/organizations/{id} | core_project_view, core_organization_view |
| POST | pipeline/api/pipelines/list (body filterType PipelineSetup) | core_pipeline_view |
| GET | pipeline/api/pipelines/{id}, pipeline/api/pipelines/summary/{id} | core_pipeline_view |
| POST | pipeline/api/pipelines/execution/summary (body filterType PipelineExecution) | core_pipeline_view |
| GET | pipeline/api/pipelines/execution/{id}, .../execution/v2/{id}, .../execution/{id}/inputsetYaml | core_pipeline_view |
| GET | pipeline/api/inputSets[/{id}], pipeline/api/triggers[/{id}] | core_pipeline_view |
| GET | ng/api/servicesV2[/{id}], ng/api/environmentsV2[/{id}], ng/api/infrastructures[/{id}] | core_service_view, core_environment_view |
| GET | ng/api/connectors[/{id}] | core_connector_view |

## What to try next

- Prefer `harness:harness-executions` and `harness:harness-pipelines` when they fit: their outputs are
  compact and typed.
