---
name: splunk-search
description: >-
  Run one read-only SPL search in Splunk and read its results: raw events (index=payments error | head 20),
  counts over time (| timechart), | stats by host, | tstats over indexed fields, | metadata. Use to look at logs,
  count errors, find when something started or stopped, or explore what an index holds when no other Splunk skill
  fits. Commands that write, send or run scripts are refused.
runwhen:
  appliesTo:
    types: [splunk]
  tags: [splunk, search, logs, spl, explore]
---

## When to use

- Logs and counts: `index=cards_auth_prod sourcetype=... resp_code=91 | stats count by dest`, `| timechart span=5m count by host`.
- When something started or stopped: `| tstats count where index=hsm_prod by _time span=5m host` is fast because it
  reads only indexed fields (index, host, source, sourcetype, _time).
- Exploring an index before writing a narrower search: `index=mqprod | head 20`, `| metadata type=sourcetypes index=mqprod`,
  `index=mqprod | fieldsummary`.
- The fallback when no other Splunk skill fits the question.

## Inputs

- `query`: SPL. A query that doesn't start with `|` gets `search ` in front, as in Splunk Web. Always name the index:
  without one, Splunk searches only the role's default indexes.
- `earliest` / `latest`: Splunk time modifiers (`-15m`, `-24h@h`, `@d`, `now`), epoch seconds or an ISO time. Keep
  the window as narrow as the question allows; wide windows over raw events are slow.
- `maxResults`: rows returned (default 100). For more than a few hundred rows, aggregate in SPL instead.

## How to read the result

- `results` are Splunk's rows with string values (`_time` is ISO 8601, `_raw` the event text); `fields` the column
  order. `truncated` means there were more rows than `maxResults` (or than the answer size allows).
- `messages` carry Splunk's notes: a WARN about an unknown index or a field it couldn't find usually means the
  search is wrong, not that nothing happened.
- No rows from a correct search means no matching events in the window, or that the role can't read the index.
- `invalid_input` with Splunk's message for SPL Splunk rejects; refused commands: collect, outputlookup, outputcsv,
  sendemail, sendalert, delete, script/run, dump, rest, dbxquery, ServiceNow commands.

## What to try next

- `splunk:splunk-hosts/list-hosts` for which hosts went quiet, `splunk:splunk-indexes/index-activity` for which
  sources of an index stopped.
- `splunk:splunk-alerts/list-fired-alerts` for what Splunk itself alerted on, and
  `splunk:splunk-saved-searches/get-saved-search` for an alert's SPL to re-run here with a different window.
