# Changelog

## 0.1.0

- New plugin for Apache Kafka (3.x) running as a StatefulSet on Kubernetes, read over a `kubernetes` connection
  (`requires: kubernetes >=0.10.0 <1.0.0`); no connector, discovery or events of its own. Every skill targets the
  Kafka StatefulSet (`appliesTo.labels: app.kubernetes.io/name: kafka`), so it stays dormant on clusters without
  Kafka.
- Skills `kafka-consumer-groups` (`group-lag`, `group-members`), `kafka-topics` (`topic-partitions`),
  `kafka-topic-events` (`last-events`, optionally marking what a consumer group has not consumed) and
  `kafka-explore` (`kafka-cli`, allow-listed read-only Kafka admin commands).
- Permissions: `statefulsets` get, `pods` list, `pods/exec` create and get. Nothing writes: no topic or group
  changes, no offset commits (the console consumer reads from fixed offsets without a group).
