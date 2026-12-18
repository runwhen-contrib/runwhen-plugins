---
name: splunk-indexes
description: >-
  List Splunk's indexes (event counts, size, earliest and latest event, retention) and see what feeds one index:
  each host, sourcetype or source with its event count and when it last sent, quietest first. Use for "where is the
  data for X", "is this index still getting data", or "which source of this index stopped".
runwhen:
  appliesTo:
    types: [splunk]
  tags: [splunk, index, data-freshness]
---

## When to use

- Where data lives: `list-indexes` (filter with `nameContains`; `includeInternal` adds _internal, _audit, ...).
- Whether an index is still fed, and by what: `index-activity` with `index` and `by` host, sourcetype or source.
  Items come quietest first, so a host or feed that stopped is at the top; `quietFor` (e.g. `15m`) keeps only those
  silent at least that long.

## How to read the result

- `latestEvent` in `list-indexes` is the newest event time Splunk holds for the whole index; one quiet source can
  hide behind busy ones, which `index-activity` shows.
- `quietSeconds` is the time since that item's last event. Compare it with how often the source normally sends: a
  batch feed every hour is fine at 50 minutes, a syslog stream is not at 5.
- `index-activity` uses `| tstats` over indexed fields only, so it is fast even over days. An item missing entirely
  sent nothing within `since`; widen `since` to see when it last did.
- Event times are the events' own timestamps: a source with a skewed clock can look quiet or in the future.

## What to try next

- `splunk:splunk-hosts/host-activity` for one host across every index, with a timeline.
- `splunk:splunk-search/search` to read the last events of a quiet source (`index=... host=... | head 20`).
