---
name: splunk-hosts
description: >-
  List the hosts sending events to Splunk with when each was last heard from, quietest first, and show one host's
  events by index and sourcetype with an hourly (or finer) timeline. Use for "which hosts stopped logging", "when
  did this server go quiet", "is this host still sending", or "what does this host send where".
runwhen:
  appliesTo:
    types: [splunk]
  tags: [splunk, host, data-freshness]
---

## When to use

- A host or a group of hosts went quiet (a hung server, a dead forwarder, a network cut): `list-hosts` with
  `quietFor` (e.g. `10m`) lists the hosts whose last event is at least that old. Narrow with `index` or
  `nameContains`.
- One host's story: `host-activity` gives its events per index and sourcetype (with each one's last event) and a
  timeline of event counts per `span`, so the drop is visible.

## How to read the result

- `list-hosts` uses `| metadata type=hosts`, Splunk's per-host summary: `lastEvent` is the newest event time,
  `lastIndexed` when Splunk last indexed something from it, `eventCount` the events held in the window's buckets.
  Internal indexes are not counted, so a forwarder that only sends its own logs doesn't show.
- A host that stopped sending everything is quiet in every index; one that stopped one feed shows up only in
  `host-activity`'s `sources` (or `splunk:splunk-indexes/index-activity`).
- Timeline buckets with no events are missing rather than zero: a gap between buckets, or a last bucket well
  before now, is the silence.
- `quietSeconds` is measured from the task's run time.

## What to try next

- `splunk:splunk-search/search` for the host's last events before it went quiet
  (`index=... host=<host> | head 20`, or `| reverse` on a narrow window around `lastEvent`).
- `splunk:splunk-alerts/list-fired-alerts` for alerts that fired about it.
