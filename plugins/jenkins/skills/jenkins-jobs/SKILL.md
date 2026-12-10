---
name: jenkins-jobs
description: >-
  Read Jenkins jobs and folders: list-jobs shows every job under a folder (or the whole controller)
  with its status (passing, failing, unstable, disabled, building), last build, last success and last
  failure; get-job reads one job in full (health, permalinks, the last ten builds, parameters, upstream
  and downstream jobs) or lists a folder's items. Use for "which jobs are red", "what does this job
  do and when did it last pass", or to find a job's full name before reading its builds.
runwhen:
  appliesTo:
    types: [jenkins, jenkins/folder, jenkins/job]
  tags: [jenkins, job, ci, build-status]
---

## When to use

- `list-jobs` answers "what is failing in Jenkins" (`status: broken` is failing or unstable) and "which
  jobs are in folder X". With no inputs it lists every job the connection can read. On a discovered
  folder it lists that folder's jobs.
- `get-job` explains one job: is it red, since when (`lastSuccessfulBuild` vs `lastFailedBuild`), is a
  build running or queued, what parameters it takes, which jobs feed it or follow it. On a discovered job
  it needs no input.

## Naming a job

A job is named by its full name, the folder names and the job name joined with `/`:
`Deployment/Pre-Deployment Checks/00. All Deployemnt Checks`. Both tasks also take a Jenkins URL of the
job or of one of its builds (as a ticket or an alert quotes it) and the discovered resource's name.

## How to read the result

- `status` comes from Jenkins' ball color: `passing` (blue), `failing` (red: the last completed build
  failed), `unstable` (yellow: built, but tests failed), `aborted`, `never-built`, `disabled`.
  `building: true` means a build is running now; the status is still the last completed build's.
- `lastSuccess` and `lastFailure` date a red streak: a failure newer than the last success means the job
  is still broken, and the success's build number is the last known good one.
- `healthScore` (0 to 100) is the share of the last five builds that passed.
- Jenkins hides items the connection's user may not read, so a job missing from the list may exist but
  be out of reach; `not_found` from get-job means the same.

## What to try next

- `jenkins:jenkins-builds/get-build` on `lastFailedBuild` for its causes and parameters, then
  `jenkins:jenkins-builds/get-build-log` for the console tail.
- `jenkins:jenkins-builds/list-builds` to see when the job started failing and how often it flaps.
- `jenkins:jenkins-explore/api-get` for anything else a job exports (`job/<...>/api/json` with `tree`).
