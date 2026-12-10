---
name: bigpanda-environments
description: >-
  List and read BigPanda environments: the BPQL filters that split incidents by team, region or service.
  list-environments finds an environment id by name; get-environment shows one environment's filter. Use
  it to find which environment to search, or why an incident is or is not in one.
runwhen:
  appliesTo:
    types: [bigpanda]
  tags: [bigpanda, environment]
---

## When to use

- Before `bigpanda:bigpanda-incidents/list-incidents` on an environment other than the connection's:
  `list-environments` with `name` gives its id.
- When someone asks why an incident does not show in their BigPanda view: `get-environment` shows the
  filter (BPQL over incident and alert tags) that decides membership.

## What each task tells you

- `id` is what every incident path takes; `name` is what people see in the console.
- `filter` is the environment's BPQL condition, e.g. `host = *uk* AND source_system = oim.netcool`. An
  incident is in the environment when its alerts match it.
- `type` is `custom` for environments an admin made; BigPanda's built-in "All" environment has its own type.

## What to try next

- `bigpanda:bigpanda-incidents/list-incidents` with `environment: <id>`.
