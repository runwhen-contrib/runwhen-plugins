# Zabbix

Connects RunWhen to a Zabbix server through its API (JSON-RPC 2.0, Zabbix 6.4 or later): agents read
problems and trigger events, hosts, items with their history and trends, and react to problems as they
are raised, acknowledged and resolved. Nothing in this plugin writes to Zabbix.

## Connect

1. In Zabbix, create a user role with user type User, API access enabled and the allow list `*.get`; a
   user group with Read on the host groups RunWhen should see; and a user in that group with that role.
2. Create an API token for that user (Users › API tokens) and store it under the key `token` in a
   Kubernetes Secret, a Vault path or a file. (Or store the user's `user` and `password` and use the
   `password` method, which logs in with user.login on every task.)
3. Create a connection with the `api-token` method, the frontend URL (scheme and host only,
   `https://zabbix.example.com`) and, on package installs, `apiPath: /zabbix/api_jsonrpc.php`. The check
   reads the user's role and reports each API method granted or denied.

Zabbix 6.0 and older are not supported in 0.1.0: they do not read the `Authorization: Bearer` header.

## What it adds

| Kind | Name | What |
|---|---|---|
| connector | `zabbix` | API token or user.login connection; `check` reads the role (user.checkAuthentication, role.get) and falls back to one read per method |
| discovery | `zabbix` | `host-group` and `host` resources named by groupid and hostid, with `member_of` edges |
| event | `problem.changed` | `created`, `updated` (acknowledged, messaged, severity changed, suppressed), `closed` and `deleted`, by polling every minute |
| skill | `zabbix-problems` | `list-problems`, `get-problem` (trigger, items, acknowledgements), `list-events` |
| skill | `zabbix-hosts` | `find-hosts`, `get-host` (interfaces, availability, maintenance, open problems) |
| skill | `zabbix-items` | `find-items` (last values), `get-history`, `get-trends` |
| skill | `zabbix-explore` | `api-call`: one allow-listed read method with any parameters (explore task) |

## Develop

```
rwtask validate plugins/zabbix
python -m pytest plugins/zabbix/tests/unit -q
rwtask test connector-zabbix --plugin-dir plugins/zabbix     # also discovery-zabbix, event-zabbix-problem, zabbix-problems, ...
```

Fixtures named `sut-*` were recorded against rw-sut topology 212 (a simulated Zabbix 6.4 server, system
`zabbix-emea`); the others are hand-written from Zabbix's documentation, which each file's header says.

## Not yet verified against a live Zabbix server

The fixtures cover these from the vendor's documentation; a real system may differ.

- The lookup path (user.checkAuthentication + role.get) and its exact verdicts, on 6.4, 7.0 and 7.2+.
- `denied` verdicts from a narrower role (allow list without history.get), and a User-type role's view of
  role.get.
- A pre-6.4 server's error (fixture is hand-written).
- `updated` from real acknowledgements; `closed` via problem.get recent and via event.get after the OK
  display period; `deleted` after housekeeping.
- trend.get shapes and ordering; host.get `tags` filter.
- Session growth with the password method on a busy runner.
