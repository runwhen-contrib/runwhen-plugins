---
name: k8s-dynamo-health
description: >-
  NVIDIA Dynamo and NIM inference facts for one namespace: each
  DynamoGraphDeployment's state and its components (frontend, planner,
  prefill and decode workers) with desired and ready replicas, GPUs per
  replica, crash-looping, restarted and unschedulable pods and why; the
  Dynamo platform's NATS StatefulSet and Service endpoints; each NIMService's
  state, model, replicas, GPUs and NIMCache; and error patterns in their logs
  (NATS authorization violations, stale KV-event streams, CUDA, NCCL and NIXL
  errors, engines that fail to start, 503 load shedding, out of memory). Use
  when LLM requests are slow, time out or return 503, a Dynamo worker or NIM
  crash-loops or stays Pending, time to first token rises, or KV-cache routing
  or NATS misbehaves.
runwhen:
  appliesTo:
    types: [kubernetes/namespace]
  tags: [health, dynamo, nim, inference, llm, gpu]
---

## When to use

The target is the namespace that runs a Dynamo graph (DynamoGraphDeployment) or NIM services
(NIMService), or the Dynamo platform namespace (NATS, the operator). The symptom is an inference
one: requests return 503 or queue, time to first token (TTFT) or inter-token latency rose, a
worker or NIM restarts or stays Pending, or an alert names a Dynamo component.

Start with `graph-status` (Dynamo) or `nim-status` (NIM): they show whether every component has
its replicas and which pods are not ready and why. Then `error-logs` on the same namespace for
what the workers, frontends and routers log; for NATS run `error-logs` on the platform namespace
with `workload` `statefulset/dynamo-platform-nats`.

Permissions: list on the `nvidia.com` Dynamo CRDs or the `apps.nvidia.com` NIM CRDs, Deployments
and pods in the namespace; `graph-status` also reads the NATS StatefulSet, pods and
EndpointSlices in the platform namespace (a missing grant there is a `permission_denied` error
scoped `nats` and `nats` stays partial); `error-logs` needs `pods/log`. No task reads env,
Secrets or ConfigMaps; log lines are returned only as the newest match per category, with
credential-looking text redacted.

## What each task tells you

- `graph-status`: per graph `state` (Dynamo writes `successful`, `pending`, `failed`), `ready`
  (the Ready condition) and `components`: per DynamoComponentDeployment its `service`,
  `componentType`, `desiredReplicas`, `gpusPerReplica`, `available` (its Available condition),
  `workload` (the Deployment's ready and unavailable counts) and `pods` with `ready`,
  `restarts`, `crashLooping`, `waiting` (reason and message), `lastTermination` (reason, exit
  code, finish time), `unschedulable` (the scheduler's message) and `gpus`. `nats` is the
  platform NATS StatefulSet (ready replicas), its pods and the Service's ready endpoints and
  ports.
- `nim-status`: per NIMService `state`, `ready`, `failed` (with its condition when true),
  `image`, `model`, `clusterEndpoint`, `desiredReplicas`, `availableReplicas`, `gpusPerReplica`,
  `nodeSelector`, `cache` (the NIMCache: `state`, `ready` from NIM_CACHE_READY, `pvc`,
  `profiles`) and `pods`.
- `error-logs`: `matches` per workload and category with `count`, `pods`, `lastLine` (the newest
  matching line) and `lastSeen`; `streams` lists every log read (current or `previous`) with its
  lines and matches, or why it was `unavailable` (a container still waiting to start).

## How to read the result

Facts, not verdicts.

- **A decode worker crash-loops and a replacement is Pending.** `graph-status` shows the
  component short of replicas, one pod with `crashLooping: true` and a `lastTermination`
  (`Error`, exit code 1), and another with `unschedulable.message` `Insufficient nvidia.com/gpu`.
  `error-logs` (with `previous`) shows `cuda`/`nccl` matches from the crashed run. That pattern
  points at the GPUs of the crashing pod's node: run
  `kubernetes:k8s-gpu-operator-health/nvidia-smi` on that node.
- **Pending with no crash.** Capacity is held elsewhere: another workload, a Slurm burst or a
  tenant's dedicated node. `kubernetes:k8s-gpu-operator-health/gpu-nodes` shows who holds each
  node's GPUs.
- **Everything Ready but slow.** Dynamo's CRs stay Ready when routing degrades. A `nats_auth` or
  `kv_events` match on a router or endpoint picker (or `authentication error` on the NATS
  servers, naming the client address) means a component lost its KV-event stream and routes
  without cache affinity: TTFT rises, nothing errors. `nixl` matches with long `transfer_ms`
  point at the KV-transfer fabric between prefill and decode, not at the GPUs.
- **503s.** `overload` matches on a frontend (busy threshold, rejecting request) are load
  shedding: compare the decode component's ready replicas with its desired ones.
- **Counts are of the lines read.** `tailLines` lines per container: a busy worker's last 500
  lines may cover minutes, a quiet one's days. `lastSeen` says when the newest match was logged.
  A pattern counts lines, not events.

## What to try next

- GPUs of the node a worker crashed on: `kubernetes:k8s-gpu-operator-health/nvidia-smi` and
  `dcgm-metrics`; free GPUs and pending pods: `kubernetes:k8s-gpu-operator-health/gpu-nodes`.
- GPUs held by a Slurm burst: `kubernetes:k8s-slinky-health/reservations`.
- Traffic refused before it reaches the frontends or NIMs: `kubernetes:k8s-cilium-health/hubble-drops`
  with `namespace` set to this namespace; the load balancer in front (F5 BIG-IP Next for Kubernetes): the `f5-bnk`
  plugin's skills.
- The full log of one workload: `kubernetes:k8s-workload-logs/recent-logs`.
