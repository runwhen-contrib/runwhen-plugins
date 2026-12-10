---
name: jenkins-explore
description: >-
  GET any allow-listed Jenkins remote-access API read path (the controller, folders and jobs, builds,
  views, the build queue, agents, a build's JUnit test report, the Pipeline stage view) with a `tree`
  or `depth` query, and read the raw JSON. Use when no other Jenkins skill fits the question, for
  Pipeline stages, test failures or agents, or to explore what a controller holds before a specific
  skill exists. Read-only; never reaches the script console, configuration or credentials.
runwhen:
  appliesTo:
    types: [jenkins]
  tags: [jenkins, explore, api]
---

## When to use

- The question needs something the other skills do not return: a Pipeline run's stages and which one
  failed (`job/<...>/<build>/wfapi/describe`), the failing tests of a build
  (`job/<...>/<build>/testReport/api/json` with `tree: "suites[cases[className,name,status,errorDetails]]"`),
  agents and whether they are online (`computer/api/json`), a view's jobs (`view/<name>/api/json`).
- A field the other tasks leave out: every Jenkins object exports more under `api/json`; ask for it with
  `tree` (`jobs[name,color,lastBuild[number,result]]`, `builds[number,result]{0,20}`).

## How to address things

- Paths are relative to the controller URL (its context path is already in it). A job is
  `job/<name>/job/<name>/...` for its full name `<name>/<name>`, each name URL-encoded the way Jenkins
  shows it in its own URLs (`job/Deployment/job/Pre-Deployment%20Checks`).
- A build is `<job path>/<number>` or a permalink: `lastBuild`, `lastCompletedBuild`, `lastFailedBuild`,
  `lastSuccessfulBuild`, `lastStableBuild`, `lastUnstableBuild`, `lastUnsuccessfulBuild`.
- `params` takes only `tree` (preferred: say exactly which fields) and `depth` (0 to 2).

## What it tells you

- `body` is Jenkins' JSON unchanged, except that long top-level lists are cut from the end to stay under
  `maxBytes`; `truncated` and `omitted` say what was cut. `jenkinsVersion` is the controller's version.
- A path outside the allow-list is refused with `invalid_input` before any request. Jenkins answers 404
  both for an item that does not exist and for one the connection's user may not read.
- `wfapi/*` needs the Pipeline: Stage View plugin and `testReport` the JUnit plugin; without them they
  answer 404.

## What to try next

- Prefer `jenkins:jenkins-jobs` (list-jobs, get-job) and `jenkins:jenkins-builds` (list-builds,
  get-build, get-build-log, list-queue) when they fit: their outputs are compact and typed.
