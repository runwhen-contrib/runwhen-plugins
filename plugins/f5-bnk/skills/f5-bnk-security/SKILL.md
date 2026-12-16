---
name: f5-bnk-security
description: >-
  BNK 2.4 security policy: SecPolicy and NetPolicy attachments (targets, extensions, cross-namespace
  labels, oldest-wins conflicts and what each Gateway effectively gets), AFM firewall policies with
  their rules and the address, port and rule lists they name, global firewall options, F5BigDdosGlobal
  vectors and mitigation mode, F5BigLogProfile and F5BigLogHslpub (HSL to the SIEM). Use it when a
  tenant's traffic is rejected or not blocked at the Gateway, a policy seems to have no effect,
  firewall or DDoS events stop reaching the SIEM, or after a security CR change.
runwhen:
  appliesTo:
    types: [kubernetes]
  tags: [f5, bnk, security, afm, firewall, ddos, logging, hsl]
---

## When to use

In BNK, a SecPolicy attaches F5BigFwPolicy, F5BigLogProfile and F5BigDdosGlobal to a Gateway,
GatewayClass or EgressGateway; a NetPolicy attaches iRules, persistence and TCP settings to a
Gateway listener. A policy that exists but is attached nowhere, attached to a missing listener, or
overridden by an older one does nothing. Start with `policy-attachments`, then `firewall-policies`
for rule content and `ddos-logging` for DDoS and log delivery.

## What each task tells you

- `policy-attachments`: one row per policy target: the target and listener section, `targetFound`,
  each extension with `exists` and `ready`, the controller's `acceptedByController` (from
  status.ancestors, when written), `problems`, and `overriddenBy` (GEP-2648: two policies with the
  same extension kind on the same target and section, the older one wins); `effectiveByTarget` lists
  what each target actually gets.
- `firewall-policies`: per F5BigFwPolicy its READY and message, rules (action, protocol, source and
  destination addresses, lists, ports, namespaces, logging), `unresolvedLists` (named lists that
  exist nowhere), `listsInOtherNamespaces`, `attachedBy`; `notAttached`; global firewall options
  (default action and logging).
- `ddos-logging`: DDoS globals (vectors with state and thresholds, `hardwareOffload` when
  forceSwDos is false, HSL publisher and whether it exists), log profiles (publisher, events on and
  off), HSL publishers (pools and endpoints, syslog and IPFIX outputs, the ids token counting can
  name).

## How to read the result

- `problems` on a row explain why an attachment cannot work: a missing target, listener or
  extension, an F5BigDdosGlobal on anything but a GatewayClass, or a cross-namespace target without
  the `secpolicy.gateway.k8s.f5.com/allowed-cross-namespace` label.
- `exists: null` means the extension kind could not be read (a scoped permission error says why),
  not that it is missing.
- READY is the CR's Programmed condition ("CR config sent to all grpc endpoints"): the AFM pod
  compiled it and sent it to every TMM. READY false points at the CR's message.
- `listsInOtherNamespaces`: the docs do not say whether BNK resolves list names across namespaces;
  confirm with `f5-bnk:f5-bnk-explore/tmm-cli` (`tmctl -d blade fw_rule_stat`) before blaming it.
- A rule with `logging: false` never reaches the SIEM even when the log profile is fine.

## What to try next

- Rule hit counts on the TMMs: `f5-bnk:f5-bnk-tmm/tmm-stats` with `fw_rule_stat` or `dos_stat`.
- Gateway listeners: `f5-bnk:f5-bnk-gateway-api/gateway-status`.
- Token-counting usage records use the same HSL publishers: `f5-bnk:f5-bnk-ai/token-counting`.
