---
name: k8s-cilium-health
description: >-
  Cilium facts for a cluster that runs Cilium, or one of its namespaces: which
  CiliumNetworkPolicies and CiliumClusterwideNetworkPolicies apply, whether each is Valid, which endpoints
  each selects, and what each ingress, egress and deny rule admits (CIDRs with
  CIDR groups resolved, entities, toFQDNs allowlists, ports), with a test of one
  address range or DNS name against every rule; the agents' health from
  cilium-dbg status (controllers, cluster health, Hubble, IPAM) with the
  DaemonSet, operator and relay counts; and the flows Hubble saw dropped, counted
  by reason and grouped by source, destination and port. Use when traffic to or
  from pods is refused or times out, a load balancer's pool members go down
  after a network change, an egress call to an external name fails, Hubble or
  an alert reports POLICY_DENIED drops, or a Cilium agent is unhealthy.
runwhen:
  appliesTo:
    types: [kubernetes/daemonset]
    labels: { k8s-app: "cilium" }
  tags: [health, cilium, networking, networkpolicy, hubble]
---

## When to use

A connection to or from a pod is refused, times out or is reset and Cilium is the CNI; a load
balancer (F5 BIG-IP Next for Kubernetes, an ingress) marks backends down after an address change;
an egress call to an external service stopped working after an allowlist change; an alert counts
policy drops.

The target is the Cilium agent DaemonSet (`k8s-app: cilium`, the label the Cilium Helm chart puts
on it, normally `cilium` in `kube-system`). The skill applies to nothing else, so a cluster without
Cilium never offers it. Every task covers the whole cluster;
set `namespace` to the namespace of the pods that suffer to narrow `policies` and `hubble-drops`.

Start with `hubble-drops`: a drop names its reason, so `POLICY_DENIED` from an address range, or to
an external name, tells you which policy question to ask. Then run `policies` with `namespace` set
to the namespace of the dropping endpoint and `cidr` set to the source range (ingress) or `fqdn` set
to the external name (egress). `agent-status` is for drops that are not policy (`STALE_OR_UNROUTABLE_IP`, CT map
errors) or an agent that looks unhealthy.

Permissions: `policies` lists `ciliumnetworkpolicies` and `ciliumendpoints` (namespace or
cluster) and the **cluster-scoped** `ciliumclusterwidenetworkpolicies` and `ciliumcidrgroups`
(needs a ClusterRole; without it the namespace's own policies are still reported, with a
`permission_denied` error per missing kind). `agent-status` and `hubble-drops` run commands in the
agent pods, so they need `pods/exec` in the Cilium namespace (`ciliumNamespace`, default
`kube-system`). Nothing writes.

## What each task tells you

