---
name: linux-ssh-gpu
description: >-
  GPU health on an NVIDIA GPU server over SSH: every GPU's identity, temperature, power, memory,
  ECC errors, remapped rows and PCIe link (nvidia-smi), GPUs that fell off the bus, the kernel's
  NVRM Xid events mapped to the GPU they name, DCGM's health watches and its quick level-1
  diagnostic. Use for "is a GPU broken on this node", an Xid code or PCI address, a node that
  advertises fewer GPUs than it has, ECC or row-remap questions, or a CUDA error in a workload.
runwhen:
  appliesTo:
    types: [linux-ssh/host, linux-ssh]
  tags: [gpu, nvidia, dcgm, xid, linux-ssh]
---

## When to use

- A workload on the host fails with CUDA errors ("unspecified launch failure", NCCL "unknown
  error"), crash-loops, or a node advertises fewer `nvidia.com/gpu` than it has GPUs.
- An alert names an Xid code, a GPU index, a UUID or a PCI bus id (`00000000:43:00.0`).
- Before or after a change: a dated record that every GPU is healthy.

Run it on a host resource (`linux-ssh/connections/<c>/hosts/<host>`), or on the connection when
the connection has exactly one host. On a host without NVIDIA GPUs (a DPU) the tasks fail with
`dependency` (nvidia-smi or dcgmi is not installed).

## What each task tells you

- `list-gpus`: one entry per GPU in nvidia-smi's index order. `state: lost` with nvidia-smi's own
  message (`Unable to determine the device handle for GPU0000:43:00.0: Unknown Error`) is a GPU
  the driver can no longer reach: after Xid 79 its index is its position in nvidia-smi's output
  and only its bus id is known. `uncorrectedEcc`, `temperatureAboveMax` (setting
  `maxTemperatureC`, default 85) and `pcieWidthBelowMax` mark GPUs; `remappedRows.pending` means
  a row remap waits for a GPU reset, `remappedRows.failure` that the GPU ran out of spare rows.
  PCIe generation drops at idle to save power, so only the width is compared.
- `list-xid-events`: the kernel's `NVRM: Xid` lines, newest first, with the code, NVIDIA's name
  for the common ones, the time (null with `uptimeSeconds` when the log line has no wall-clock
  time), the process the driver named, and the GPU (index, UUID, serial): from the driver's
  own `GPU at PCI:...` line and nvidia-smi. `byXid` and `byGpu` count them. `source: journal`
  reads `journalctl -k` instead of `dmesg` (both as root), and `lookback: 24h` keeps only recent
  events.
- `check-dcgm-health`: DCGM's GPU inventory and `dcgmi health -c`: `overall` (Healthy, Warning,
  Failure) and per GPU each incident by system (PCIe, Memory, NVLink, Thermal, Power, Driver).
  It needs `nv-hostengine` and health watches (dcgm-exporter sets them); this task never sets
  them.
- `run-dcgm-diag`: `dcgmi diag -r 1`, the quick software/deployment/PCIe checks, per GPU. Never a
  stressing level.

## How to read the result

- Xid 79 ("GPU has fallen off the bus") plus a `lost` GPU in `list-gpus` and a DCGM PCIe failure
  is a hardware fault on that GPU: the host needs the GPU drained and replaced (RMA), and the
  workloads allocated that GPU cannot restart on the node until then.
- Xid 48, 94, 95 or 140, `uncorrectedEcc`, or `remappedRows.pending` point at GPU memory; 63/64
  at row remapping; 74 at NVLink; 119/120 at the GPU's firmware (GSP); 13, 31, 43 and 45 usually
  at the application, not the GPU.
- A healthy host: every GPU `ok`, no Xid events (or only old ones), DCGM `Healthy`, diag all Pass.

## What to try next

- `linux-ssh:linux-ssh-explore/run-command` for anything else: `nvidia-smi -q -i 1`,
  `nvidia-smi topo -m`, `nvidia-smi nvlink -s`, `journalctl -k --since -2h`.
- `linux-ssh:linux-ssh-infiniband/get-ib-port-counters` when the GPU looks fine but transfers
  between GPU servers are slow.
