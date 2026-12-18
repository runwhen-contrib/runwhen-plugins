---
name: mysql-long-running-transactions
description: >-
  Long-running transactions and statements on a MySQL server. long-running
  lists every InnoDB transaction open longer than minDuration (default 60s),
  oldest first, with account, client host, schema, whether it is running a
  statement or idle in transaction, rows locked and modified, and how many
  sessions wait for its locks, plus the statements that have run that long.
  Use when locks pile up, undo history grows, replicas lag after a big write,
  or a batch, migration or support script may be holding a transaction open in
  production.
runwhen:
  appliesTo:
    types: [mysql]
  tags: [health, transactions, queries]
---

## When to use

Something holds rows for minutes: application reads time out in bursts, a replica falls behind
after a large write, `History list length` keeps growing, or a person or a cron job is known to
run maintenance SQL. Run `long-running` (input `minDuration`, default `60s`; `0s` lists every open
transaction).

The task only reads, in a read-only session, from information_schema.INNODB_TRX, PROCESSLIST and
performance_schema.data_lock_waits. Its own session is left out.

## What the task tells you

- `transactions`: oldest first, each with `trxId`, `state` (`RUNNING` or `LOCK WAIT`), `started`
  and `ageSeconds`, `pid`, `user`, `host`, `db`, `command` and `idleInTransaction` (the session
  is in `Sleep` with the transaction open), `threadState` and `operation` (what InnoDB is doing:
  `updating or deleting`, `fetching rows`), `rowsLocked`, `rowsModified`, `tablesLocked`,
  `isolation`, `readOnly`, `waitingSeconds` (it waits for a lock itself), `blockingWaiters` (how
  many lock requests wait for it) and `statement` (literals replaced by `?`).
- `statements`: statements running at least `minDuration`, longest first, with session and
  `statement`.

## How to read the result

- One transaction with `rowsLocked` in the millions and `blockingWaiters` above zero is the
  classic production incident: a single large `UPDATE`/`DELETE` holding row locks for its whole
  run. `operation` and `statement` show what it is doing; comments in the statement often name a
  ticket or script. MySQL writes it to the slow log only when it finishes.
- `idleInTransaction: true` with a large `ageSeconds`: a client (often a pool connection or an
  interactive session) left a transaction open. Its locks and its read view stay until it ends.
- `readOnly: true` transactions hold no row locks but keep old row versions alive (undo history).
- An empty list at `minDuration: 60s` with lock waits still reported by `mysql:mysql-locks`
  means the blockers are short transactions in a hot spot, not one long one.
- Lists stop at `maxItems`; `truncated` and `omitted` say how many were left out.

## What to try next

- Find the session's owner from `user` and `host`; `mysql:mysql-locks/lock-waits` shows who
  waits for it. Ending it (`KILL <pid>`) is a change this skill does not make, and the rollback of
  a transaction that modified many rows takes time.
- Recurring at the same minute of the hour: look for a scheduled job on the client host.
