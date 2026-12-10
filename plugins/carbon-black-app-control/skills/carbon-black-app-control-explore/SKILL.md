---
name: carbon-black-app-control-explore
description: >-
  GET any allow-listed Carbon Black App Control (Bit9) REST API v1 read object (computer, policy, event,
  approvalRequest, fileCatalog, fileInstance, fileRule, publisher, certificate, updater, driftReport, ...)
  with App Control's q, limit, offset, sort and group parameters, and read the raw JSON. Use when no other
  App Control skill fits: the event log (agent disconnects, blocks, health), blocked or unapproved files,
  approval requests, rules. Read-only; never reaches users, tokens or server configuration.
runwhen:
  appliesTo:
    types: [carbon-black-app-control]
  tags: [carbon-black, app-control, bit9, explore, api]
---

## When to use

- The server's event log: `path: event`, `params: {q: ["computerId:1201", "timestamp>-1d"], sort:
  "timestamp DESC", limit: 50}`. Severity 2 critical to 7 debug; filter with `severity<5`.
- What was blocked on a host: `event` with `q: ["computerId:1201", "description:*block*"]`, or the
  host's file inventory, `fileInstance` with `q: ["computerId:1201"]`.
- Approval requests (`approvalRequest`), file rules (`fileRule`), publishers, certificates, updaters,
  drift reports.
- One object by id: `path: computer/1201`, `event/123456`.

## Parameters

- `q`: one condition or a list, ANDed: `field<op>value` with op `:` (equal, `*` wildcard, `|` for
  alternatives), `!` (not), `<`, `>`, `+` (all bits set), `-` (no bits set). Dates take ISO times or
  relative ones: `timestamp>-2h`, `-3d`, `-1w`. Escape a literal `\`, `|` or `*` as `\\`, `\|`, `\*`.
- `limit`: 1..1000, default 100; `-1` returns only `{"count": n}`. Page with `offset`.
- `sort`: one field, `ASC` or `DESC`. `group`, `groupType`, `groupStep`: App Control's grouping.

## What it tells you

- `body` is App Control's answer unchanged, except that a long list is cut from the end to stay under
  `maxBytes`; `truncated` and `omitted` say what was cut, `count` how many items came back.
- Errors are task errors with App Control's message: `invalid_input` for a bad parameter (HTTP 400),
  `permission_denied` (HTTP 401) when the API user lacks the object's view permission (View events,
  View files and applications, View approval requests, View software rules pages, ...) or the token is
  wrong, `not_found` for an unknown id, `unreachable` with HTTP 503 when the server is down.

## Objects

computer, policy, event, internalEvent, approvalRequest, fileCatalog, fileInstance, fileInstanceGroup,
fileInstanceDeleted, fileRule, fileAnalysis, pendingAnalysis, publisher, publisherCertificate,
certificate, scriptRule, trustedDirectory, trustedUser, updater, rapidConfig, driftReport,
driftReportContents, meteredExecution, device, deviceRule, serverPerformance, userGroup,
grantedUserPolicyPermission. Not reachable: user, whoAmI, serverConfig, connector, notifier,
identityProvider, clientRegistrationCode (secrets), and file or certificate downloads.

## What to try next

- Prefer `carbon-black-app-control:carbon-black-app-control-computers` and
  `carbon-black-app-control-policies` for agents and policies: their outputs are compact and typed.
