---
name: carbon-black-app-control-policies
description: >-
  List and read Carbon Black App Control (Bit9) policies: each policy's target enforcement level (High,
  Medium, Low, Visibility, Disabled) when connected and disconnected, how many computers it has, how many
  are connected and at enforcement, and which of its computers are disconnected. Use to see how a group of
  hosts is protected, or whether a policy's agents lost the server.
runwhen:
  appliesTo:
    types: [carbon-black-app-control]
  tags: [carbon-black, app-control, bit9, policy, enforcement]
---

## When to use

- "How are the production servers protected", "what enforcement does policy X apply": `list-policies`
  or `get-policy`.
- A computer's policy (from `carbon-black-app-control-computers`) and whether the other computers in it
  are affected too: `get-policy` lists its disconnected computers.

## What each task tells you

- `list-policies`: per policy `id`, `name`, `enforcement` and `disconnectedEnforcement`,
  `totalComputers`, `connectedComputers`, `disconnectedComputers`, `atEnforcementComputers`, whether it
  maps computers from AD (`automatic`), `dateModified`. `name` takes `*` wildcards.
- `get-policy` (id or exact name): the same, plus `disconnected`, up to 50 of its disconnected computers,
  most recently seen first (`id`, `name`, `lastPollDate`, `daysOffline`).

## How to read the result

- `connectedComputers` well below `totalComputers` across every policy at once points at the App Control
  server or the network to it; in one policy only, at that group of hosts.
- `atEnforcementComputers` below `connectedComputers`: some agents have not reached the policy's target
  level yet (still syncing, or a local override).
- A task error with code `unreachable` and "HTTP 503" means the App Control server is down.

## What to try next

- `carbon-black-app-control:carbon-black-app-control-computers/list-computers` with `policy` and
  `connected: false` for every disconnected computer in a policy, with health details.
- `carbon-black-app-control:carbon-black-app-control-explore/api-get` on `fileRule` or `scriptRule`
  (`q: ["policyIds:12"]`) for the rules a policy applies.
