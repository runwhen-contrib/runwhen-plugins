---
name: dynatrace-entities
description: >-
  Find and read Dynatrace monitored entities (services, hosts, process groups and their instances,
  applications, synthetic monitors): find-entities turns a name, tag or management zone into entity IDs;
  get-entity reads one with its properties and Smartscape relationships (runs on, calls, called by). Use
  to identify what a ticket or problem refers to and to walk dependencies.
runwhen:
  appliesTo:
    types: [dynatrace]
  tags: [dynatrace, entity, topology, smartscape, service, host]
---

## When to use

- `find-entities` when you have a name ("usapp02", "SessionManager") and need the entity ID, or want every
  entity of a type in a zone or with a tag. Give `type` (SERVICE, HOST, PROCESS_GROUP_INSTANCE, ...) and
  optionally `name` (contains), `tag`, `managementZone`; or a full `entitySelector`.
- `get-entity` when you have an ID (from a problem, an event or find-entities) and need its details and
  neighbours.

## What each task tells you

- `properties` are Dynatrace's own: a host's `osType`, `hostGroupName`, `monitoringMode`, `state`; a
  service's `serviceType`, `serviceTechnologyTypes`, `databaseVendor`.
- `fromRelationships` are edges from this entity: a service `runsOnHost`, `runsOnProcessGroupInstance`,
  `calls` other services. `toRelationships` are edges into it: a host's `isProcessOf` processes, the
  services that `calls` this one. Values are entity IDs (at most 50 per relation).
- `lastSeen` far in the past means Dynatrace no longer sees the entity (decommissioned or agent down).

## How to read the result

- Entity IDs are stable; display names are not unique. Prefer IDs when you call other tasks.
- `find-entities` returns entities seen in the last 72 hours unless you set `since`.

## What to try next

- `dynatrace:dynatrace-problems/list-problems` with `entitySelector: entityId("<id>")` for its problems.
- `dynatrace:dynatrace-metrics/query-metrics` with the same entitySelector for its CPU, failure rate or
  response time.
- `dynatrace:dynatrace-explore/api-get` on `entityTypes/<TYPE>` to learn which relationships and properties
  a type has.
