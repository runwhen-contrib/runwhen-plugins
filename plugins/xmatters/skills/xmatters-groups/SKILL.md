---
name: xmatters-groups
description: >-
  Read xMatters groups and on-call schedules: list-groups finds groups by name, type or status with
  their supervisors; get-group reads one group (name or id) with its supervisors and members;
  get-on-call says who is on call now (or in a time range) for one or more groups, in escalation
  order. Use for "who is on call for X", "who should have answered this page", "which team owns
  this alert", or to find the group an xMatters event targeted.
runwhen:
  appliesTo:
    types: [xmatters]
  tags: [xmatters, on-call, group, schedule, escalation]
---

## When to use

- `get-on-call` answers "who is on call for <group> now". Give it the group's name (as in an event's
  `targetedGroups`) or id; several groups are comma-separated (at most 30). With `since` and `until`
  it lists every shift in that range instead (up to 90 days ahead; past ranges read historical data).
- `list-groups` finds a group when you know part of its name (`search`), or lists the on-call groups
  (`groupType: ON_CALL`).
- `get-group` reads one group with its supervisors (who manage the schedule) and members, each with
  the shifts they are in.

## What each task tells you

- A group has `groupType` (ON_CALL notifies whoever is on shift, BROADCAST notifies everyone, DYNAMIC
  is people matching criteria), `status` (ACTIVE, INACTIVE) and `supervisors`.
- An on-call row is one shift occurrence: `group`, `shift`, `start`, `end`, and `members` in escalation
  order. Each member has a `position`, a `delay` (minutes xMatters waits after the previous member
  before notifying this one) and an `escalationType` (None, Peer, Management). `replacedBy` names a
  temporary replacement. `membersOmitted` counts members past `membersPerShift`.
- Members can be people (`recipientType: PERSON`), devices or other groups.

## How to read the result

- No row for a group means no shift is active now: a gap in coverage, and pages to that group reach
  nobody unless it has a fallback.
- The first member (position 1, delay 0) is who xMatters notifies first; later members only hear if
  nobody responds within the delays.

## What to try next

- `xmatters:xmatters-events/list-events` with `group: <name>` for what was sent to the group, and
  `list-event-deliveries` for who actually responded.
- `xmatters:xmatters-explore/api-get` with `groups/<group>/shifts` for the shift definitions and
  rotations, or `groups/<group>/occurrences` (`from`, `to`) for the calendar.
