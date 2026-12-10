---
name: xmatters-explore
description: >-
  GET any allow-listed xMatters REST API v1 read path (events and their annotations and user
  deliveries, audits, groups with members, supervisors and shifts, on-call, people, roles, workflows
  and forms, sites, services, incidents) with any query parameters, and read the raw JSON. Use when no
  other xMatters skill fits the question, or to explore what the instance holds before a specific skill
  exists. Read-only; never reaches tokens, devices or integration credentials.
runwhen:
  appliesTo:
    types: [xmatters]
  tags: [xmatters, explore, api]
---

## When to use

- The question needs a path or parameter the other skills do not expose: an event's timeline of
  responses and comments (`audits` with `eventId` and `auditType=RESPONSE_RECEIVED,EVENT_ANNOTATED`),
  its comments (`events/<id>/annotations`), a group's shifts (`groups/<group>/shifts`) or its shift
  calendar (`groups/<group>/occurrences` with `from` and `to`), which groups a person is in
  (`people/<user ID>/group-memberships`), the forms of a workflow (`plans/<plan>/forms`), events
  flood control suppressed (`event-suppressions` with `event`).
- Reading the next page: pass `offset` (and `limit`, at most 1000) from the previous answer's
  `links.next`.

## What it tells you

- `response.body` is xMatters' answer unchanged, except that long lists are cut from the end to stay
  under `maxBytes`; `truncated` and `omitted` say what was cut. Lists are `{count, total, data, links}`.
- Errors come back as task errors with xMatters' message: `invalid_input` for a bad parameter (400),
  `not_found` for an unknown id or name (404), `permission_denied` when the user's roles do not allow
  the endpoint (403). user-deliveries and audits read historical data: they need the
  ability.act.HistoricalDataAccess permission, and user-deliveries needs `at` (an ISO time, e.g. now).

## Paths

Relative to `/api/xm/1`. `<id>` is a UUID, an event number, or a name (a group's or a user ID);
names with spaces are fine.

| Path | What |
|---|---|
| events, events/<id> | events (alerts): `status`, `priority`, `form`, `plan`, `targetedRecipients`, `resolvedUsers`, `from`, `to`, `search`, `embed` |
| events/<id>/annotations, events/<id>/user-deliveries | comments; who was notified, delivery and response (needs `at`) |
| audits, event-suppressions | an event's audit trail (`eventId`, `auditType`); flood-control suppressions (`event`) |
| groups, groups/<id>, …/members, …/supervisors, …/shifts, …/shifts/<id>, …/shifts/<id>/members, …/occurrences | groups and their schedules |
| on-call, on-call-summary | who is on call (`groups`, `from`, `to`, `membersPerShift`) |
| people, people/<id>, …/group-memberships, …/supervisors, roles | users (no devices) and roles |
| plans, plans/<id>, plans/<id>/forms, forms, forms/<id>, forms/<id>/response-options | workflows and forms |
| sites, services, incidents (and /<id>) | sites, services, xMatters incidents |

## What to try next

- Prefer `xmatters:xmatters-events` and `xmatters:xmatters-groups` when they fit: their outputs are
  compact and typed.
