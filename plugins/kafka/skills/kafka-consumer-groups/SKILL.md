---
name: kafka-consumer-groups
description: >-
  Kafka consumer group lag and state, read with Kafka's own kafka-consumer-groups.sh in a broker pod: which groups
  are Stable, Empty (no active members) or rebalancing, their coordinator, members and hosts, and committed offset,
  log-end offset and lag per partition. Use when consumers stopped receiving events, a service's config or cache is
  stale after Kafka maintenance, lag alerts fire, or to check that every consumer rejoined after a broker restart.
  Never changes anything.
runwhen:
  appliesTo:
    types: [kubernetes/statefulset]
    labels: { app.kubernetes.io/name: "kafka" }
  tags: [kafka, consumer-group, lag, offsets, consumers]
---

## When to use

A service that consumes from Kafka stopped seeing new events (a cache that stopped updating, config that never
arrived, a sink behind), a lag alert fired, or Kafka was just restarted or upgraded and you need to know every
consumer group came back. The target is the Kafka StatefulSet (labelled `app.kubernetes.io/name: kafka`, as the
Bitnami chart and most charts label it).

## What each task tells you

- `group-lag`: every group (or `group`), stale ones first: `state` (Stable, Empty, PreparingRebalance, ...),
  `members`, `noActiveMembers`, the coordinator broker, `totalLag`, `maxLag`, `partitionsWithLag`, the consumer ids
  and hosts, and committed offset, log-end offset and lag per partition. `summary.withoutActiveMembers` lists groups
  whose consumers are gone while their offsets remain.
- `group-members`: one group's members: consumer id, client id, host (the consumer pod's IP) and the partitions each
  is assigned.

## How to read the result

- An `Empty` group with committed offsets and growing lag means its consumers left the group (crashed, or a client
  whose heartbeat thread died and never rejoined) while the topic kept receiving events. The consuming pods can
  still be Running and Ready: a readiness probe rarely checks the consumer. Compare `hosts` with the pods' IPs.
- Run it twice a minute apart: a stuck group's `currentOffset` stays put while `logEndOffset` grows.
- A small lag on a busy group is normal (consumers commit every few seconds; sinks such as Kafka Connect commit
  every minute). Lag that only grows is not.
- `noActiveMembers` with zero lag on an idle topic is still a problem if events are expected.

## What to try next

- `kafka:kafka-topic-events/last-events` with the topic and `group`: the newest events and which ones that group
  never consumed.
- `kafka:kafka-topics/topic-partitions`: whether the brokers and partitions are healthy (ISR, leaders).
- The consuming Deployment's pods and logs (the kubernetes plugin) for the client's own errors; restarting a stale
  consumer makes it rejoin its group.
