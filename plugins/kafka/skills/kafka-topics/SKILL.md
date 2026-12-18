---
name: kafka-topics
description: >-
  Kafka topic partitions, leaders and in-sync replicas, read with Kafka's own kafka-topics.sh --describe in a broker
  pod: per topic its partition count, replication factor and config overrides, and per partition the leader,
  replicas and ISR, flagged where a partition is under-replicated, has no leader, or is led by a broker other than
  its preferred one. Use after a broker restart or upgrade, when producers or consumers report leader or
  NotEnoughReplicas errors, or to rule the brokers out. Never changes anything.
runwhen:
  appliesTo:
    types: [kubernetes/statefulset]
    labels: { app.kubernetes.io/name: "kafka" }
  tags: [kafka, topics, partitions, isr, replication, brokers]
---

## When to use

To answer "are the brokers and partitions healthy?": after a rolling restart, upgrade or node loss, when clients log
`NotLeaderOrFollower`, `NotEnoughReplicas` or timeouts, or to rule Kafka itself out when consumers misbehave. The
target is the Kafka StatefulSet.

## What each task tells you

- `topic-partitions`: every topic (or `topic`; internal topics only with `includeInternal`), with
  `underReplicated`, `leaderless` and `notOnPreferredLeader` counts per topic and overall, `leadersPerBroker`,
  `brokersLeadingNothing`, `isrReordered`, and each partition's leader, replicas and ISR.

## How to read the result

- `underReplicated` > 0: a replica fell out of the ISR (a broker down or behind). `leaderless` > 0: the partition is
  unavailable to clients.
- `notOnPreferredLeader` and `brokersLeadingNothing` right after a rolling restart are normal until a preferred
  leader election runs (automatic every 5 minutes by default); they are not data loss.
- `isrReordered`: the ISR lists brokers in the order they rejoined; after a roll it differs from the replica order.
  That records the restart, nothing more.
- All partitions with a full ISR and a leader means the brokers serve every partition; look at the consumers
  (`kafka:kafka-consumer-groups/group-lag`).

## What to try next

- `kafka:kafka-consumer-groups/group-lag` for groups that did not come back after the restart.
- The StatefulSet's pods, events and logs (the kubernetes plugin) for a broker that is down.
