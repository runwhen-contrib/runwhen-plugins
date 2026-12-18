---
name: mysql-replication
description: >-
  Role and replication of a MySQL server. replication-status says whether the
  server a connection lands on (directly, through a MySQL Router port, or an
  Aurora endpoint) is the primary or writer, its read_only and super_read_only,
  every Group Replication member's state, role and queues, when each MySQL
  Router last checked in with the InnoDB Cluster metadata, asynchronous
  channels and their errors, and Aurora replica lag. Use after a failover or
  switchover, when writes fail with "--super-read-only" (1290), replicas lag,
  or a router may be sending writes to the wrong member.
runwhen:
  appliesTo:
    types: [mysql]
  tags: [health, replication, failover]
---

## When to use

Writes fail with `ERROR 1290 (HY000): The MySQL server is running with the --super-read-only
option`, a switchover or failover just happened, reads return stale data, or replicas lag. Run
`replication-status` on the connection the application uses: a MySQL Router read-write port or an
Aurora cluster endpoint is answered by whichever server it lands on, and that is what this task
reports.

The task only reads, in a read-only session: server variables, performance_schema's replication
tables, information_schema.REPLICA_HOST_STATUS on Aurora, and the InnoDB Cluster metadata's
`routers` table where the account may read it.

## What the task tells you

- `server`: the `hostname` actually reached, `role` (`primary`/`secondary` in a group,
  `writer`/`reader` on Aurora, `replica` with an asynchronous channel, else `read-only` or
  `standalone`), `readOnly`, `superReadOnly`, `version`, `auroraVersion`.
- `groupReplication` (InnoDB Cluster, else null): `primary` (the member(s) in role PRIMARY),
  `online` of `total`, `thisMember` (this server's own role and state) and `members` with
  `host`, `state` (`ONLINE`, `RECOVERING`, `UNREACHABLE`, `ERROR`), `role`, `applierQueue` and
  `certifierQueue`.
- `routers` (InnoDB Cluster, where readable): each MySQL Router's `address`, `version`,
  `lastCheckIn` and `sinceCheckInSeconds`. A router checks in while its metadata cache works.
- `channels`: asynchronous replication channels (Group Replication's own are left out) with
  receiver and applier state and the last error.
- `auroraReplicas` (Aurora, else null): every instance with `writer` and `lagMs`.

## How to read the result

- `server.role: secondary` with `superReadOnly: true` on a connection that should take writes,
  while `groupReplication.primary` names another member: the path to the server is wrong, not
  the cluster. A MySQL Router whose `sinceCheckInSeconds` is hours old has stopped refreshing its
  metadata (often its metadata account's password changed) and keeps sending the read-write port
  to the member that was primary when it last could read the metadata.
- A member `UNREACHABLE`: the group cannot reach it (a stalled VM, a network cut). With a majority
  unreachable the group blocks writes.
- `applierQueue` growing on a secondary: it applies more slowly than the primary commits (a large
  transaction, slow storage).
- Aurora `lagMs` is normally tens of milliseconds; seconds means the reader is behind.

## What to try next

- Router on stale metadata: restart or re-bootstrap the router with working metadata
  credentials, then reconnect the applications (changes this skill does not make).
- Writes refused on a secondary reached directly: point the application at the primary or the
  router's read-write port.
- Sessions on the wrong member: `mysql:mysql-connections/connections` on that connection shows
  who is connected there.
