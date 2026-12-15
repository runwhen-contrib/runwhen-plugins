"""alertmanager_base: the alertmanager plugin's code, one copy per folder (every folder is self-contained).

client     one Alertmanager API v2 GET through curl, recorded and replayed like any CLI call
util       times, matchers and bounds (pure)
check      the connector's check: one cheap read per API family a rule names
alerts     alerts and alert groups, compact, filtered by matchers and state
silences   silences, read only
status     cluster, version, uptime, the running configuration and receivers
events     the alert.firing event: a state-diff poll keyed by fingerprint, and the webhook receiver
explore    api-get: one GET of an allow-listed /api/v2 read path
"""
