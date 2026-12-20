# Splunk

Connects RunWhen to Splunk Enterprise or Splunk Cloud through the management (REST) API: agents run read-only SPL
searches, read the alerts Splunk triggered and the rows behind them, check how saved searches ran, and find hosts or
feeds that went quiet; Splunk's triggered alerts can start agent runs. Nothing in this plugin writes to Splunk.

## Connect

1. In Splunk Web, create a role for RunWhen (Settings › Roles › New Role) that inherits `user` (it carries `search`,
   `get_metadata` and `schedule_search`), add the indexes RunWhen may search plus `_internal`, and give it no write
   capability. Create a service user with only that role.
2. Either create an authentication token for that user (Settings › Tokens; token authentication is off by default
   in Splunk Enterprise, so enable it first) and store it under the key `token`, or store
   the user's name and password under the keys `username` and `password`, in a Kubernetes Secret or the RunWhen
   store.
3. Create a connection with the `token` (or `password`) method and the management URL, scheme, host and port only
   (`https://splunk.example.com:8089`). Set `verifyTls` to false only while splunkd still serves its default
   self-signed certificate. The check reports each capability granted or denied.

## What it adds

| Kind | Name | What |
|---|---|---|
| connector | `splunk` | Token or Basic connection; `check` reads the identity's roles and capabilities (`authentication/current-context`) |
| discovery | `splunk` | `index`, `saved-search` and `host` resources; `searches` (saved search to index) and `sends_to` (host to index) edges |
| event | `alert.fired` | `created`, `updated` and `closed` by polling Splunk's triggered alerts every minute |
| skill | `splunk-search` | `search`: one read-only SPL search, results bounded (explore task) |
| skill | `splunk-alerts` | `alert-context` (one alert, or one moment without an alert, set up for triage: SPL, trigger, absolute window, its rows, the warning and error signatures new or surging around it by host with when each began, the errors already steady on those hosts, and the rare change lines around it), `list-fired-alerts`, `get-alert-results` |
| skill | `splunk-saved-searches` | `list-saved-searches`, `get-saved-search` (definition and scheduler runs) |
| skill | `splunk-indexes` | `list-indexes`, `index-activity` (what feeds an index, quietest first) |
| skill | `splunk-hosts` | `list-hosts` (when each host last sent), `host-activity` (one host by index, sourcetype and time) |
| rule | `investigate-splunk-alerts` | For a Splunk alert (or an incident with a known start): read the notes linked to its saved search, or only matching ones, run `alert-context` once and read its signatures, steady errors and changes, search with absolute times, name the component at fault. Workspace admins can disable it |

Searches go through `POST /services/search/v2/jobs` (exec_mode=oneshot): current Splunk turns the v1 search
endpoints off by default. The search task refuses commands that write or act (`collect`, `outputlookup`,
`sendemail`, `delete`, `script`, `rest`, ...); macros expand on the server and can't be checked, so the role is the
real fence.

## Develop

```
rwtask validate plugins/splunk
python -m pytest plugins/splunk/tests/unit -q
rwtask test connector-splunk --plugin-dir plugins/splunk     # also discovery-splunk, event-splunk-alert, splunk-search, ...
```

Fixtures named `sut-*` were recorded against rw-sut topology 214 (a simulated Splunk Enterprise 9.3 search head over
a card-processing estate); the others are hand-written from Splunk's REST API reference, which each file's header
says.

## Not yet verified against a live Splunk

- The check against a real `authentication/current-context` and a narrower role (`denied` verdicts are recorded
  against the SUT's `user` role only).
- Splunk Cloud's management endpoint (allow-listing and port 8089 access), LDAP or SAML users with the `password` method.
- A 403 from a role that may not list saved searches (hand-written), and SPL errors (hand-written 400s).
- The discovery sync push to a real platform (`RW_SYNC_CREDENTIAL`).
