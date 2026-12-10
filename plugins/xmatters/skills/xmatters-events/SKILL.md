---
name: xmatters-events
description: >-
  Read xMatters events (alerts in the web UI): list-events finds what xMatters paged about, by
  status, priority, form, workflow, targeted group, submitter, a form property or text; get-event
  reads one event (UUID or event number) with its properties, recipients, response options and
  comments; list-event-deliveries says who was notified, on which device, when, and how they
  responded. Use for "was anyone paged for this", "who acknowledged", an xMatters event number in a
  ticket, or what an integration sent to xMatters.
runwhen:
  appliesTo:
    types: [xmatters]
  tags: [xmatters, alert, event, paging, notification, on-call]
---

## When to use

- `list-events` answers "what has xMatters paged about": with no inputs it returns the events created
  in the last 24 hours, newest first. `status: ACTIVE` keeps the ones still notifying. Narrow by
  `form` (the integration's form, e.g. `Dynatrace Problem Notification`), `plan` (the workflow),
  `group` (a targeted group), `priority`, `submitter`, `property` (`name=value`, exact) or `search`
  (words in the name).
- `get-event` explains one event. Give it the UUID from a list or an alert.changed payload, or the
  event number a person or a ServiceNow ticket quotes (`41526556`).
- `list-event-deliveries` answers "who was paged and did they respond". It reads historical data, so
  the connection needs the ability.act.HistoricalDataAccess permission; without it the task fails
  with `permission_denied`.

## What each task tells you

- An event has `status` (ACTIVE while it notifies, SUSPENDED, TERMINATED when someone or the source
  ended it, TERMINATED_EXTERNAL when the integration closed it), `priority` (HIGH, MEDIUM, LOW),
  `created`, `terminated` (null while open), the `form` and `plan` (workflow) that sent it and the
  `submitter` (the integration's user, e.g. `dynatrace-integration`).
- `properties` is what the alert said: the form's fields, such as the source's problem id and URL,
  the affected host, the title. It is the best link back to the monitoring tool.
- `targetedGroups` (list-events) and `recipients` (get-event) say who it was for. `annotations` are
  comments people added; `responseOptions` the answers recipients could pick.
- A delivery row is one person: `deliveryStatus` (RESPONDED, DELIVERED, PENDING, FAILED), the
  devices tried with `deliveryAttempted`, `delivered` and `responded` times, and the `response` they
  picked. `byStatus` counts the rows; many FAILED or PENDING rows mean nobody was reached.

## How to read the result

- An event TERMINATED minutes after `created`, again and again with the same name, is a flapping
  source (a check that recovers by itself): read the pattern, not one event.
- `total` and `omitted` say whether a list was cut by `limit`.
- The event number (`eventId`) is what other tools store; the UUID (`id`) is what the API prefers.

## What to try next

- `xmatters:xmatters-groups/get-on-call` for the group in `targetedGroups` to see who should have
  answered.
- `xmatters:xmatters-explore/api-get` with `audits` (`eventId`, `auditType=RESPONSE_RECEIVED,EVENT_ANNOTATED`)
  for the event's full timeline.
- The source tool's own skill with the id from `properties` (a Dynatrace problem id, a Jenkins build).
