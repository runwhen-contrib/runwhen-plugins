# Changelog

## 0.1.0

- New plugin: MySQL 8.0 and Aurora MySQL 3 over PyMySQL, read-only. The `mysql` connector (`password` method:
  host, port, user, default schema and TLS mode; caching_sha2_password and mysql_native_password) with
  `check-permissions` (SHOW GRANTS against global and schema privileges), discovery of the server and its
  application schemas, and four skills: `mysql-connections/connections`, `mysql-locks/lock-waits`,
  `mysql-long-running-transactions/long-running` and `mysql-replication/replication-status` (Group Replication,
  MySQL Router check-ins, asynchronous channels, Aurora replicas).
- Needs universal@1 1.3.0 or later (PyMySQL); on an older runtime every task fails with `dependency`.
