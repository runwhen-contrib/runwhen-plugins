---
name: f5-bnk-network
description: >-
  BNK 2.4 layer 2/3 configuration: the Infra CR's VLAN and VXLAN networks (MTU, VNI, attachments,
  VRFs, static routes) with unresolved references and the F5 IPAM Controller's IPAMRange status; each
  tenant's GatewaySettings SNAT pools resolved to CIDRs; whether the backends' Cilium policies admit
  each tenant's SNAT range; IPAM allocations of Gateway VIPs per TMM device; and the deprecated
  F5SPKVlan / F5SPKSnatpool / Vrf / Vxlan CRs. Use it when a tenant's backends drop or never see BNK's
  traffic, after a SNAT range or IPAM change, when a Gateway gets no address, or on an MTU problem.
runwhen:
  appliesTo:
    types: [kubernetes, kubernetes/namespace]
  tags: [f5, bnk, network, snat, ipam, infra, cilium]
---

## When to use

BNK sources tenant traffic from per-tenant SNAT pools that GatewaySettings draws from the Infra's
IPAM pools, so backends see the SNAT range, not the client. When a tenant's Gateway answers 503 and
its pool members are marked down while the backend pods look healthy, run `snat-admission` first:
it compares each tenant's SNAT CIDRs with the CIDR-based Cilium policies in the namespaces its routes
reach. Targeting a tenant namespace narrows `snat-pools` and `snat-admission` to that tenant.

## What each task tells you

- `infra`: per Infra its `networks` (type, MTU, tag or VNI, IPAM pools and their CIDRs, VRF,
  attachment and its NetworkAttachmentDefinitions, a VXLAN's underlay MTU and `fitsUnderlay`), IPAM
  pools, VRFs, static routes, `unresolved` references, and `ipamRanges` (the F5 IPAM Controller's
  view) with `ipamRangesNotOk` and `ipamRangesOutOfSync` (a range whose CIDR no longer matches the
  Infra).
- `snat-pools`: per GatewaySettings its SNAT pools (IPAM pools, CIDRs, `allocatedIPCount`), the
  listener network (pools, CIDRs, SNAT type and pool, allocated listener addresses),
  `ingressSnatCidrs` (what backends see as the source), egress configs, the Gateways using it, and
  `unresolved` references.
- `snat-admission`: per tenant Gateway its SNAT CIDRs, `backendNamespaces` (route namespaces and
  cross-namespace backends), and per namespace the CiliumNetworkPolicies that admit sources by CIDR
  with `admitted` per SNAT CIDR; `notAdmitted` per Gateway and `gatewaysWithBlockedSnat` overall.
- `ipam`: per IPAM object the Gateway or VLAN it serves, one allocation per TMM device (`DP-0`..)
  with status, `notOk` and `missing` requests.
- `legacy-crs`: the deprecated F5SPKVlan, F5SPKSnatpool, F5SPKStaticRoute, F5SPKEgress, Vrf and
  Vxlan CRs with READY (their Programmed condition), message and key spec fields.

## How to read the result

- `gatewaysWithBlockedSnat` non-empty: a backend's policy admits an old or different range than the
  one BNK now uses. Compare `snatCidrs` with the policy's `fromCidrs`; typical after a SNAT range
  moved in the Infra and the CNP was not updated (Hubble then shows POLICY_DENIED from the TMMs).
- `admitted: null` (no CIDR-based policy in that namespace) is not judged: Cilium may admit by
  identity or have no policy. `ciliumPolicies: not installed` means Cilium CRDs are absent.
- `ipamRangesOutOfSync` lists IPAMRange CIDRs that differ from the Infra: the IPAM controller has not
  reconciled a change yet (or failed to; see its status).
- `fitsUnderlay: false` on a VXLAN network: its MTU plus 50 bytes exceeds the underlay MTU, so large
  frames are dropped. The Infra's MTUs are what BNK asks for; whether the DPU's OVS ports run at that
  MTU is a host-side check (linux-ssh plugin, OVS skill).
- A tenant namespace with no GatewaySettings returns `total: 0`.

## What to try next

- SNAT not admitted: `kubernetes:k8s-cilium-health` with `namespace` set to the backend namespace
  (policies, Hubble drops),
  `f5-bnk:f5-bnk-tmm/tmm-logs` (pool member monitor down) and
  `f5-bnk:f5-bnk-tmm/tmm-stats` with table `pool_member_stat`.
- No VIP: `f5-bnk:f5-bnk-gateway-api/gateway-status`.
- MTU: `f5-bnk:f5-bnk-tmm/tmm-stats` with table `rst_cause_stat` (TCP retransmit timeouts).
