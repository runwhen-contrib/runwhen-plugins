---
name: alertmanager-silences
description: >-
  Read Alertmanager's silences: list-silences shows what is muted (matchers, who created it, why, until
  when), get-silence reads the one an alert's silencedBy names. Use when an alert is firing but nobody was
  notified, before assuming an alert is new, or to check whether a maintenance silence is still running.
  Read-only: never creates or expires a silence.
runwhen:
  appliesTo:
    types: [alertmanager]
  tags: [alertmanager, silences, maintenance, oncall]
---

## When to use

- `list-silences` for what is muted now (`state` active,pending by default; add expired for the last few
  days' history Alertmanager keeps). `filter` keeps silences whose matchers match the given labels.
- `get-silence` with an id from an alert's `silencedBy` (`alertmanager:alertmanager-alerts/list-alerts`).

## What each task tells you

- Each silence: `id`, `state` (active, pending: starts later, expired), `matchers` as Alertmanager prints
  them (`alertname="GPUXidError"`, `node=~"osl1-r07-gpu0[34]"`), `startsAt`, `endsAt`, `updatedAt`,
  `createdBy`, `comment` (often a change or ticket number).
- `byState` counts every silence the filter matched, before the state filter.

## How to read the result

- A silence whose `endsAt` is far beyond its change window, or whose matchers are broad (`severity="warning"`
  alone), can hide a real incident; say so.
- An expired silence that ended just before an alert started firing explains "why did this page now".

## What to try next

- `alertmanager:alertmanager-alerts/list-alerts` with `silenced` true to see the alerts a silence mutes.
- Creating or expiring a silence is a write this plugin does not do; ask a person or use the Alertmanager UI.
