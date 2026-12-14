---
name: f5-bnk-gateway-api
description: >-
  Gateway API as BNK 2.4 implements it: GatewayClasses of the f5.com controller, one Gateway's
  Accepted/Programmed conditions with BNK's reasons, addresses, GatewaySettings reference, F5
  infrastructure annotations, listeners and per-TMM VIP allocations, and the HTTPRoutes, GRPCRoutes
  and L4Routes attached to it with their parent status, backends (Services, InferencePools) and the
  ReferenceGrants that permit cross-namespace backends. Use it when a tenant's endpoint returns 404,
  500 or nothing, a Gateway is not Programmed, a route is not Accepted, or after a route change.
runwhen:
  appliesTo:
    types: [kubernetes, kubernetes/gateway, kubernetes/httproute]
  tags: [f5, bnk, gateway-api, gateway, httproute, referencegrant]
---

## When to use

Target a `kubernetes/gateway` for `gateway-status` and `routes` (or pass `gateway` as
namespace/name from the connection), a `kubernetes/httproute` for that one route, and the connection
for `gateway-classes`. Start with `gateway-status`; when the Gateway is fine but a path fails, use
`routes`.

## What each task tells you

- `gateway-classes`: per f5.com GatewayClass its controllerName, the controller namespace it encodes
  and whether a CNEInstance lives there, Accepted, supported feature count, Gateways using it.
- `gateway-status`: the Gateway's Accepted and Programmed (with reason and message), requested and
  assigned addresses (`requestedAddressesAssigned`), its class, the GatewaySettings from
  `spec.infrastructure.parametersRef` (exists, Accepted, ResolvedRefs), `f5Annotations`, every
  listener (protocol, port, hostname, allowed kinds and namespaces, TLS mode, certificate names,
  `f5.com/minTLSVersion`, attachedRoutes, Accepted/Programmed/ResolvedRefs) with `listenersNotReady`,
  and the VIP's IPAM allocation on each TMM device.
- `routes`: per attached route its hostnames, sections, this parent's Accepted / ResolvedRefs /
  PartiallyInvalid, whether the controller wrote parent status, and each backend: kind, namespace,
  `exists`, `portExists`, `crossNamespace` and the permitting `referenceGrant`; `backendsMissing`,
  `crossNamespaceWithoutGrant`, SSE and Analyzer-weight annotations.

## How to read the result

- Gateway reasons BNK documents: Accepted False ListenersNotValid / UnsupportedAddress; Programmed
  False Invalid / AddressNotAssigned / AddressNotUsable ("Requested IP reservation is out of CIDR
  range": the address is outside the GatewaySettings/Infra listener pool).
- Listener ResolvedRefs False with RefNotPermitted, InvalidRouteKinds or InvalidCertificateRef names
  the broken reference; the certificate Secret itself is never read.
- Route Accepted False: NoMatchingParent (wrong sectionName or port), NotAllowedByListeners
  (allowedRoutes namespaces/kinds), NoMatchingListenerHostname, UnsupportedValue ("Failed to compile
  internal traffic policy"); PartiallyInvalid True means some rules were dropped.
- A route with no backend makes the VIP answer 500; a request matching no rule gets 404.
- A cross-namespace backend without a ReferenceGrant cannot be used even if it exists.
- `withoutParentStatus` lists routes the controller has not written status for (not reconciled yet,
  or parentRefs that point at another controller's Gateway).

## What to try next

- No address: `f5-bnk:f5-bnk-network/ipam` and `f5-bnk:f5-bnk-network/snat-pools`.
- InferencePool backends: `f5-bnk:f5-bnk-ai/inference-pools`.
- Traffic reaches the Gateway but backends fail: `f5-bnk:f5-bnk-tmm/tmm-stats` (`pool_member_stat`,
  `virtual_server_stat`) and `f5-bnk:f5-bnk-network/snat-admission`.
- Policies attached to the Gateway: `f5-bnk:f5-bnk-security/policy-attachments`.
