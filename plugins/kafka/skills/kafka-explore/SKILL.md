---
name: kafka-explore
description: >-
  Run one allow-listed, read-only Kafka admin command in a broker pod and get its output: kafka-topics.sh --list or
  --describe, kafka-consumer-groups.sh --list, --describe or --reset-offsets --dry-run, kafka-get-offsets.sh,
  kafka-console-consumer.sh on one partition with a message cap, kafka-configs.sh --describe, kafka-log-dirs.sh
  --describe, kafka-metadata-quorum.sh describe and kafka-broker-api-versions.sh. For exploring Kafka and as a
  fallback when no other kafka task fits. Never changes anything.
runwhen:
  appliesTo:
    types: [kubernetes/statefulset]
    labels: { app.kubernetes.io/name: "kafka" }
  tags: [kafka, explore, cli]
---

## When to use

When the question needs a Kafka view the other kafka tasks don't return: a topic's or broker's configs
(`kafka-configs.sh --describe`), log directory sizes (`kafka-log-dirs.sh --describe`), the KRaft quorum
(`kafka-metadata-quorum.sh describe --status`), a reset plan (`kafka-consumer-groups.sh --reset-offsets ...
--dry-run`), or offsets by timestamp (`kafka-get-offsets.sh --time <ms>`). Prefer the specific tasks when they fit:
they parse and join more.

## What each task tells you

- `kafka-cli`: the pod and container used, the exact argv (the task adds `--bootstrap-server`), stdout and stderr
  (cut at maxOutputBytes, `truncated` says so).

## How to read the result

- kafka-consumer-groups.sh prints its own errors on stdout as `Error: ...` and exits 0; notices such as
  "has no active members" go to stderr.
- Refused before anything runs (invalid_input): anything not on the allow-list, shell syntax, topic create, delete
  or alter, `--execute`, a console consumer without `--partition` and `--max-messages`, or with `--group`.

## What to try next

- Recurring questions deserve their own task: `kafka:kafka-consumer-groups/group-lag`,
  `kafka:kafka-topics/topic-partitions` and `kafka:kafka-topic-events/last-events` cover the common ones.
