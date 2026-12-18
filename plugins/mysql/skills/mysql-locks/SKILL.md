---
name: mysql-locks
description: >-
  InnoDB lock waits on a MySQL server. lock-waits lists every transaction
  waiting for a row or table lock, for how long, on which table, index and
  lock mode, who blocks it and its depth in the chain, and the root blockers
  (a long UPDATE scanning millions of rows, a session idle in transaction)
  with account, client host, transaction age, rows locked and modified and the
  statement. Use when queries hang or fail with "Lock wait timeout exceeded"
  (1205), point reads that should take milliseconds wait for seconds, or a
  batch or maintenance job seems to block an application.
runwhen:
  appliesTo:
    types: [mysql]
  tags: [health, locks, blocking]
---

## When to use

Reads or writes on one table are slow or time out with `ERROR 1205 (HY000): Lock wait timeout
exceeded`, an application's database time jumps with no load change, or someone ran a big
`UPDATE`/`DELETE` by hand or from a job. Run `lock-waits`: it names the transaction everything
waits for and who runs it, from where.

The task only reads, in a read-only session (`SET SESSION TRANSACTION READ ONLY`, every SELECT
under `max_execution_time`). It reads performance_schema and information_schema, never an
application table.

## What the task tells you

- `waiters`: one entry per waiting transaction, longest wait first: `pid` (the PROCESSLIST id),
  `user`, `host` (client host, without the port), `waitSeconds`, `lockTable` (`schema.table`),
  `lockIndex`, `lockType` (`RECORD` or `TABLE`), `lockMode` wanted (`S,REC_NOT_GAP` is a locking
  read, `X` a write), `statement`, `blockedBy` (transaction ids), `rootBlockers` and `depth`
  (1 when the waiter waits directly for a root blocker).
- `rootBlockers`: transactions others wait for that wait for nothing themselves, most waiters
  first: `pid`, `user`, `host`, `db`, `command` (`Query` running a statement, `Sleep` idle in
  transaction), `trxAgeSeconds`, `rowsLocked`, `rowsModified`, `lockMode` held, `statement`,
  `waiters` (direct) and `waitersIncludingChains`, and the `tables` the waits are on.
- `status`: `currentWaits` (Innodb_row_lock_current_waits), `waitsSinceStart`,
  `longestWaitMs` since start, `deadlocksSinceStart` and `lockWaitTimeoutSeconds`
  (innodb_lock_wait_timeout, how long a waiter waits before 1205).

Statements are shown with literals replaced by `?` (as performance_schema digests show them);
comments are kept, and often say who runs a script and why.

## How to read the result

Outputs are facts, not verdicts.

- `waiters.total: 0` means nothing waited when the query ran. Lock waits come and go; one
  snapshot says what is blocked now. A wait of a few milliseconds is normal.
- A root blocker with `command: Query`, a large `trxAgeSeconds` and `rowsLocked` in the millions
  is one statement that locks every row it reads until it commits: in REPEATABLE READ an
  `UPDATE ... JOIN` or `UPDATE ... WHERE` that scans a table locks all the rows it scans, not only
  the ones it changes. Everything that reads those rows with `FOR SHARE`/`FOR UPDATE`, or writes
  them, waits until it finishes. The slow query log only gets the statement when it ends: while
  it runs, this task and `mysql:mysql-long-running-transactions` are where it shows.
- A root blocker with `command: Sleep` is a client that opened a transaction and stopped. It
  holds its locks until it commits, rolls back or is killed.
- Waiters whose `waitSeconds` come close to `lockWaitTimeoutSeconds` are about to fail with 1205;
  an application with a shorter client timeout gives up earlier and may retry, adding waiters.
- Lists stop at `maxItems` (default 200); `truncated` and `omitted` say how many were left out.
- The task fails with a code, not an empty result: `permission_denied` (the account lacks PROCESS
  or SELECT on performance_schema), `unreachable`, `timeout`, `dependency` (performance_schema off,
  or no PyMySQL in the runtime).

## What to try next

- The root blocker's `user` and `host` say who runs it; its `statement` (and comments in it) often
  say what. Ask its owner to stop it, or end it with `KILL <pid>` (a change this skill does not
  make; it needs CONNECTION_ADMIN or the blocker's own account). Rolling back a transaction that
  modified millions of rows takes time and holds the locks while it runs.
- A job that runs a huge single-statement change: rerun it in small batches with a commit per
  batch, off-peak.
- See the transaction's history with `mysql:mysql-long-running-transactions/long-running` and
  the sessions behind it with `mysql:mysql-connections/connections`.
