---
name: linux-ssh-infiniband
description: >-
  InfiniBand on a host over SSH: every HCA port's state, rate and LIDs (ibstat), its error counters
  (perfquery), its physical layer from NVIDIA mlxlink (effective and raw BER, FEC, symbol errors,
  link downs, the cable module's per-lane RX power, the eye), and an opt-in ibdiagnet sweep of the
  whole fabric (links, SM, port counters and BER on every switch and HCA). Use for slow RDMA or
  NCCL/NIXL transfers between GPU servers, a port that flaps, a UFM or Prometheus alert about
  symbol errors or BER, a suspect cable or transceiver, or a rail that is down.
runwhen:
  appliesTo:
    types: [linux-ssh/host, linux-ssh]
  tags: [infiniband, rdma, network, mlxlink, ibdiagnet, linux-ssh]
---

## When to use

- KV-cache, NCCL or storage transfers between GPU servers got slower without errors, or only
  traffic over one rail is slow.
- UFM or an alert reports high BER, symbol errors or a link going down on a host's HCA.
- After recabling or replacing a transceiver: a record that every rail is Active at full rate
  with clean counters and a healthy BER.
- Before blaming one port: a fabric-wide view of which links and switches report errors
  (`run-ibdiagnet`).

Run it on the GPU server's host resource, or on a single-host connection. On a host without
InfiniBand tools the tasks fail with `dependency`. perfquery, mlxlink and ibdiagnet run as root.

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

- `get-ib-port-phy`: mlxlink's view of each InfiniBand port (or `ca: mlx5_3`), as root: `state`,
  `speed` (IB-NDR ...), `width`, `fec` (the active FEC mode), mlxlink's own `recommendation`;
  `counters`: `effectivePhysicalBer` (after FEC: what the application sees; 0 when mlxlink prints
  `15E-255`, no errors), `rawPhysicalBer` and `rawPhysicalErrorsPerLane` (before FEC), symbol
  errors, link down and link error recovery counters; `module`: the cable or transceiver (type,
  vendor part and serial number, firmware, temperature, per-lane RX/TX power and bias current);
  `eye: true` adds the per-lane eye opening. `aboveMax` names what is above `maxEffectiveBer`
  (1E-12), `maxRawBer` (1E-8) and the counter settings; `lowRxPowerLanes` the lanes under
  `minRxPowerDbm` (-5 dBm).
- `run-ibdiagnet` (only when an admin turned on the `fabricSweep` setting): one ibdiagnet run from
  this host over the whole fabric. It writes its report files on the host, in a private directory
  it creates with `mktemp -d /tmp/runwhen-ibdiagnet.XXXXXXXXXX` and removes afterwards (`removed`
  says it did). It returns each stage's warning and error counts, the fabric's size, the master SM
  and every issue: the port (`node`, `lid`), the counter, its value and threshold (`check: Value`
  is the counter's total, `Diff` its growth during the run's two samples a second apart), or the
  effective and raw BER. `cableInfo: true` also checks every cable (slower). It never clears
  counters (`--pc`).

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
- A failing optic or dirty connector shows in `get-ib-port-phy` on one lane: low RX power on that
  lane, its raw errors far above the others, a closed eye (low physical grade), and an effective
  BER above 1E-12 with mlxlink recommending to clean, reseat or replace the module. A link whose
  effective BER is 0 but whose raw BER is high is still corrected by FEC: watch it.
- `run-ibdiagnet` sees both ends of a link: the same counters on the HCA port and on the switch
  port it connects to (`osl1-r07-ibl01/P8`) say which cable it is. A `Diff` issue means the
  counter is still climbing now; a `Value` issue alone may be old (counters count since the last
  clear).

## What to try next

- `linux-ssh:linux-ssh-explore/run-command` for `ibstatus`, `ibdev2netdev` (which netdev is
  which HCA), `ibv_devinfo -v`, `perfquery -x -C mlx5_3 -P 1` (the 64-bit data counters) or
  `mlxlink -d mlx5_3 -p 1 --show_ber_monitor` / `--show_fec` (asRoot). ibdiagnet is not allowed
  there: use `run-ibdiagnet`.
- `linux-ssh:linux-ssh-gpu/list-gpus` when the fabric looks clean but a GPU server is slow.
