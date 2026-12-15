---
name: linux-ssh-ovs
description: >-
  Open vSwitch on a host over SSH, built for OVS-DOCA on NVIDIA BlueField DPUs: whether hardware
  offload and DOCA are on (other_config hw-offload, doca-init), the bridges (sf-external,
  sf-internal) and their ports, every interface's MTU, requested MTU, link state and drops, and
  how many datapath flows are offloaded versus handled in software. Use for MTU mismatches after
  a DPU reflash, offload lost after an upgrade, a DPU's Arm cores pegged, or drops on a port.
runwhen:
  appliesTo:
    types: [linux-ssh/host, linux-ssh]
  tags: [ovs, dpu, bluefield, doca, network, linux-ssh]
---

## When to use

- Large requests or responses through a DPU stall or time out while small ones pass: an MTU
  mismatch somewhere on the path (BIG-IP Next for Kubernetes' TMM networks run at 9000).
- A DPU's CPU is pegged, a TMM or other workload on it drops packets or its latency rose after a
  DOCA or BFB change: OVS may have lost hardware offload.
- After a DPU reflash or upgrade: a record that the OVS settings are what they were.

Run it on the DPU's host resource (`.../hosts/<dpu>`), or on a single-host connection. The
commands run as root (`ovs-vsctl` and `ovs-appctl` need the OVS database and daemon sockets);
on a host without OVS they fail with `dependency`.

## What each task tells you

- `get-ovs-config`: `hwOffload` and `docaInit` (other_config `hw-offload=true`, `doca-init=true`,
  what OVS-DOCA needs to offload flows to the NIC), the whole `otherConfig`, the OVS version, and
  each bridge with its datapath type (`netdev` with OVS-DOCA), ports and interface errors.
- `list-ovs-interfaces`: every interface with its bridge, `mtu` (what is in effect),
  `mtuRequest` (what was configured; null means nothing asked for one, so the default 1500
  applies), link and admin state, speed, and rx/tx packets, drops and errors.
  `mtuBelowExpected` / `belowExpected` mark interfaces under the `expectedMtu` setting (9000).
  `bridge: sf-internal` narrows it to one bridge.
- `count-datapath-flows`: how many datapath flows are offloaded (`type=offloaded`) and how many
  are handled in software (`type=non-offloaded`), counted on the host, plus `dpctl/show`'s
  lookups (hit, missed, lost) per datapath.

## How to read the result

- `hwOffload: false` or `docaInit: false` on a DPU that should offload, with `offloaded: 0` and
  thousands of `nonOffloaded` flows: offload is off, every packet crosses the Arm cores. The fix
  is to set other_config back and restart OVS (a change; this skill only reads).
- An uplink, scalable function or VF representor in `belowExpected` (MTU 1500, `mtuRequest`
  null) after a reflash: the post-install configuration did not set the MTUs. Its `txDropped`
  climbing confirms full-size frames are dropped there.
- A healthy BlueField with OVS-DOCA: both flags true, every interface at or above the expected
  MTU (uplinks often 9216), almost every flow offloaded.

## What to try next

- `linux-ssh:linux-ssh-explore/run-command` with `asRoot: true` for `ovs-vsctl get interface pf1vf0 mtu_request`,
  `ovs-ofctl dump-flows sf-internal`, `ovs-appctl dpif-netdev/pmd-stats-show` or
  `ovs-appctl coverage/show`; `ip -d link show pf1vf0` for the kernel's view of an MTU.
- Compare with the same task on a sibling DPU that works.
