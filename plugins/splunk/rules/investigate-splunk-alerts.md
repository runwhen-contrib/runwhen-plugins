---
name: investigate-splunk-alerts
description: For a Splunk alert, read the notes about it and the alert's context before searching, then name the component at fault.
---

For a Splunk alert, first `describe` its saved-search resource with `include: notes` and read the notes listed. If none are, query `knowledge`, narrowed with `title ~` or `tags ~` when there are many. Check them against today's data; say which you used. Then run `splunk:splunk-alerts/alert-context` with `savedSearch` set to the alert's exact name, and search with absolute times. Name the component at fault, often a new signature on one host or the earliest, down to the server, process or instance.
