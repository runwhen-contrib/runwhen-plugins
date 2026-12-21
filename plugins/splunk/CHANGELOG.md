# Changelog

## 0.5.0

From seven tickets worked on 0.4.0 across three rw-sut estates (Splunk-only card processing, an identity estate
on EKS, a Kubernetes shop): what the agent missed that `alert-context` could have shown, and the calls it got wrong.

- `splunk-alerts/alert-context`:
  - New section `changes`: rare lines with a change word (deploy, release, restart, upgrade, switchover, job,
    configuration, CHG) from the baseline's start to the window's end, at most once per host, oldest first. A
    release, a switchover or a batch job started by hand logs at INFO, which the warning and error search never
    reads.
  - New section `steady`: warning and error signatures on the hosts the new signatures name that were already in the
    baseline at about the same rate. A fault older than the baseline window (a credential rotated hours ago) logs
    the same before and during the incident, so it was never new or surging. `startedBeforeSpan` marks one that was
    already logging when the searched span began.
  - Each signature has `surgeStart`, the first minute counting at least five times its baseline rate. A surge's
    `firstSeen` is often a line at its usual rate.
  - The three signatures that began earliest are always returned (`lead`), however few lines they have; before, a
    root cause logged once could fall past `maxSignatures`.
  - A JSON line's signature is its level, logger and message; its first characters were the same timestamp and
    version in every line. Words with a digit in them (order numbers, host numbers) become one token, so a job's
    runs share a signature.
  - Inputs `earliest` and `latest`: an absolute window, overriding `before`/`after`. Relative times are refused.
  - `savedSearch` is optional: without it the task returns the context of `triggerTime` (or of `latest`, or now),
    for an incident no alert names.
  - The baseline window is at most two hours. Each search gets Splunk's `max_time` (finalized results are
    `partial`), and a search that fails or times out leaves its section with the error while the rest is returned
    (status partial), where a timeout used to fail the whole task. `searchTimeout` defaults to 90 s; the task's
    timeout is 480 s.
- Discovery: a saved search whose name holds anything but letters, digits and `_.-~` is named by a readable slug and
  a short hash of its name (`PROD - ISS - Auth decline percentage alert - Clients ALL` ->
  `prod-iss-auth-decline-percentage-alert-clients-all-a2420a`), not percent-encoded. papi encoded the `%` again
  (`prod%2520-%2520iss...`), so agents could not find the alert's resource with `name ~`; one spent nine queries
  on it. Such saved searches get new resource paths on the next discovery (the old ones are removed); notes linked
  to the old paths need re-linking. Plain names (`EMEA_UK_ISS_NoAuths_10min`), indexes and hosts keep theirs.
- Rule `investigate-splunk-alerts`: names `alert-context`'s inputs and `splunk-search/search`'s `query`; one run
  covers alerts that fired together; without an alert, `triggerTime`; read `signatures` (`lead` first), `steady`
  and `changes`; absolute times only in follow-up searches; when no note is linked, query `knowledge` and read only
  the notes about this alert (an unrelated note set the first searches of a ticket it had nothing to do with).

## 0.4.0

- `splunk-alerts/alert-context`: one call sets an alert up for triage. It returns:
  - the saved search (SPL, dispatch window, schedule, trigger condition, indexes);
  - its newest unexpired trigger, or `triggerTime`;
  - an absolute incident window around the trigger;
  - the rows behind the alert: the triggering job's results, or its SPL re-run over its dispatch span once the job
    is gone;
  - the warning and error signatures new in the window, or at least five times their rate in the four windows
    before it. They are listed by index, sourcetype and host, with first-seen times and a sample line.
  - Needs the `search` and `schedule_search` capabilities, which the plugin's other tasks already need.
- Rule `investigate-splunk-alerts`, the plugin's first. For a Splunk alert it tells the agent to:
  - read the notes linked to the alert's saved-search resource (`describe` with `include: notes`) before
    searching, and fall back to a narrowed `knowledge` query only when none are linked, so the lookup stays cheap
    as a workspace's notes grow;
  - run `alert-context` with its `savedSearch` input;
  - search with absolute times;
  - name the component at fault rather than where the symptom is counted.
  - Unscoped, because papi matches a rule's `appliesTo` against the agent's own connections, and a desk agent
    lists only its desk's. Admins can disable it.

## 0.3.0

- Breaking: auth method `password` reads the keys `username` and `password` in place of one key, `credentials`,
  holding `<username>:<password>`. That one key was a workaround for papi holding one secret key per plugin
  connection; papi has taken per-field credential references since 468-platform#4567. Re-point an existing
  connection's reference at a Secret (or RunWhen store entries) with the two keys. The environment the auth script
  writes is unchanged, so tasks and fixtures are too. `token` is unchanged.

## 0.2.0

- Declare the alert subject and its existing event identity field (`savedSearch`) for the conversation v2 SDK. No permission changes.
- Auth methods accept a Kubernetes Secret or the RunWhen store (the retired vault and file stores are removed).

## 0.1.0

- New plugin for Splunk Enterprise and Splunk Cloud (management REST API).
- Connector `splunk`: credential type `splunk/api` (`SPLUNK_URL`, `SPLUNK_AUTHORIZATION`, `SPLUNK_VERIFY_TLS`), auth
  methods `token` (an authentication token, key `token`, sent as Bearer) and `password` (key `credentials` holding
  `<username>:<password>`, sent as Basic), each with the `managementUrl` and `verifyTls` inputs. Permissions are Splunk capabilities
  (`{capability: search}`); `check` reads the identity's capabilities from `authentication/current-context`.
- Discovery: `index`, `saved-search` (named by its percent-encoded name) and `host` (hosts that sent events within
  `hostWindow`), with `searches` and `sends_to` edges, every 30 minutes; `maxItems`, `discoverHosts`, `hostWindow` and
  `searchTimeout` settings.
- Event `alert.fired` (subject `alert`, keyed by saved search): a poll of triggered alerts every minute emits
  `created`, `updated` and `closed`. Match fields: savedSearch, app, owner, severity.
- Read-only skills: `splunk-search` (search, the explore task), `splunk-alerts` (list-fired-alerts,
  get-alert-results), `splunk-saved-searches` (list-saved-searches, get-saved-search), `splunk-indexes`
  (list-indexes, index-activity) and `splunk-hosts` (list-hosts, host-activity).
- Capabilities used: search, get_metadata, schedule_search (all in Splunk's default `user` role).
