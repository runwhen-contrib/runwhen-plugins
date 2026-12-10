---
name: carbon-black-app-control-computers
description: >-
  List and read Carbon Black App Control (Bit9) computers, the Windows, Linux and macOS machines that run
  the App Control agent: which are connected or disconnected from the server, when each last polled, its
  policy and enforcement level, and agent health (health check errors, policy and upgrade status, tamper
  protection). Use for "is the Bit9 agent on X connected", "which agents are offline", a host's App
  Control policy, or when an App Control server outage is suspected.
runwhen:
  appliesTo:
    types: [carbon-black-app-control]
  tags: [carbon-black, app-control, bit9, computer, agent, endpoint]
---

## When to use

- A ticket names a host and you need to know whether App Control protects it, in which policy, at which
  enforcement level, and whether its agent is talking to the server: `get-computer` with the host name
  (`usapp01`, `US-DC\USAPP01`) or the computer id.
- "Which agents are disconnected", "is everything in policy X connected", "which servers run in
  Visibility or Disabled": `list-computers` with `connected: false`, `policy`, or `q` conditions.
- A pre-deployment or connectivity check against the App Control (Bit9) server failed: any call here
  tells you whether the server answers at all.

## What each task tells you

- `list-computers` returns `total`, `connected` and `disconnected` counts, and per computer: `id`, `name`
  (DOMAIN\HOST), `policyName`, `enforcement` (e.g. "High (Block Unapproved)") and
  `disconnectedEnforcement`, `connected`, `lastPollDate` (last time the agent reached the server),
  `daysOffline`, `ipAddress`, `osShortName`, `agentVersion`, and health: `hasHealthCheckErrors`,
  `policyStatus`, `upgradeStatus`, `tamperProtectionActive`. Deleted computers are left out unless
  `includeDeleted`. `name` matches the host part too (`usapp*` finds US-DC\USAPP01); `*` is a wildcard.
  `q` takes extra App Control conditions, ANDed: `daysOffline>7`, `enforcementLevel:60|80`,
  `hasHealthCheckErrors:true`, `agentVersion!8.9*`. Ops are `:` (equal/like), `!` (not), `<`, `>`.
- `get-computer` adds the OS build, logged-in users, MAC address, hardware, previous policy, sync and
  queue state, and upgrade errors.

## How to read the result

- `connected: false` with a recent `lastPollDate` means the agent lost the server minutes ago: check the
  host (rebooting, network) and the App Control server. Many computers disconnected at the same
  `lastPollDate` points at the server or the network path to it, not the hosts.
- While disconnected, an agent enforces `disconnectedEnforcement` and receives no new rules or approvals,
  so software that was just approved can still be blocked on it.
- `enforcementLevel` 20 High blocks unapproved software, 30 Medium prompts, 40 Low only monitors, 60/80
  do not enforce.
- A task error with code `unreachable` and "HTTP 503" means the App Control server itself is down (its
  web service answers Service Unavailable): no agent state can be read until it is back.
  `permission_denied` (HTTP 401) means the API user lacks View computers or its token is wrong.

## What to try next

- `carbon-black-app-control:carbon-black-app-control-policies/get-policy` for the policy's target
  enforcement level and which of its computers are disconnected.
- `carbon-black-app-control:carbon-black-app-control-explore/api-get` for App Control's event log
  (`event`, e.g. `q: ["computerId:1201", "timestamp>-1d"]`), file blocks and approval requests.
