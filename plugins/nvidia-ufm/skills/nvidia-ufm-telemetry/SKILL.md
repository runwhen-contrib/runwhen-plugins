---
name: nvidia-ufm-telemetry
description: >-
  Read InfiniBand port counters over time from NVIDIA UFM telemetry: port-telemetry returns, for up to 20
  ports and any UFM telemetry attributes (default symbol errors, link downs, link error recoveries,
  receive errors and effective BER), the first, last, min, max and growth over a window (default the last
  hour) and the recent samples. Use to see when a link started erroring, how fast its errors grow, or
  to compare a port with its peer and with healthy ports.
runwhen:
  appliesTo:
    types: [nvidia-ufm]
  tags: [nvidia-ufm, infiniband, telemetry, counters, ber]
---

## When to use

- After an alarm or a slow-transfer report, to see a port's error counters over the last hours: give
  `ports` the port names (`<node GUID>_<port number>`), e.g. both ends of a link, or a suspect port and
  a healthy one on the same leaf to compare.
- `start` (`-1h` by default; `-6h`, `-30min`, `2h` or an ISO time) and `end` (now by default) set the
  window; UFM keeps about a week. `attributes` picks other UFM telemetry counters (PortXmitWait,
  PortXmitDataExtended, PortRcvDataExtended, Symbol_BER, ...).

## What it tells you

- Per port and attribute: `first`, `last`, `min`, `max`, `delta` (last minus first), `samples` and the
  window's first and last sample times. `points` holds the last samples (up to the `maxPoints` setting).
- Counters (`SymbolErrorCounter`, `LinkDownedCounter`, `LinkErrorRecoveryCounter`, `PortRcvErrors`,
  `PortXmitWait`) only grow until someone clears them: read `delta` and the slope of `points`.
  `Effective_BER` is a ratio: read `last` and `max` (around 1e-15 is a clean NDR link; UFM warns from
  about 1e-12 and alarms from about 1e-9).
- A port missing from UFM's answer comes back with no attributes and a `not_found` task error.

## How to read the result

- `LinkDownedCounter` growing by one per flap and `SymbolErrorCounter` climbing on one port, while its
  neighbours stay flat, isolates a failing cable or transceiver to that link.
- Errors on both ends of a link point at the cable; errors on one end only can be that end's port or
  transceiver.

## What to try next

- `nvidia-ufm:nvidia-ufm-ports/get-port` for the port's state, cable and peer.
- `nvidia-ufm:nvidia-ufm-events/list-events` with `objectName` for the link down and up events in time.
