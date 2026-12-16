---
name: nvidia-ufm-ports
description: >-
  Read InfiniBand ports from NVIDIA UFM: list-ports lists ports (of one system, only active or down, only
  high-BER, or only those in trouble) with logical and physical state, speed, width, BER severity and peer;
  get-port reads one port with its cable and its symbol errors, link downs, link error recoveries, receive
  errors and effective BER over the last minutes; list-unhealthy-ports lists ports OpenSM isolates. Use
  for "which links are flapping", "is rail 3 of this server healthy", or to explain a UFM port alarm.
runwhen:
  appliesTo:
    types: [nvidia-ufm]
  tags: [nvidia-ufm, infiniband, port, ber, cable, link-flap]
---

## When to use

- `list-ports` with `problemsOnly: true` answers "which ports are in trouble": not Active, a high-BER
  severity, or a severity above Info. `system` narrows to one switch or host (GUID or name), `active`
  to up (true) or down (false) ports, `highBerOnly` to the ports UFM rates high BER.
- `get-port` explains one port: give it UFM's port name, `<node GUID>_<port number>` (`72b68d41e11c7048_8`
  is leaf port 8; an HCA port is `<HCA GUID>_1`). An alarm's `objectName`, a link's `sourcePort` and a
  port's `peer` are such names.
- `list-unhealthy-ports` shows the ports OpenSM was told to treat as unhealthy (isolated or not
  discovered), by UFM's port-health policy or by hand.

## What each task tells you

- `logicalState` Active means the link carries traffic; Down, Init or Armed mean it does not.
  `physicalState` Link Up with `logicalState` Down is a link that trained but is not configured; Polling
  means no signal (cable or far end down, or a flap in progress).
- `activeSpeed` and `activeWidth` are what the link trained to (NDR, 4x); a width below 4x or a speed
  below the fabric's means the link degraded.
- `highBerSeverity` is null when UFM rates the bit error rate fine, else Warning or Critical (UFM's
  thresholds: around 1e-12 and 1e-9 effective BER).
- `get-port`'s `counters.attributes` holds, per telemetry attribute, `first`, `last`, `min`, `max` and
  `delta` over `counters.window` (default the last 15 minutes): `SymbolErrorCounter`, `LinkDownedCounter`
  (each increase is a link flap), `LinkErrorRecoveryCounter`, `PortRcvErrors` are counters, so read
  `delta`; `Effective_BER` is a ratio, so read `last` and `max`. `counters` is null (with a task error)
  when UFM's telemetry did not answer. `cable` is the cable or transceiver: part number, serial number,
  length, temperature.

## How to read the result

- Symbol errors growing and an effective BER rising from ~1e-15 toward 1e-9 on one port is a failing
  cable or transceiver; link downs on the same port are the flaps that follow. Both ends of the cable
  show it: check the `peer` port too.
- One bad port on a leaf slows only the traffic on that rail; the other rails of the same server stay
  clean. Compare the host's other ports with `list-ports` and its `system`.
- `total` and `omitted` say whether the list was cut by the `maxItems` setting.

## What to try next

- `nvidia-ufm:nvidia-ufm-telemetry/port-telemetry` on the port and its peer over a longer window to see
  when the errors started.
- `nvidia-ufm:nvidia-ufm-events/list-events` with `objectName` set to the port for its link down and up
  events and BER alarms in order.
- `nvidia-ufm:nvidia-ufm-links/list-links` with `system` to see every cable of the switch or host.
