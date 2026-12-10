---
name: jenkins-builds
description: >-
  Read Jenkins builds: list-builds shows a job's recent builds (result, start, duration, description,
  causes, parameters); get-build reads one build in full (who or what started it, parameters, test
  counts, artifacts, SCM changes, agent); get-build-log returns the end of its console log or the
  lines matching a pattern; list-queue shows builds waiting to start and why. Use for "why did this
  build fail", "what changed since it last passed", a build URL from an alert or ticket, or stuck builds.
runwhen:
  appliesTo:
    types: [jenkins, jenkins/job]
  tags: [jenkins, build, ci, console-log]
---

## When to use

- A ticket, alert or `job.failing` event names a job or a build URL: `get-build` with that URL (or the
  job and `lastFailedBuild`), then `get-build-log` for why it failed.
- "Since when is it failing, and how often": `list-builds` (newest first; `result: FAILURE` keeps only
  failures). A pattern of alternating results is a flaky job; a clean break is a change.
- Builds that do not start: `list-queue` says what is waiting and Jenkins' reason (`why`: no executor
  with the label, a blocked upstream, quiet period).

## Naming a job and a build

- `job` takes the full name (`Deployment/Pre-Deployment Checks/00. All Deployemnt Checks`), a Jenkins URL
  of the job or of a build (`https://ci/job/Deployment/job/.../15907/console`: the build number is taken
  from it), or nothing on a discovered job.
- `build` is a number or a permalink: `lastBuild` (default), `lastCompletedBuild`, `lastFailedBuild`,
  `lastSuccessfulBuild`, `lastStableBuild`, `lastUnstableBuild`, `lastUnsuccessfulBuild`.

## How to read the result

- `result` is SUCCESS, UNSTABLE (built, tests failed), FAILURE, ABORTED or NOT_BUILT; null while
  `building`. `description` is whatever the job wrote about the build (many jobs put the failed step or
  check there).
- `causes` say what started the build: `trigger` is timer, user (with `userId`), scm, upstream (with
  `upstreamProject` and `upstreamBuild`), remote, replay or branch-indexing. A timer-started failure
  nobody touched points at the environment; a user or SCM start points at a change.
- `parameters` are the values the build ran with; password parameters show `<hidden>`.
- `get-build-log` reads at most `maxBytes` from the end of the log (`truncated: true` when it skipped the
  start), then returns the last `tailLines` lines in `text`, or with `match` the matching lines with their
  line numbers in that window. Jenkins ends a log with `Finished: <RESULT>`; the error is usually in the
  lines just above, or after the first `FAILED`, `ERROR` or `Exception`.

## What to try next

- `jenkins:jenkins-jobs/get-job` for the job's last good build and upstream jobs.
- `jenkins:jenkins-explore/api-get` with `job/<...>/<build>/wfapi/describe` for the Pipeline stage that
  failed, or `job/<...>/<build>/testReport/api/json` for the failing tests.
