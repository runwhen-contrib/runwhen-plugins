---
name: f5-bnk-bgp
description: >-
  BGP on BNK 2.4's TMMs (OcNOS in the f5-tmm-routing container): the GlobalRoutingConfig,
  RoutingConfig and RoutingTemplate CRs with each DPU node's configured peers, and the live sessions
  from `cmlsh -e "show bgp summary"` on every TMM, joined so a configured peer that is not
  Established stands out. Use it when some TMMs carry no traffic or VIPs are not advertised, load is
  skewed across TMMs, after a routing CR was recreated, or a ToR change.
runwhen:
  appliesTo:
    types: [kubernetes]
  tags: [f5, bnk, bgp, ocnos, routing, tmm]
---

## When to use

BNK's routing CRs are immutable: a change means delete and recreate, and a recreated CR can be
Accepted and Programmed (delivered to the routing containers) while its sessions never come up.
`routing-config` shows what the CRs ask for; `bgp-summary` shows what each TMM's OcNOS actually has.
A TMM whose sessions are down advertises no VIPs, so the ToRs send its share to the other TMMs.

## What each task tells you

- `routing-config`: GlobalRoutingConfigs with Accepted/Programmed, `createdAt`, the template and
  whether it exists, ASN range, router-id subnet, BFD, global neighbors, peer groups with each node's
  `nodePeers` addresses and `nodeRunsTmm`, `tmmNodesWithoutNodePeers`,
  `nodePeersOnNodesWithoutTmm`, `addressesOutsideRouterIdSubnet`, neighbor Secret names; RoutingConfigs
  with VRF (and `vrfInInfra`), neighbors and IRB interfaces; RoutingTemplates with `usedBy` and
  forbidden strings; `tmmNodes` (nodes running a TMM pod).
- `bgp-summary`: per TMM pod its node, router id, local AS, each neighbor (address or interface,
  remote AS, state, up/down, prefixes received), `configuredPeers` (what the CRs ask this node to peer
  with, joined to the live state), `configuredNotEstablished`, `unexpectedNeighbors`; overall
  `tmmsWithIdleSessions`.

## How to read the result

- `configuredNotEstablished` non-empty with state `Active` and no prefixes: OcNOS keeps trying an
  address nobody answers on. Compare that node's `nodePeers` in `routing-config` with the other nodes'
  (a typo such as 10.200.33.x where the pattern is 10.200.3.x) and with the ToR's real address.
- `Idle (Admin)` is shut down on purpose; `Connect`/`OpenSent` flapping suggests reachability or
  auth (check `neighborSecretRefs`).
- Programmed True on the CR says only that the configuration was delivered.
- RoutingConfig neighbors live in their VRF's table: they are listed with `vrf` and not judged
  against the default-VRF summary.
- Fixing means deleting and recreating the CR with corrected peers (the CRs reject updates).

## What to try next

- Load skew: `f5-bnk:f5-bnk-tmm/tmm-stats` with table `tmm_stat` (CPU, connections per TMM) or
  `virtual_server_stat`.
- The route table itself: `f5-bnk:f5-bnk-explore/tmm-cli` with `cmlsh -e "show ip bgp"`.
- TMM pods or DPU nodes unhealthy: `f5-bnk:f5-bnk-tmm/tmm-pods`.
