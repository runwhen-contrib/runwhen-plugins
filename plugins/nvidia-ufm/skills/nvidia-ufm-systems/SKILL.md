---
name: nvidia-ufm-systems
description: >-
  Read the InfiniBand fabric's systems from NVIDIA UFM: list-systems lists switches and hosts with model,
  firmware, state, severity, open alarm count and port count (worst first); get-system reads one switch or
  host by GUID or name with every port's state, speed, width, BER severity and peer. Use for "is the
  fabric healthy", "which leaf is degraded", "what firmware do the switches run", or to see what a server's
  HCAs are cabled to.
runwhen:
  appliesTo:
    types: [nvidia-ufm]
  tags: [nvidia-ufm, infiniband, switch, host, inventory, health]
---

## When to use

- `list-systems` answers "what is in the fabric and is any of it unhealthy". With no inputs it returns
  every switch, host, gateway and router, worst severity first. `systemType: switch` or `host` narrows
  it; `minSeverity: Warning` keeps only systems UFM rates Warning or worse.
- `get-system` explains one system: give it the system GUID (`72b68d41e11c7048`, the resource name of a
  discovered switch or host) or its name (`osl1-r07-ibl01`, a hostname). It adds the system's ports.

## What each task tells you

- `severity` is UFM's worst severity for the system (Info, Warning, Minor, Major, Critical): it rises with
  an open alarm or a port in trouble. `totalAlarms` counts the system's open alarms; `state` is UFM's
  management state (active, ...); `inMaintenance` is UFM's maintenance mode.
- `firmware` is the switch or HCA firmware, `softwareVersion` the switch OS or the host's OFED/DOCA driver,
  `technology` the link generation (NDR, HDR, ...), `role` tor (a leaf, has hosts), core (switch to switch)
  or endpoint (a host).
- `get-system`'s `ports.items` list each port with `logicalState` (Active, Down, Init, Armed),
  `physicalState` (Link Up, Polling, Disabled), `activeSpeed`/`activeWidth` (empty when down),
  `highBerSeverity` (null when BER is fine, else Warning or Critical) and the `peer` port on the other end.
  `ports.byLogicalState`, `bySeverity` and `highBer` count them.

## How to read the result

- A leaf at Warning or Critical with every port Active usually has one port with a high BER: look for
  `highBerSeverity` in its ports, then at that port's counters.
- A host whose ports are not all Active, or whose `activeWidth` is below 4x or `activeSpeed` below the
  technology (HDR on an NDR fabric), has a degraded rail: traffic over that HCA is slower or gone.
- `total` and `omitted` say whether the list was cut by the `maxItems` setting.

## What to try next

- `nvidia-ufm:nvidia-ufm-ports/get-port` on a suspicious port for its cable and its symbol errors, link
  downs and effective BER over the last minutes.
- `nvidia-ufm:nvidia-ufm-events/list-alarms` with `device` set to the system GUID for the alarms behind a
  severity.
- `nvidia-ufm:nvidia-ufm-links/list-links` with `system` for every cable of the system and its width.
