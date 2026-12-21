---
name: investigate-splunk-alerts
description: For a Splunk alert, or an incident with a known start, read the notes about it and its alert-context before searching, then name the component at fault.
---

For a Splunk alert, `describe` its saved-search resource with `include: notes` and read those notes; if none, query `knowledge` (with `tags ~` when there are many) and read the ones about this alert. Say which you used. Then run `splunk:splunk-alerts/alert-context` once: `savedSearch` is the alert's exact name (one run covers alerts fired together); with no alert, give `triggerTime`. Read `signatures` (`lead` first), `steady` and `changes`. Follow up with `splunk:splunk-search/search` (`query`, absolute times). Name the faulty server, process or instance.
