---
name: harness-pipelines
description: >-
  Read Harness pipelines: list-pipelines shows every pipeline of the organization's projects (or one
  project) with its modules, stages, last execution and failures in the last 7 days; get-pipeline reads one
  pipeline's YAML, the definition of every stage and step. Use for "which pipelines deploy to prod", "what
  does this pipeline do", "which pipelines are failing lately", or before reading an execution in detail.
runwhen:
  appliesTo:
    types: [harness]
  tags: [harness, pipeline, deployment]
---

## When to use

- `list-pipelines` gives the inventory: each pipeline's `identifier`, `name`, `projectIdentifier`,
  `modules` (`cd` deploys, `ci` builds, `pms` custom), `stageNames`, `lastExecution` (id, status, start)
  and `last7Days` (executions and failures over the last 7 days).
- `get-pipeline` returns the pipeline's `yaml`: stages, steps, the scripts and the inputs each step
  takes, failure strategies, notification rules. Read it to learn what a step in an execution is meant
  to do.

## How to read the result

- A pipeline whose `lastExecution.status` is Failed or whose `last7Days.failed` is rising is the first
  place to look when deploys stop going out.
- `storeType: REMOTE` means the YAML lives in Git (`gitDetails` names the repo, branch and file); the
  version shown is the one on the default branch.
- Runtime inputs appear as `<+input>` in the YAML; the values an execution used are in
  `harness:harness-executions/get-execution` step `parameters`.

## What to try next

- `harness:harness-executions/list-executions` with `pipeline` to see the pipeline's recent runs.
- `harness:harness-explore/api-read` for input sets (`pipeline/api/inputSets`) and triggers
  (`pipeline/api/triggers`) of a pipeline.