- `policies`: per policy, `valid` (the Valid condition Cilium sets; `validCondition.message`
  says why one is invalid), `description`, `annotations` (often a change number),
  `selectedEndpointCount` and `selectedEndpoints` (`namespace/name` of the CiliumEndpoints its
  `endpointSelector` matches; a CNP only in its own namespace; with `namespace` set a CCNP is
  matched against that namespace's endpoints only), and `rules`: each ingress, egress, ingressDeny
  and egressDeny rule with `cidrs` (fromCIDR/toCIDR, fromCIDRSet/toCIDRSet and the CIDRs of every
  referenced CiliumCIDRGroup), `cidrExcepts`, `entities` (`world`, `cluster`, `host`, ...),
  `endpointSelectors`, `fqdns` (`matchName` or `matchPattern`), `ports` (`8000/TCP`), `l7Rules`
  and `allPeers` (a rule with ports and no peer admits every peer on those ports).
  With `cidr`, each rule has `coversCidr` and each policy `admitsCidrIngress` and
  `admitsCidrEgress` (an allow rule covers it and no deny rule does). With `fqdn`, each egress rule
  has `matchesFqdn` and each policy `allowsFqdnEgress`. `endpoints` lists the endpoints with
  `ingressEnforcing`/`egressEnforcing` (from the CiliumEndpoint status) and `selectedBy`.
- `agent-status`: `daemonSet` (desired, ready, updated, unavailable, misscheduled, images),
  `operator` and `relay` replica counts (null when that Deployment does not exist), and per agent
  pod its node, readiness, restarts and `status`: `cilium`, `kubernetes`, `healthDaemon`,
  `hubble` states (`Ok`, `Warning`, `Failure`, `Disabled`), `version`, `controllers.healthy` of
  `total`, `clusterHealth.reachable` of `nodes`, `ipam.allocated` of `total`, `hubbleFlows`,
  `kubeProxyReplacement`, `encryption`, `modules` (stopped, degraded, ok). `problemFree` is false
  when a state is not Ok/Disabled, a controller fails, a node is unreachable or a module is
  degraded; those agents come first.
- `hubble-drops`: `drops.byReason` counts every dropped flow by reason; `drops.groups` groups
  them by reason, `direction` (INGRESS, EGRESS), `source` and `destination` (`namespace` and
  `workload` with up to five `pods` for an endpoint; `ips` and `names` for an address outside the
  cluster, `reserved` such as `world` or `host`), `port` and `protocol`, with `count`,
  `firstSeen`, `lastSeen` and `nodes`. `source` says how the flows were read (`relay`, `agent`
  or `agents`) and from which pods.

## How to read the result

Outputs are facts, not verdicts.

- **A drop and its policy.** `POLICY_DENIED` on INGRESS from an address range means no policy that
  selects the destination admits that range. Run `policies` on the destination's namespace with
  `cidr` set to one of the drop's `source.ips`: the policy that selects the endpoint shows
  `admitsCidrIngress: false`, and its rules' `cidrs` show the range it does admit. A range that
  moved (a load balancer's SNAT pool, a NAT gateway) and a policy that was not updated look
  exactly like this. On EGRESS to an external name, run `policies` with `fqdn`: an allowlist
  policy with `allowsFqdnEgress: false` no longer lists that name.
- **Enforcement.** An endpoint is only filtered in a direction when some policy selects it for
  that direction (`ingressEnforcing`/`egressEnforcing` true). An endpoint selected by no policy
  allows everything (default allow) unless the cluster runs with `policy-enforcement=always`.
- **Normal drops.** A trickle of `STALE_OR_UNROUTABLE_IP` is traffic to pods that just went away.
  `POLICY_DENIED` of probes from outside the cluster can be expected for a policy that is
  meant to refuse them: compare the source with what the policy is meant to admit.
- **Window and cuts.** Hubble keeps a ring buffer per node (4095 flows by default): a busy node
  forgets older flows sooner than `since`. `reachedMaxFlows: true` means a source returned
  `maxFlows` flows and older drops may be missing; narrow with `namespace` or `node`.
  Lists stop at `maxItems`; `counts` and `byReason` are before the cut.
- **null.** A part that could not be read is null with an error (a forbidden CCNP list, an agent
  whose exec failed). `valid: null` means Cilium has not set the condition yet.
- **Agents.** `clusterHealth.reachable` below `nodes` is node-to-node connectivity loss as seen by
  cilium-health; a single agent reporting it points at that node. `controllers.healthy` below
  `total` names a failing internal controller (see the agent's log).

## What to try next

- Pods behind the drops are not ready or restart: `kubernetes:k8s-workload-health/pod-status`
  on their workload; the agent's own log: `kubernetes:k8s-workload-logs/recent-logs` on the
  `cilium` DaemonSet.
- A drop from a load balancer's SNAT range: compare with the load balancer's configured pool
  (for BIG-IP Next for Kubernetes, the `f5-bnk` plugin's skills) and the change record.
- Nodes in trouble: `kubernetes:k8s-node-health/node-conditions`.
- Anything else Cilium serves (CiliumNodes, identities, BGP): `kubernetes:k8s-base/kubectl`
  (read-only).
