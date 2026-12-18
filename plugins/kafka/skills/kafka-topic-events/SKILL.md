---
name: kafka-topic-events
description: >-
  The last events on a Kafka topic, read with Kafka's own kafka-get-offsets.sh and kafka-console-consumer.sh in a
  broker pod from fixed offsets (never by joining a consumer group): the newest records per partition with
  timestamp, key and value, and, given a consumer group, which of them that group has not consumed yet. Use to see
  what was published recently, what a stale or lagging consumer missed, or whether a topic still receives events.
  Never changes anything.
runwhen:
  appliesTo:
    types: [kubernetes/statefulset]
    labels: { app.kubernetes.io/name: "kafka" }
  tags: [kafka, events, records, messages, topic]
---

## When to use

To look at the data itself: what was published to a topic lately, whether events still arrive, and what a consumer
that stopped (an Empty group, a stale cache) never received. The target is the Kafka StatefulSet.

## What each task tells you

- `last-events`: up to `count` newest records from each non-empty partition (or `partition`), newest first overall
  (capped by `limit`), each with partition, offset, timestamp, key, value (and `json` when the value is a JSON
  object), plus each partition's log start and end offsets. With `group`: the group's committed offset and lag per
  partition, and `consumedByGroup` on every record (false: the group never got it).

## How to read the result

- `consumedByGroup: false` on recent records with a group whose state is `no-active-members` is the backlog that
  consumer will process once it rejoins (or that a cache built from it is missing).
- Timestamps are the records' CreateTime (set by the producer). A partition whose `logEndOffset` equals its
  `logStartOffset` holds nothing (common for keyed topics with few keys).
- Values longer than 2 KB are cut. Records are read, never consumed: no group commits anything.

## What to try next

- `kafka:kafka-consumer-groups/group-lag` for every group's state and lag on the topic.
- The producing or consuming service's logs (the kubernetes plugin) for the events by key or id.
