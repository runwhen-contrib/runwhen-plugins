# Changelog

## 0.1.1

- `f5-bnk-network` points at `kubernetes:k8s-cilium-health` with its `namespace` input: from kubernetes
  0.10.0 that skill targets the Cilium agent DaemonSet, not a namespace.

## 0.1.0

- New plugin for F5 BIG-IP Next for Kubernetes 2.4 (BNK), read over a `kubernetes` connection
  (`requires: kubernetes >=0.7.4 <1.0.0`); no connector, discovery or events of its own.
- Skills `f5-bnk-install` (CNEInstance, License and CWC), `f5-bnk-network` (Infra, GatewaySettings SNAT
  pools, SNAT admission by Cilium CIDR policies, IPAM, legacy F5SPK* / Vrf / Vxlan CRs), `f5-bnk-bgp`
  (routing CRs and `cmlsh -e "show bgp summary"` per TMM), `f5-bnk-gateway-api` (GatewayClass, Gateway,
  routes, ReferenceGrants), `f5-bnk-ai` (InferencePool + F5EPP, EPP logs, token counting, F5BigAnalyzer),
  `f5-bnk-security` (SecPolicy / NetPolicy attachments, AFM firewall, DDoS, log profiles, HSL), `f5-bnk-tmm`
  (TMM pods, tmctl tables, TMM and f5-cne-controller logs, and from BNK's Debug API ops.f5net.com: TMMs with
  CPU, connections, BGP and DPU offload, log levels, Qkviews) and `f5-bnk-explore` (allow-listed read-only TMM
  debug commands).
- Permissions: list on the F5 and Gateway API CRDs the tasks read, `cilium.io` ciliumnetworkpolicies (SNAT
  admission), `ops.f5net.com` tmms, loglevels and qkviews list, `pods/log` get, and `pods/exec` create for the
  tmctl, cmlsh and explore tasks.
