# mysql

MySQL 8.0 (including InnoDB Cluster / Group Replication behind MySQL Router) and Aurora MySQL 3, read-only:
who is connected, who waits for whose locks, which transactions stay open, and which server a connection really
lands on.

| Kind | Name | What it does |
| --- | --- | --- |
| connector | `mysql` | Account and password (k8s-secret, runwhen-store) plus host, port, user, default schema and TLS mode; `check-permissions` reads SHOW GRANTS. Permission rules are MySQL privileges: `{privilege: PROCESS}`, `{privilege: SELECT, schema: performance_schema}` |
| discovery | `mysql` | The server the connection lands on (host, version, Group Replication or Aurora role, read-only) and one `schema` resource per application schema it serves |
| skill | `mysql-connections` | `connections`: Threads_connected/running against max_connections, sessions by account, command, state and schema, longest statements |
| skill | `mysql-locks` | `lock-waits`: InnoDB lock waits as blocking chains, root blockers with what they hold and who waits |
| skill | `mysql-long-running-transactions` | `long-running`: transactions open longer than `minDuration`, idle in transaction or running, rows locked, waiters |
| skill | `mysql-replication` | `replication-status`: role, read_only/super_read_only, Group Replication members and queues, routers' last check-in, async channels, Aurora replica lag |

## The account

A DBA creates a monitoring account; nothing else is needed:

```sql
CREATE USER 'runwhen_ro'@'%' IDENTIFIED BY '<password>';
GRANT PROCESS, REPLICATION CLIENT ON *.* TO 'runwhen_ro'@'%';
GRANT SELECT ON performance_schema.* TO 'runwhen_ro'@'%';
GRANT SELECT, EXECUTE ON sys.* TO 'runwhen_ro'@'%';
GRANT SELECT ON mysql_innodb_cluster_metadata.* TO 'runwhen_ro'@'%';   -- InnoDB Cluster only
```

No task reads an application table. Statement text is reported with literals replaced by `?`.

## How a task reaches the server

Every task runs `sh -c 'exec python3 -I "$MYSQL_QUERY_EXEC" "$@"' mysql <request JSON>`: the request holds the
task's fixed queries and timeouts; `lib/<pkg>/mysqlq.py` (its path in the call's environment) reads host, port,
user, password and TLS mode from the credential's environment and connects with PyMySQL. The session is made
`READ ONLY` and every SELECT runs under `max_execution_time` (the `statementTimeout` setting) before any query.

- Auth: caching_sha2_password (MySQL 8's default) and mysql_native_password (Aurora MySQL 3's default). A
  caching_sha2 account whose hash the server has not cached yet needs TLS for the first login: keep `sslMode:
  required` (the default) or `preferred`.
- TLS: the server certificate is not verified (a CA input comes later).
- Runtime: universal@1 1.3.0 or later ships PyMySQL. Older runtimes fail every task with `dependency`.

`mysqlq.py` speaks the SDK's fixture protocol itself (as linux-ssh's sshexec.py does), so `rwtask test` replays
recorded calls without PyMySQL or a credential.

## Develop

```
python -m pytest plugins/mysql/tests/unit -q
rwtask validate plugins/mysql
rwtask test connector-mysql --plugin-dir plugins/mysql     # also discovery-mysql and the four skills
```

Fixtures were recorded against rw-sut topology 217 (`experian-na-identity-decisioning`): fraudprod and farsprod
(InnoDB Cluster) and two Aurora MySQL clusters, in its healthy, `prod-fix-validation-long-transactions` and
`fars-router-stale-metadata-after-switchover` scenarios.
