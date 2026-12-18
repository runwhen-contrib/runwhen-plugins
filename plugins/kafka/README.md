# Apache Kafka

Skills for Apache Kafka 3.x running as a StatefulSet on Kubernetes, run over an existing `kubernetes` connection:
agents read consumer group state and lag, topic partitions with their leaders and in-sync replicas, and the newest
events on a topic. Every task runs Kafka's own CLIs (`kafka-consumer-groups.sh`, `kafka-topics.sh`,
`kafka-get-offsets.sh`, `kafka-console-consumer.sh`, ...) in a Running broker pod with `kubectl exec` (no shell),
against the broker's client listener (`localhost:9092` by default). Nothing in this plugin writes to Kafka or the
cluster.

## Connect

There is no connector of its own: install the `kubernetes` plugin (0.10.0 or later) and connect the cluster that
runs Kafka. The skills apply to StatefulSets labelled `app.kubernetes.io/name: kafka` (the Bitnami chart's label,
and most charts'), so they stay dormant elsewhere. The tasks declare the RBAC they need: get on `statefulsets`,
list on `pods`, and create/get on `pods/exec` in the Kafka namespace; the kubernetes connection's check reports each
rule granted or denied.

The CLIs are found on the PATH (Bitnami's image) or in `/opt/kafka/bin` (Apache's image, Strimzi's). A listener that
needs TLS or SASL needs a client properties file in the image, which these tasks don't pass yet.

## What it adds

| Skill | Tasks | Targets |
|---|---|---|
| `kafka-consumer-groups` | `group-lag` (state, members, coordinator, lag per partition, groups without active members first), `group-members` | Kafka StatefulSet |
| `kafka-topics` | `topic-partitions` (leader, replicas and ISR per partition; under-replicated, leaderless, non-preferred leaders) | Kafka StatefulSet |
| `kafka-topic-events` | `last-events` (newest records per partition from fixed offsets; with `group`, which ones it never consumed) | Kafka StatefulSet |
| `kafka-explore` | `kafka-cli`: one allow-listed read-only Kafka admin command (explore task) | Kafka StatefulSet |

## Develop

```
rwtask validate plugins/kafka --with plugins/kubernetes     # without --with: W_TYPE_UNCHECKED warnings only
python -m pytest plugins/kafka/tests/unit -q
rwtask test kafka-consumer-groups --plugin-dir plugins/kafka   # and each other skill folder
```

Every skill folder carries the same `lib/kafka_base/` package; edit `skills/kafka-consumer-groups/lib/` and copy it
with `rsync -a --delete skills/kafka-consumer-groups/lib/ skills/<skill>/lib/` (a unit test checks the copies).

Fixtures with a "Recorded" header were recorded against rw-sut topology 217 (Experian North America identity and
decisioning: CrossCore's Kafka, 7 brokers in StatefulSet `kafka/kafka`), in `healthy` and in
`kafka-layer-update-leaves-dms-consumers-stale`; the others are hand-written failure cases, which their header says.

## Not yet verified against a live Kafka cluster

The SUT's Kafka CLIs follow Kafka 3.7.2's source text; no real cluster was captured.

- Clusters whose client listener needs TLS or SASL (`--command-config`), and Strimzi clusters (StrimziPodSets, not
  StatefulSets, so `appliesTo` does not match them).
- `pods/exec` being allowed by the cluster's admission policy in the Kafka namespace.
- Tool start-up time: each command starts a JVM (2-5 s), so `last-events` over many partitions takes a while.
