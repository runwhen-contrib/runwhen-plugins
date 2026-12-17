---
name: k8s-slinky-health
description: >-
  Slurm-on-Kubernetes (Slinky) facts for the namespace of a Slinky
  Controller (target its slurmctld StatefulSet): the Controller, NodeSet, LoginSet, Accounting and RestApi
  objects and every Slurm workload (slurmctld, slurmd workers, slurmdbd,
  slurmrestd, login) with its pods, nodes and GPUs; and Slurm's own view from
  scontrol in the slurmctld container: node states and reasons (down,
  drained, not responding) with the pod and Kubernetes node behind each,
  partitions, jobs with state, reason, GPUs and end time, and reservations
  with their window, GPUs, running jobs and the Kubernetes nodes they hold.
  Use when Slurm jobs do not start or nodes are down, when GPUs on shared
  nodes are held by a Slurm burst or reservation longer than planned, or when
  Kubernetes GPU pods stay Pending next to a Slurm NodeSet.
runwhen:
  appliesTo:
    types: [kubernetes/statefulset]
    labels: { app.kubernetes.io/name: "slurmctld" }
  tags: [health, slurm, slinky, hpc, gpu]
---

## When to use

The target is the slurmctld StatefulSet the slurm-operator creates for a Slinky `Controller`
(labelled `app.kubernetes.io/name: slurmctld`, the one with the `slurm-controller-0` pod); every
task reads that StatefulSet's namespace. The skill applies to nothing else, so a cluster without
Slinky never offers it. Use it when Slurm users report jobs pending or failing, when a Slurm node is down or
drained, or when Kubernetes workloads cannot get GPUs on nodes that Slurm NodeSets share: a burst
NodeSet scaled up for a reservation keeps its GPUs until the reservation and its jobs end.

Start with `cluster-status` (Kubernetes side, API only). For capacity questions go straight to
`reservations`: it joins each reservation's Slurm nodes to the pods and Kubernetes nodes they
occupy. `slurm-nodes` and `slurm-jobs` are Slurm's own node and queue views.

Permissions: `cluster-status` lists the `slinky.slurm.net` objects, StatefulSets, Deployments and
pods of the namespace. The other three run `scontrol` (read-only `show` commands only) in the
`slurmctld` container, so they need `pods/exec` in the namespace. Nothing changes Slurm: ending a
reservation or scaling a NodeSet is for a person, after agreeing it with the reservation's users.

## What each task tells you

- `cluster-status`: `controllers` (Ready, `clusterName`), `nodeSets` (desired `replicas`, the
  operator's `status` counts such as `readyReplicas`, `slurmIdle`, `slurmAllocated`, `slurmDown`,
  `slurmDrain`, and the `workload` running them), `loginSets`, `accountings`, `restApis`, and
  `workloads`: every Slurm StatefulSet or Deployment with its `role`, replica counts, `nodeSet`
  (null for a worker workload no NodeSet claims) and `pods` (Kubernetes node, readiness,
  restarts, `waiting`, `lastTermination`, `unschedulable`, `gpus`).
- `slurm-nodes`: per Slurm node `state` with `baseState` and `flags`, `notResponding`, `reason`,
  `partitions`, `gpus` and `gpusAllocated` (from CfgTRES/AllocTRES), CPUs and memory allocated,
  `version`, `slurmdStartTime`, and `pod` (the pod of the same name, its `k8sNode`, readiness and
  GPUs). `partitions` with state, nodes, CPUs and GPUs.
- `slurm-jobs`: per job `state`, `reason`, `partition`, `user`, `account`, `nodes`, `gpus`,
  `startTime`, `endTime` and `endsInHours` (running jobs), `runHours`, `timeLimit`,
  `reservation`, `exitCode`.
- `reservations`: per reservation `state`, `startTime`, `endTime`, `durationHours`,
  `durationAtOrAboveThreshold` (the `reservationHoursThreshold` setting, default 12),
  `startedHoursAgo`, `endsInHours`, `gpus`, `users`, `accounts`, `flags`, `runningJobs`, and
  `pods`: for each reserved Slurm node the pod, Kubernetes node and GPUs it holds.

## How to read the result

Facts, not verdicts. Slurm prints times without a zone; they are read as UTC (Slinky's images
run in UTC); `endsInHours` and `startedHoursAgo` use the run's own time.

- **A reservation that outlives its window.** An `ACTIVE` reservation whose `endTime` is hours
  after the window agreed in its change (or with `durationAtOrAboveThreshold` true), a job still
  running in it, and `pods` on a Kubernetes node where GPU pods are Pending: the reservation is
  holding those GPUs. Compare `endTime` with the change record before anyone ends it.
- **A worker workload with `nodeSet: null`.** Its slurmd pods run but no NodeSet object claims
  them (a NodeSet deleted while its pods remain, or a burst set up by hand): its GPUs are not
  visible in the NodeSets' counts.
- **Node states.** `IDLE+RESERVED` is a node held for a reservation with no job yet; `DOWN` or
  `notResponding` with a `pod` that is not ready is the pod's problem (see its `waiting` and
  `lastTermination`); `DRAIN` with a `reason` was set by an operator or a health check.
- **Jobs.** `slurm-jobs` shows what slurmctld holds in memory: finished jobs drop out after
  MinJobAge. `reason` on a PENDING job (Resources, Priority, ReqNodeNotAvail, Reservation) says
  why it waits.
- **Errors.** `unreachable` from scontrol ("Unable to contact slurm controller") is slurmctld
  itself; `cluster-status` shows its pod.

## What to try next

- Kubernetes GPU pods Pending next to Slurm: `kubernetes:k8s-gpu-operator-health/gpu-nodes`
  (who holds each node's GPUs) and `kubernetes:k8s-dynamo-health/graph-status` for the inference
  workload that is short of replicas.
- A slurmd or slurmctld pod not ready: `kubernetes:k8s-workload-health/pod-status` and
  `kubernetes:k8s-workload-logs/recent-logs` on its workload.
- GPUs on a Slurm node misbehaving: `kubernetes:k8s-gpu-operator-health/nvidia-smi` on the
  Kubernetes node.
