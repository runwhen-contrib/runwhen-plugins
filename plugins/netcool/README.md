# Netcool/OMNIbus

Connects RunWhen to an IBM Tivoli Netcool/OMNIbus ObjectServer through its HTTP REST interface
(`/objectserver/restapi`): agents read the event list (alerts.status) and react when alerts appear, escalate,
clear or are deleted. Nothing in this plugin writes to the ObjectServer.

## Connect

1. Turn on the ObjectServer's HTTP interface: `NRestOS.Enable: TRUE` plus `NHttpd.SSLEnable`/`NHttpd.SSLListeningPort`
   (or `NHttpd.EnableHTTP`/`NHttpd.ListeningPort`) in its properties file, then restart it.
2. Create a read-only ObjectServer user: a role with SELECT on alerts.status, alerts.journal and alerts.details,
   a group with that role, and the user in that group only.
3. Store the user under the keys `username` and `password` in a Kubernetes Secret, a Vault path or a file.
4. Create a connection with the `basic` method, the interface URL (scheme, host and port only:
   `https://netcool.example.com:8080`; the plugin adds `/objectserver/restapi`) and, optionally, the
   ObjectServer's name (`NCOMS`). The check reports SELECT on each table granted or denied.

## What it adds

| Kind | Name | What |
|---|---|---|
| connector | `netcool` | Basic-auth connection; `check` proves SELECT per table with a zero-row read and names the ObjectServer that answered |
| event | `alert.changed` | `created`, `updated` (severity or acknowledgement), `closed` (cleared) and `deleted`, polling alerts.status by StateChange every minute |
| event | `alert.escalated` | `created` when an open alert's severity rises |
| skill | `netcool-alerts` | `list-alerts` (by severity, node, alert group, manager, location, Summary, acknowledgement, recency), `get-alert` (by Serial, key or Identifier, every column) |
| skill | `netcool-explore` | `query-table`: one GET of an allow-listed ObjectServer table with filter, collist and orderby (explore task) |

There is no discovery: alerts are high-cardinality and churn by the minute, and the ObjectServer holds no
inventory of nodes. Skills apply to the connection.

## Develop

```
rwtask validate plugins/netcool
python -m pytest plugins/netcool/tests/unit -q
rwtask test connector-netcool --plugin-dir plugins/netcool     # also event-netcool-alert, event-netcool-alert-escalated, netcool-alerts, netcool-explore
```

Fixtures named `sut-*` were recorded against rw-sut topology 212 (a simulated ObjectServer NCOMS relaying Zabbix
alerts); the others are hand-written from IBM's documentation, which each file's header says.
