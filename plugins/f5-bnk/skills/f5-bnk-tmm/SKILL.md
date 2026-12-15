---
name: f5-bnk-tmm
description: >-
  BNK 2.4's data plane: TMM pods on the BlueField-3 DPUs (containers, restarts, terminations, the
  f5-tmm DaemonSet, DPU nodes), TMM statistics tables through tmctl (virtual_server_stat,
  pool_member_stat, rst_cause_stat, doca_flow_entries, tmm_stat, fw_rule_stat, dos_stat, ...), TMM
  logs (pool member monitor down, no members available, connection resets, audit errors) and the
  f5-cne-controller log (CRs Failed or Waiting, license and gRPC endpoint messages), plus BNK's Debug
  API (ops.f5net.com): TMMs with CPU, connections, BGP and DPU offload, log levels and Qkviews. Use it when
  tenants see 503s, resets or timeouts at a BNK Gateway, one DPU's TMM runs hot or idle, DOCA flow
  offload stops, or a CR change does not reach the TMMs.
runwhen:
  appliesTo:
    types: [kubernetes]
  tags: [f5, bnk, tmm, tmctl, dpu, doca, logs, controller]
---

## When to use

TMM (the Traffic Management Microkernel) runs one pod per DPU node (label `app=f5-tmm`, container
`f5-tmm`, with `debug` holding tmctl and `f5-tmm-routing` holding OcNOS). The CNE controller turns
Gateway API and F5 CRs into TMM configuration over gRPC. Start with `tmm-pods`; then `tmm-stats` with
the table for the symptom, `tmm-logs` for what TMM says, `controller-logs` when configuration does not
arrive.

Without `pods/exec`, start with `debug-api-tmms`: BNK's Debug API (ops.f5net.com, what `kubectl f5ops
get tmms` shows) reports each TMM's CPU, connections, BGP sessions and DPU offload in one read that F5's
f5-ops-operator and f5-ops-tenant roles allow.

## What each task tells you

- `tmm-pods`: per TMM pod its node, phase, ready, every container's ready, restarts, state and last
  termination reason; the DaemonSet's counts; DPU nodes (`app=f5-tmm`) with Ready, arch, pressure and
  `tmmNodesWithoutPod`.
- `tmm-stats`: per TMM pod the parsed rows of `tmctl -d blade -w 999 <table>`, plus `derived` facts:
  `doca_flow_entries` -> `flowOffloaded` and `flowFails` (FLOW type); `rst_cause_stat` -> `topCauses`;
  `pool_member_stat` -> `membersNotAvailable` and `notAvailable` (pool, address, state).
- `tmm-logs`: per pod lines by level and its window; across pods the message groups (numbers,
  addresses and durations folded) with count, first/last seen, message id and the pods they came from.
- `controller-logs`: counts by CrStatus, `crsNotSucceeding` (kind, namespace, name, Failed or
  Waiting, count), `watchedMessages` (license not activated, TMM pod not ready, gRPC endpoint
  update failures, VLAN evictions) and message groups.
- `debug-api-tmms`: per TMM its node, device (DP-N), phase, ready, version, self IPs, `cpuPercent`,
  `clientsideConnections`, BGP summary and neighbors with `bgpNotEstablished`, `hwOffload` and
  `flowEntriesOffloaded`; across TMMs `tmmsWithBgpDown`, `tmmsWithoutHwOffload`, `tmmsCpuHigh`,
  `tmmsWithoutClientConnections` and `cpuSpread`.
- `log-levels`: per BNK pod each container's level and `verbose` (containers at DEBUG or TRACE).
- `qkviews`: the Qkview support bundles, newest first, with requester, description, phase, size and
  artifact.

## How to read the result

- Counters in tmctl are cumulative since TMM started: compare TMMs with each other, or run twice.
- `doca_flow_entries` with `flowOffloaded: 0` on one DPU while others offload thousands: flows are not
  offloaded to the BlueField's hardware (OVS lost `hw-offload`), so the DPU's Arm cores carry every
  packet and `tmm_stat` CPU is high there.
- `tmm_stat` CPU and current connections skewed between TMMs: some TMMs are not getting traffic
  (BGP sessions down: `f5-bnk:f5-bnk-bgp/bgp-summary`) and the rest carry it.
- `rst_cause_stat` with "TCP retransmit timeout" growing on one TMM only: packets are lost on that
  DPU's path (an MTU mismatch after a reflash, a bad link). "No pool member available" means a pool
  had no member up.
- `pool_member_stat` members `offline` for one tenant only, with healthy pods: the members fail TMM's
  health monitor from the TMM's source address (SNAT range blocked by a policy:
  `f5-bnk:f5-bnk-network/snat-admission`).
- TMM log groups "No members available for pool ..." and "monitor status down" name the pool and
  tenant; "Connection reset: TCP retransmit timeout (vs ...)" names the virtual server.
- The controller's `AppNS`/`CrName` fields name the object each line is about.
- Debug API: two TMMs with `bgpNotEstablished` and no client connections while the others carry
  double load is the BGP picture (`f5-bnk:f5-bnk-bgp/bgp-summary` for the session detail);
  `hwOffload: false` with `flowEntriesOffloaded: 0` and high CPU on one TMM is lost DOCA offload. F5's
  docs show no output for these objects, so a field the server does not send is null.
- A container at DEBUG (`verbose`) after a troubleshooting session costs TMM CPU and floods the logs.
- A Completed Qkview whose description names the incident or problem is the bundle to attach before
  collecting another; downloading it is outside this plugin.

## What to try next

- Commands not covered here: `f5-bnk:f5-bnk-explore/tmm-cli` (any tmctl table, `cmlsh -e "show ..."`,
  configview, bdt_cli route/arp).
- Pool members down: `f5-bnk:f5-bnk-network/snat-admission`, then the backend's health.
- Offload or MTU on the DPU host side: the linux-ssh plugin's OVS skill on that DPU.
