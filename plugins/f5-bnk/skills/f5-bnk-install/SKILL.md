---
name: f5-bnk-install
description: >-
  Install and licensing health of F5 BIG-IP Next for Kubernetes (BNK) 2.4: the CNEInstance's release,
  enabled features and per-component availability (F5Tmm, Afm, DSSM, Cwc, IPAM controller, ...) and
  Environment Discovery per node; the License's state, expiry and telemetry, with the CWC's log
  events (telemetry report failures, "Config Report is ready to download", expiry warnings). Use it
  first on any BNK problem, after an install or upgrade, when the controller refuses configuration
  ("license is not activated"), or when F5 asks about a missing telemetry report.
runwhen:
  appliesTo:
    types: [kubernetes]
  tags: [f5, bnk, install, license, cwc, telemetry]
---

## When to use

The target is the Kubernetes connection of a cluster that runs BNK 2.4 (the F5 Lifecycle Operator
install, `CNEInstance`). Start with `cne-instance` to see what is installed and whether every
component is available; use `license` for licensing, the CWC (Cluster Wide Controller) and telemetry.
Both read every namespace unless `namespace` narrows them (the instance namespace, e.g. `f5-bnk`,
for the CNEInstance; the CNE core namespace, e.g. `f5-cne-core`, for the License and CWC).

## What each task tells you

- `cne-instance`: per CNEInstance its `manifestVersion` (the BNK release), product, deployment size,
  DPU mode, the features turned on (`intelligentLB`, `firewallACL`, `dynamicRouting`, ...),
  telemetry exporter, `eppNamespaces` (namespaces allowed to run an F5 endpoint picker); the base
  conditions Accepted, Reconciled and Available; `components` from each `<Component>Available`
  condition with `componentsNotAvailable`; Environment Discovery per node with `nodesFailed`;
  `notTrue` (every condition that is not True) and `staleGeneration` (the operator has not caught up
  with the latest spec).
- `license`: per License its `state` (Active, PendingVerification, ...), entitlement, `expiryDate`,
  `daysToExpiry` with `expiringSoon` / `expired`, `telemetryState`, `lastTelemetryReport`,
  `daysSinceTelemetryReport` with `telemetryOverdue`, and conditions. `jwtPresent` says the license
  key is set; the key itself is never read out. Then each CWC pod: ready, restarts, the log window
  read and `facts` (counts and the newest line) for telemetry failures, report ready to download,
  acknowledgement requests, expiry warnings, verification failures, plus a `summary` of every message
  group by level.

## How to read the result

- Outputs are facts, not verdicts. A component with `available: false` carries the operator's
  reason and message; Pending usually means a dependency (storage for DSSM, a pull secret).
- `telemetryFailures.count > 0` with a message naming `product.apis.f5.com` and a timeout or refused
  connection means the CWC cannot reach F5's licensing endpoint: look for an egress policy
  (Cilium, a proxy) dropping it. Traffic is unaffected while the License stays Active; an unsent
  report is merged into the next one, and the CWC then asks for a manual report upload
  (`reportReadyToDownload`, `acknowledgementRequested`).
- `state` other than Active, or `verificationFailures`, means the controller may refuse new
  configuration ("Configs are not allowed since license is not activated" in
  `f5-bnk:f5-bnk-tmm/controller-logs`).
- A CWC log with zero lines in the window is normal (the CWC is quiet when healthy); widen `since`
  (hours only: `168h` for a week).

## What to try next

- Components unavailable: `kubernetes:k8s-workload-health/pod-status` on the component's workload,
  `f5-bnk:f5-bnk-tmm/tmm-pods` for TMM.
- Telemetry failing: `kubernetes:k8s-cilium-health` (egress policies and Hubble drops for the CWC pod)
  if Cilium is the CNI.
- Configuration refused: `f5-bnk:f5-bnk-tmm/controller-logs`.
