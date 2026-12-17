---
name: k8s-gpu-operator-health
description: >-
  NVIDIA GPU Operator and GPU node facts for one GPU node or all of them: the
  ClusterPolicy's state and which operands it runs (driver, toolkit, device
  plugin, DCGM, dcgm-exporter, GFD, validator) with each operand DaemonSet's
  ready and unavailable counts; per GPU node nvidia.com/gpu capacity against
  allocatable, GPU Feature Discovery labels (count, product, driver version)
  and the GPUs pods hold, with unscheduled GPU pods and the scheduler's
  reason; per GPU the DCGM exporter's Xid, temperature, power, utilisation,
  ECC and remapped rows; and nvidia-smi's view, including GPUs the driver can
  no longer reach. Use when a GPU workload crash-loops on CUDA errors, a pod
  stays Pending on Insufficient nvidia.com/gpu, a node advertises fewer GPUs
  than it has, an Xid or ECC alert fires, or a GPU Operator operand is not
  ready.
runwhen:
  appliesTo:
    types: [kubernetes/node]
    labels: { nvidia.com/gpu.present: "true" }
  tags: [health, gpu, nvidia, dcgm, gpu-operator]
---

## When to use

A GPU workload fails with CUDA or NCCL errors or restarts; a GPU pod stays `Pending`; an alert
names an Xid (79 "fell off the bus", 48 double-bit ECC, 63/64 row remapping, 94/95 contained and
uncontained ECC), high temperature or ECC; a node's allocatable GPUs dropped; or an operand of the
GPU Operator is not ready after an upgrade.

The target is a GPU node: one labelled `nvidia.com/gpu.present: "true"`, which the GPU Operator
sets on every node with an NVIDIA GPU. The skill applies to nothing else, so a cluster without the
GPU Operator never offers it. Target the node named in the alert; for the cluster-wide view, target
any GPU node and set `allNodes: true` (every task then covers every GPU node, as a cluster target
did before 0.10.0).

Start with `gpu-nodes` (cheap, API only): allocatable below capacity and pending GPU pods show
whether capacity was lost and who is waiting for it. Then `nvidia-smi` or `dcgm-metrics` on the
node to see which GPU and why. `operator-status` when the operands themselves are suspect.

Permissions: `gpu-nodes` lists nodes and pods (**cluster-scoped**: a ClusterRole).
`operator-status` lists the cluster-scoped `clusterpolicies` and `nvidiadrivers` and the
operator namespace's DaemonSets. `dcgm-metrics` needs `pods/proxy` `get` in the operator
namespace (no exec). `nvidia-smi` needs `pods/exec` in the operator namespace. Nothing writes.

## What each task tells you

- `operator-status`: `clusterPolicy.state` (`ready`, `notReady`), its `Ready` condition and
  `components` (enabled and version per operand); `drivers` (NVIDIADriver objects, when the
  operator manages drivers that way); `operator` (the gpu-operator Deployment); `operands` (every
  DaemonSet in the operator namespace with `component`, `desired`, `ready`, `updated`,
  `unavailable`, `images`; unavailable first). A node target without `allNodes` adds `pods`: the operand pods on that
  node with readiness, restarts, `waiting` (CrashLoopBackOff, Init) and `lastTermination`.
- `gpu-nodes`: per node `gpuCapacity` and `gpuAllocatable` (`allocatableBelowCapacity` true when
  the device plugin withdrew a GPU), `labelGpuCount`, `product`, `family`, `memoryMiB`,
  `driverVersion`, `cudaRuntime`, `migConfig` (GFD labels), `ready`, `unschedulable`, `taints`,
  `gpusRequested` by the node's running and pending pods with `gpuPods` (who holds them) and
  `gpusFree` (allocatable minus requested; negative means pods were placed before the GPU was
  lost). `pendingGpuPods` are unscheduled pods asking for GPUs with the scheduler's `message`
  (`insufficientGpu` true when it says `Insufficient nvidia.com/gpu`).
- `dcgm-metrics`: per GPU `xid` (the last Xid error, 0 when none), `temperatureC`,
  `memoryTemperatureC`, `powerW`, `utilizationPercent`, `fbUsedMiB`/`fbFreeMiB`,
  `eccDbeVolatile`/`eccSbeVolatile`, `uncorrectableRemappedRows`, `rowRemapFailure`,
  `pcieReplayCounter`, `pod` (the pod using it, when the exporter maps pods), with
  `xidNonZero`, `uncorrectableErrors` and `atOrAboveTemperature` (the `temperatureCelsius`
  setting). Per node, `expectedGpus` (GFD's `nvidia.com/gpu.count`), `reportedGpus` and
  `missingGpus` (indices with no series).
- `nvidia-smi`: per node the `gpus` nvidia-smi lists (index, bus id, UUID, temperature, power,
  utilisation, memory, uncorrected ECC) and `unreachable`: each `Unable to determine the device
  handle for GPU<bus>` line with its bus id and error, plus `exitCode` (15 when a GPU is lost)
  and `otherOutput` (for example the driver-communication failure line).

## How to read the result

Facts, not verdicts.

- **A GPU fell off the bus (Xid 79).** nvidia-smi on the node lists one GPU fewer and has an
  `unreachable` entry with its bus id; DCGM stops exporting that GPU (`missingGpus`) or shows
  `xid: 79`; the device plugin marks it unhealthy, so `gpuAllocatable` drops below
  `gpuCapacity`. A pod that held it keeps its allocation and crash-loops on CUDA errors; a new
  replica stays `Pending` with `Insufficient nvidia.com/gpu`. Recovery needs the node drained and
  the GPU reset or replaced; the facts here only locate it.
- **Allocatable below capacity** without a lost GPU in nvidia-smi: the device plugin's health
  check failed for another reason (an Xid it treats as fatal); see `dcgm-metrics.xid`.
- **Pending GPU pods.** The message lists every reason per node class (taints, affinity,
  insufficient resources). `gpusFree` per node says where capacity is; a taint in `taints` says
  why a free GPU cannot be used by a pod without the toleration.
- **null.** A field an exporter does not publish (ECC counters are off in dcgm-exporter's default
  counters on some versions) is null, not 0. A node not asked (not ready, past `maxNodes`, budget
  spent) has `queried: false`; an `error` says why.
- **Counters.** `eccSbeVolatile`, `pcieReplayCounter` and the violation counters are cumulative
  since the driver loaded: compare two runs rather than reading one value.

## What to try next

- The workload on the lost GPU: `kubernetes:k8s-dynamo-health/graph-status` (Dynamo),
  `kubernetes:k8s-workload-health/pod-status` and `kubernetes:k8s-workload-logs/error-patterns`
  for CUDA/NCCL errors.
- The node: `kubernetes:k8s-node-health/node-conditions`; capacity across the cluster:
  `kubernetes:k8s-node-health/overcommit`.
- GPUs held by Slurm (Slinky) when no node has free GPUs: `kubernetes:k8s-slinky-health/reservations`.
