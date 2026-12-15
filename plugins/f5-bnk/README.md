# F5 BIG-IP Next for Kubernetes (BNK)

Skills for F5 BIG-IP Next for Kubernetes 2.4 (BNK, including BNK on NVIDIA BlueField-3 DPUs), run over
an existing `kubernetes` connection: agents read the install and license, the network and SNAT
configuration, BGP sessions, Gateway API objects, the AI features (InferencePool with the F5 endpoint
picker, token counting, F5BigAnalyzer), security policy and the TMM data plane. Nothing in this plugin
writes to the cluster: the only exec is read-only `tmctl`, `cmlsh -e "show ..."`, `configview` and
`bdt_cli` reads in the TMM pods' sidecars.

## Connect

There is no connector of its own: install the `kubernetes` plugin (0.7.4 or later) and connect the
cluster that runs BNK. The tasks declare the RBAC they need (lists of the F5 CRDs in `k8s.f5.com`,
`k8s.f5net.com`, `gateway.k8s.f5.com`, `fic.f5.com`, `inference.k8s.f5.com`, Gateway API and
`cilium.io`; `pods/log` get; `pods/exec` create in the TMM namespace for the tmctl and cmlsh tasks);
the kubernetes connection's check reports each rule granted, partial or denied. Secrets are never read.
The Debug API tasks need list on `ops.f5net.com` tmms (F5's f5-ops-operator / f5-ops-tenant roles), loglevels
and qkviews (f5-ops-admin). Running tmctl through the Debug API's `tmms/exec` (`kubectl f5ops debug`) needs the
kubectl-f5ops plugin binary, which the universal runtime does not ship, so the tmctl tasks still use `pods/exec`.

## What it adds

| Skill | Tasks | Targets |
|---|---|---|
| `f5-bnk-install` | `cne-instance` (release, features, component availability, Environment Discovery), `license` (License state, expiry, telemetry, CWC log events) | connection |
| `f5-bnk-network` | `infra`, `snat-pools`, `snat-admission` (tenant SNAT ranges vs the backends' Cilium CIDR policies), `ipam`, `legacy-crs` | connection, namespace |
| `f5-bnk-bgp` | `routing-config` (GlobalRoutingConfig / RoutingConfig / RoutingTemplate), `bgp-summary` (`cmlsh -e "show bgp summary"` per TMM joined to the configured peers) | connection |
| `f5-bnk-gateway-api` | `gateway-classes`, `gateway-status`, `routes` (backends and ReferenceGrants) | connection, gateway, httproute |
| `f5-bnk-ai` | `inference-pools` (InferencePool + F5EPP), `epp-logs` (NATS and KV-event errors), `token-counting`, `analyzers` | connection, gateway |
| `f5-bnk-security` | `policy-attachments` (SecPolicy / NetPolicy, oldest-wins conflicts), `firewall-policies`, `ddos-logging` | connection |
| `f5-bnk-tmm` | `tmm-pods`, `tmm-stats` (tmctl tables), `tmm-logs`, `controller-logs`, and from BNK's Debug API (ops.f5net.com): `debug-api-tmms`, `log-levels`, `qkviews` | connection |
| `f5-bnk-explore` | `tmm-cli`: one allow-listed read-only TMM debug command (explore task) | connection |

Gateways and HTTPRoutes are the kubernetes plugin's discovered types; this plugin adds no discovery of
its own (InferencePools and F5EPPs are candidates for a later version).

## Develop

```
rwtask validate plugins/f5-bnk --with plugins/kubernetes     # without --with: W_TYPE_UNCHECKED warnings only
python -m pytest plugins/f5-bnk/tests/unit -q
rwtask test f5-bnk-network --plugin-dir plugins/f5-bnk      # and each other skill folder
```

Every skill folder carries the same `lib/f5_bnk/` package; edit `skills/f5-bnk-install/lib/` and copy it
with `rsync -a --delete skills/f5-bnk-install/lib/ skills/<skill>/lib/` (a unit test checks the copies).

Fixtures with a "Recorded" header were recorded against rw-sut topology 215 (nordlys-ai-factory: BNK 2.4.3 on
BlueField-3 in a GPU rack), in `healthy` and in the scenarios each names; the others are hand-written
failure cases (forbidden, CRD absent, unreachable, refused input), which their header says.

## Not yet verified against a live BNK cluster

The SUT's BNK is doc-derived (F5's BNK 2.4 documentation); no real cluster was captured.

- Status shapes the docs only describe in prose: Infra and GatewaySettings status sections, the BGP CRs'
  delivery status, SecPolicy `status.ancestors`, F5BigAnalyzer (scope and plural are not documented).
- The exact text of `tmctl` tables beyond the documented examples (column names of `pool_member_stat`,
  `tmm_stat` and `rst_cause_stat` follow the SUT) and of OcNOS `show bgp summary` in VRFs.
- TMM container names beyond `f5-tmm`, `debug` and `f5-tmm-routing`, and CWC / EPP log lines (the docs
  show templates, not 2.4 output).
- Whether BNK resolves F5BigCneAddresslist names across namespaces (reported apart, never as missing).
- `pods/exec` being allowed by the cluster's admission policy for the TMM namespace.
- The Debug API's TMM fields (CPU, connections, BGP, offload, self IPs): F5 documents the resource, not its
  output; they follow the SUT's model.
- A License's `spec.jwt` (the license key) passes through `kubectl get licenses -o json` into a recording's
  `calls`, never into outputs. The SUT serves it redacted; scrub it from any fixture recorded on a real cluster.
