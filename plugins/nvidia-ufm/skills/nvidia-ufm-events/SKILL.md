---
name: nvidia-ufm-events
description: >-
  Read NVIDIA UFM alarms and events: list-alarms lists the fabric's open alarms (high BER, link down,
  module and switch faults) worst first, by severity, device or object type; get-alarm reads one by id;
  list-events reads the event log (link went down and up, BER, SM and fabric reports) newest first, by
  severity, object, type, category and time. Use for "what is UFM alarming on", "when did this port
  flap", or to explain a UFM alarm an event or ticket names.
runwhen:
  appliesTo:
    types: [nvidia-ufm]
  tags: [nvidia-ufm, infiniband, alarm, event, alert]
---

## When to use

- `list-alarms` answers "what is wrong in the fabric right now": an alarm stays open while its condition
  holds. `minSeverity: Major` keeps the serious ones; `device` (a system GUID) keeps one switch's or
  host's; `objectType` (IBPort, Port, Switch, Computer, Grid) one kind of object.
- `get-alarm` reads one alarm by its id (the `subject.key` of an `alarm.changed` event).
- `list-events` answers "what happened, and when": every event UFM logged, including the ones that
  cleared. `since: 2h` keeps the last two hours; `objectName` one port (`72b68d41e11c7048_8`) or system;
  `severity` exactly one severity, `minSeverity` that severity or worse.

## What each task tells you

- An alarm has `name` (UFM's event name: Link HW Error, Port BER exceeds threshold, ...), `severity`,
  `objectType`/`objectName`/`objectPath` (what and where: a port name and `Switch: <name> / <port>`),
  `systemName` (the switch or host in the path), `reason` (UFM's own sentence: the counter, threshold and
  delta, the peer), `eventCount` (how often the event happened while the alarm was open) and `timestamp`.
- An event has the same `name`, `severity`, object fields and `description`, with `category` (Fabric,
  Hardware, Fabric Notification, ...) and the time it happened. Times are RFC 3339 from UFM's clock.
- `bySeverity` and `byName` count the rows; `total` and `omitted` say whether the list was cut.

## How to read the result

- A BER alarm on a port, then link-down events on the same port a few minutes apart, is a cable or
  transceiver failing: the flaps follow the errors. `eventCount` on the link-down alarm counts the flaps.
- Link went down followed by Link went up a minute later is one flap; many in a row on one port is a link
  that will keep flapping until the cable is replaced or the port disabled.
- The nightly Fabric Health Report Info event is routine.

## What to try next

- `nvidia-ufm:nvidia-ufm-ports/get-port` with the alarm's `objectName` for the port's counters, BER,
  cable and peer.
- `nvidia-ufm:nvidia-ufm-telemetry/port-telemetry` on that port over a few hours to see when the errors
  began.
- `nvidia-ufm:nvidia-ufm-systems/get-system` with the alarm's `systemName` for the rest of the switch.
