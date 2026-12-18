---
name: mysql-connections
description: >-
  Sessions on a MySQL server. connections reports Threads_connected and
  Threads_running against max_connections, the high-water mark and aborted
  connections, sessions by account (user and client host) with how many are
  active, by command and state and by schema, and the longest-running
  statements. Use when clients get "Too many connections" (1040), a pool looks
  exhausted or leaking, connections pile up after a deploy or failover, or to
  see which applications and hosts use a database.
runwhen:
  appliesTo:
    types: [mysql]
  tags: [health, connections, sessions]
---

## When to use

Applications report connection errors or pool timeouts, `Threads_connected` climbs, a deploy
changed a pool size, or you need to know who uses this database. Run `connections`.

The task only reads, in a read-only session: performance_schema.global_status and
global_variables, information_schema.PROCESSLIST. Its own session is left out.

## What the task tells you

- `totals`: `connected` and `running` threads, `maxConnections` and `utilization`
  (connected / max_connections), `maxUsed` and `maxUsedAt` (the high-water mark since start),
  `abortedConnects` (failed logins and handshakes since start), `abortedClients`,
  `connectionsSinceStart`, `uptimeSeconds`, `waitTimeoutSeconds`.
- `byAccount`: sessions per `user` and client `host`, most first, with `active` (not sleeping),
  `longestActiveSeconds` and `longestIdleSeconds`.
- `byCommand` (command and state), `byDatabase` (default schema) and `longestRunning` (the ten
  longest-running statements, literals replaced by `?`).
- `visibility`: `own` when the account sees only its own sessions (no PROCESS), with a
  `permission_denied` error; the totals are still right.

## How to read the result

- `utilization` near 1 and `abortedConnects` rising: clients are being refused (1040). Look at
  `byAccount` for the pool that grew.
- Many sessions of one account with `active` near zero and a large `longestIdleSeconds`: an idle
  pool sized larger than it needs; harmless until it meets max_connections.
- Many sessions in one `state` (for example waiting for a lock): see `mysql:mysql-locks`.
- `abortedConnects` is cumulative; compare two runs to see whether it is growing now. A rotated
  password that a client still uses shows here (and in the server's error log as
  `Access denied`).
- A router or proxy in front of the server shows as one host for all of its clients.

## What to try next

- Long statements in `longestRunning`: `mysql:mysql-long-running-transactions/long-running`.
- Waiting sessions: `mysql:mysql-locks/lock-waits`.
- After a failover: `mysql:mysql-replication/replication-status` says whether this server is the
  primary or writer at all.
