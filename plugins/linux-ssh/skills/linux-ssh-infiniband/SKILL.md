---
name: linux-ssh-infiniband
description: >-
  InfiniBand ports on a host over SSH (rdma-core's ibstat and perfquery): every HCA port's state,
  physical state, rate, LIDs and link layer, and its error counters (symbol errors, link error
  recoveries, link downs, receive errors, discards) against thresholds. Use for slow RDMA or
  NCCL/NIXL transfers between GPU servers, a port that flaps, a UFM or Prometheus alert about
  symbol errors or BER, or a rail that is down.
runwhen:
  appliesTo:
    types: [linux-ssh/host, linux-ssh]
  tags: [infiniband, rdma, network, linux-ssh]
---

## When to use

- KV-cache, NCCL or storage transfers between GPU servers got slower without errors, or only
  traffic over one rail is slow.
- UFM or an alert reports high BER, symbol errors or a link going down on a host's HCA.
- After recabling or replacing a transceiver: a record that every rail is Active at full rate
  with clean counters.

Run it on the GPU server's host resource, or on a single-host connection. On a host without
InfiniBand tools the tasks fail with `dependency`.

## What each task tells you

- `list-ib-ports`: every port of every HCA (`mlx5_0` ...), with `state` (Active, Down, Init,
  Armed), `physicalState` (LinkUp, Polling, Disabled, ...), `rateGbps`, base and SM LID, port
  GUID and `linkLayer` (InfiniBand, or Ethernet for a BlueField's host ports). `notActive` names
  the InfiniBand ports that are not Active/LinkUp; `rateBelowExpected` those slower than the
  `expectedRateGbps` setting (off by default; 400 for NDR). `ca: mlx5_3` narrows it to one HCA.
- `get-ib-port-counters`: perfquery's PortCounters for each InfiniBand port, as root.
  `aboveMax` names the error counters above their setting (`maxSymbolErrors` 10,
  `maxLinkErrorRecovery` 0, `maxLinkDowned` 0, `maxRcvErrors` 10, `maxOtherErrors` 0);
  `saturated` the counters stuck at their width's maximum (SymbolErrorCounter 65535,
  LinkDownedCounter 255), which then only say "at least this many".

## How to read the result

- The counters count since they were last reset (by an admin or UFM; this skill never resets
  them). One reading says "there were errors"; two readings a few minutes apart say whether they
  are still climbing. Compare one port with its siblings on the same host.
- SymbolErrorCounter climbing with LinkErrorRecoveryCounter and LinkDownedCounter above 0, or a
  port caught `Down`/`Polling` between readings: a failing cable or transceiver on that rail
  (the switch side of the same link shows the same). Traffic retransmits rather than fails, so
  the symptom is latency, not errors.
- PortRcvErrors without symbol errors point at the far end or at congestion; PortXmitDiscards
  and PortXmitWait at congestion rather than the physical link.

## What to try next

- `linux-ssh:linux-ssh-explore/run-command` for `ibstatus`, `ibdev2netdev` (which netdev is
  which HCA), `ibv_devinfo -v`, or `perfquery -x -C mlx5_3 -P 1` (the 64-bit data counters).
- `linux-ssh:linux-ssh-gpu/list-gpus` when the fabric looks clean but a GPU server is slow.
