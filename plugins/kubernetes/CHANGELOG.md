# Changelog

## 0.11.1

- `check-permissions` with no rules creates one SelfSubjectAccessReview (its answer is ignored) instead of
  returning an empty report without contacting the cluster. A check that asks no rules now proves the
  credential: an invalid token (Unauthorized), an anonymous identity (Forbidden) or an unreachable server
  fails it.

## 0.11.0

- `k8s-workload-logs` finds the few lines that matter in a log of thousands of probe lines. On rw-sut
  topology 216 (`fx-print-refused-site-frozen`) an agent read the top of the backend's log, saw only
  kubelet probes and `/metrics` scrapes, and missed 7 `WARNING app.cache refusing snapshot: fx_range`
  lines spread through 4,063; no default category counted them.
  - `recent-logs` takes `match`, a regular expression searched case-insensitively in every line
    read; only matching lines are kept, before the `maxLines` cap. Each stream reports
    `linesMatched`, `inspected` reports `linesRead` and `linesMatched`, and the artifact header
    adds `(matched M of F read)`. New input `sinceSeconds` is passed to `kubectl logs --since`.
    `tailLines` now goes up to 100000 (default still 200), and each stream says `tailReached` when
    it returned `tailLines` lines, so older lines were not read.
  - `error-patterns` (now titled "Error patterns and rare lines in logs") groups the lines it reads
    into shapes: timestamps, IPs, UUIDs, hex ids and numbers masked, an HTTP status kept as its
    class, indented lines folded into the line before. New outputs: `rareTemplates`, every shape
    that is not common, rarest first, with count, pods, `previous` and a sample line (setting
    `maxRareTemplates`, default 50), and `commonTemplates`, the shapes with at least 5% (and 10)
    of a container's lines. `inspected.templates` counts lines, lines in common shapes,
    continuation lines and distinct shapes.
  - New default `patterns` category `warning` (`WARN`, `WARNING`, `level=warn`, klog's `W` lines).
  - SKILL.md tells an agent to start with `error-patterns` over a `since` that covers the incident,
    read `rareTemplates` first, and search with `match` instead of paging the artifact. `k8s-base`
    points its `logs` users at both.
  - Recorded fixtures against rw-sut topology 216's backend for both tasks.

## 0.10.0

- Add-on skills apply only where their product runs. Each `appliesTo` now carries `labels`, the label
  the product's own Helm chart or operator puts on its objects; papi matches them against a discovered
  object's labels and refuses a run on anything else (`E_NOT_APPLICABLE`), so on a cluster without the
  product these skills match nothing:
  - `k8s-artifactory-health`: `app: artifactory` (JFrog charts).
  - `k8s-jaeger-health`: `app.kubernetes.io/name: jaeger`.
  - `k8s-jenkins-health`: `app.kubernetes.io/name: jenkins` (jenkinsci chart).
  - `k8s-litellm-health`: `app.kubernetes.io/name: litellm`.
  - `k8s-loki-health`: `app.kubernetes.io/name: loki`.
  - `k8s-otelcollector-health`: `app.kubernetes.io/name: opentelemetry-collector` (the collector Helm
    chart; a collector the OpenTelemetry Operator runs is not labelled so and no longer matches).
  - `k8s-seaweedfs-health`: StatefulSets labelled `app.kubernetes.io/name: seaweedfs`; the namespace is
    no longer a papi target (a local run can still use one).
- Three skills change target, because the connection root and namespaces carry no product label:
  - `k8s-cilium-health` targets the Cilium agent DaemonSet (`k8s-app: cilium`) instead of the cluster
    or a namespace. New optional input `namespace` on `policies` and `hubble-drops` narrows them as a
    namespace target did.
  - `k8s-gpu-operator-health` targets GPU nodes (`nvidia.com/gpu.present: "true"`, set by the GPU
    Operator) instead of the cluster or any node. New optional input `allNodes` on all four tasks gives
    the cluster-wide view a cluster target gave.
  - `k8s-slinky-health` targets the slurmctld StatefulSet of a Controller
    (`app.kubernetes.io/name: slurmctld`, set by the slurm-operator) instead of its namespace, and reads
    that StatefulSet's namespace.
  - Their fixtures name the new targets (with the new inputs where the old target was a namespace or the
    cluster); the recorded calls are unchanged.
- Unchanged: skills for products common in enterprise clusters (`k8s-istio-health`, `k8s-vault-health`,
  `k8s-redis-health`), `k8s-dynamo-health` (no fixed label confirmed on the Dynamo operator's workloads),
  `k8s-chaos`, and the skills that already target a product's own CRD type (Argo CD, cert-manager, Flux,
  Karpenter, Prometheus, the Postgres operators).

## 0.9.0

- Permission checks fall back to discovered namespaces and the current namespace when namespace listing is refused. Scoped grants and evidence identify the namespaces checked and their source.
- The optional `namespacesTruncated` check input preserves incomplete verdicts when the caller caps discovered namespaces.

## 0.8.0

- Four add-on skills for an AI-factory cluster (new skills and tasks, no new discovered types):
  - `k8s-cilium-health` (cluster or namespace): `policies` (CiliumNetworkPolicies and
    CiliumClusterwideNetworkPolicies: Valid, selected CiliumEndpoints, rules with CIDRs, CIDR groups,
    entities, toFQDNs and ports, with a test of one address range or DNS name against every rule),
    `agent-status` (the agent DaemonSet, cilium-operator, hubble-relay and `cilium-dbg status` per
    agent) and `hubble-drops` (`hubble observe --verdict DROPPED`, through Hubble Relay or per agent,
    counted by reason and grouped by peers and port).
  - `k8s-gpu-operator-health` (cluster or node): `operator-status` (ClusterPolicy, NVIDIADriver,
    operand DaemonSets), `gpu-nodes` (nvidia.com/gpu capacity against allocatable, GFD labels, GPUs
    held per node, unscheduled GPU pods), `dcgm-metrics` (dcgm-exporter's /metrics through the pod
    proxy: Xid, temperature, power, ECC, remapped rows per GPU) and `nvidia-smi` (GPUs the driver
    lists and cannot reach).
  - `k8s-dynamo-health` (namespace): `graph-status` (DynamoGraphDeployments, their components,
    pods and the platform NATS), `nim-status` (NIMServices and NIMCaches) and `error-logs` (NATS
    authorization, KV-event, CUDA, NCCL, NIXL, engine, 503 and OOM patterns in the logs).
  - `k8s-slinky-health` (namespace): `cluster-status` (Slinky Controller, NodeSet, LoginSet,
    Accounting, RestApi and the Slurm workloads), and `slurm-nodes`, `slurm-jobs` and
    `reservations` from `scontrol show` in the slurmctld container, joined to the pods and
    Kubernetes nodes they occupy.
- **Permission increase** (only for connections that run these skills): `pods/exec` (create, get)
  in the Cilium, GPU Operator and Slurm namespaces for `agent-status`, `hubble-drops`,
  `nvidia-smi`, `slurm-nodes`, `slurm-jobs` and `reservations`; `pods/proxy` (get) in the GPU
  Operator namespace for `dcgm-metrics`; `pods/log` (get) for `error-logs`; list on the
  `cilium.io`, `nvidia.com`, `apps.nvidia.com` and `slinky.slurm.net` custom resources named in
  each task. No task reads Secrets, ConfigMaps or container env.

## 0.7.4

- Use connector/connection terminology in plugin content. No permission changes.

## 0.7.3

- Give the in-cluster auth method an explicit credential placement step before verification,
  so the runner's ServiceAccount identity is recorded and the connection can verify instead of
  failing with `E_INPUT_MISSING` ("no credential has been placed yet"). No permission changes.

## 0.7.2

- Page CRD discovery through the Kubernetes API and hash each page before loading the next,
  keeping schema-heavy inventories within executor memory limits. A failed, truncated or
  timed-out page never marks its partition complete. No permission changes.

## 0.7.0

- Plugin format v2 (D158 D159 D160 D162): the connector, discovery and platform tasks move out of
  `integration/` and the `*-base` skills into `connectors/`, `discovery/` folders; each item carries its own `lib/`. **Breaking:** task refs
  change (`k8s-base/check-permissions` is `connector-kubernetes/check-permissions`, `k8s-base/discover` is `discovery-kubernetes/discover`; `k8s-base/kubectl` stays and is the `explore: true` task), and the connection is the resource root: resource paths are `kubernetes/connections/<connection>/...`, the
  root type `cluster` and the `root.canonicalKey` outputs are gone.
- `kubectl` is `explore: true`: the agent's read-only fallback.
