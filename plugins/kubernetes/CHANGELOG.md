# Changelog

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
