---
name: harness-executions
description: >-
  Read Harness pipeline executions: list-executions finds recent runs across projects (deployments,
  pre-deployment checks, builds) by pipeline, status and time, newest first; get-execution reads one run
  with every stage and step, the parameters each step ran with and the failure messages. Use for "what
  was deployed recently", "did a release just go out before this broke", "why did this pipeline fail",
  or to explain an execution an event or ticket names.
runwhen:
  appliesTo:
    types: [harness]
  tags: [harness, deployment, pipeline, execution, change]
---

## When to use

- `list-executions` answers "what ran" and "what changed": with no inputs it returns the last 7 days of
  executions in every project of the connection's organization, newest first. A deployment that ended
  shortly before a problem started is a prime suspect, even when it reports Success.
- `get-execution` explains one run. Give it the `planExecutionId` and `project` from a list, an
  `execution.*` event payload or a Harness URL (`.../projects/<project>/.../executions/<planExecutionId>/...`).

## What each task tells you

- An execution has `status` (Success, Failed, Errored, Aborted, Expired, ApprovalRejected, Running,
  ApprovalWaiting, ...), `startTime`, `endTime` (null while running), `triggerType` (MANUAL, WEBHOOK,
  SCHEDULER_CRON, ...) and `triggeredBy`.
- `modules` says what kind of pipeline it is: `cd` deploys (then `environments`, `services` and
  `infrastructures` say where and what), `ci` builds, `pms` is a custom pipeline.
- `tags` are the pipeline's own labels as `key:value` (teams often tag a release number or a cell).
- `stages` lists each stage with its status and failure message; `failureMessage` is the execution's.
- `get-execution` adds `steps` in run order: each step's `stage`, `stepType` (ShellScript, Http,
  K8sRollingDeploy, ...), `status`, times and `parameters`: the inputs it actually ran with. Steps that
  ran in parallel appear one after another with the same start time. `failedSteps` names the steps that
  failed.

## How to read the result

- A release that succeeded but did something different on one target is visible only in step
  parameters: compare the `parameters` of repeated steps (same `name`, different `identifier` or
  `target`) across targets, and against the previous release's execution of the same pipeline.
- Steps with no status yet, or `Running`, have not finished; `endTime` null on the execution means it
  is still going.
- `total` and `omitted` say whether the list was cut by `limit`; narrow by `pipeline`, `status` or `since`.

## What to try next

- `harness:harness-pipelines/get-pipeline` for the pipeline's YAML: what each step is meant to do.
- `harness:harness-pipelines/list-pipelines` to see every pipeline with its last execution status.
- `harness:harness-explore/api-read` for anything else Harness holds (input sets, triggers, services,
  environments).
