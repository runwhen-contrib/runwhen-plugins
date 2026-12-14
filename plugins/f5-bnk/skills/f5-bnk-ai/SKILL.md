---
name: f5-bnk-ai
description: >-
  BNK 2.4's AI features: InferencePools with their F5 endpoint picker (F5EPP: engine vllm, dynamo or
  sglang, NATS URL, block size, readiness, the model-server endpoints the pool selects), the picker's
  logs counted for NATS authorization errors and lost KV-cache events, the k8s.f5.com/ai-token-counting
  annotation on Gateways (limits, enforcement, HSL publisher), and F5BigAnalyzer weights. Use it when
  LLM latency (time to first token) rises with every CR Ready, inference requests fail or queue,
  tenants get 429s or 401 user_identity_missing, or AI load-balancing weights look wrong.
runwhen:
  appliesTo:
    types: [kubernetes, kubernetes/gateway]
  tags: [f5, bnk, ai, inferencepool, epp, dynamo, token-counting, analyzer]
---

## When to use

BNK's F5 endpoint picker (an F5EPP per InferencePool) chooses the model-server pod for each request;
with engine `dynamo` it follows the workers' KV-cache events over NATS to send a request where its
prefix is cached. Start with `inference-pools` for configuration and readiness, then `epp-logs` to
see whether the picker actually receives KV events. `token-counting` targets a Gateway or reads every
Gateway; `analyzers` covers intelligent load balancing (F5BigAnalyzer).

## What each task tells you

- `inference-pools`: per pool its selector and target ports, `endpoints` (model-server pods selected,
  ready, the not-ready ones), the endpoint picker Service (exists, exposes the port, failureMode),
  each parent Gateway's Accepted/ResolvedRefs, the routes that use it, and its F5EPP: engine, mode,
  `natsUrl` (credentials stripped; `natsUrlHasCredentials`), block size, tokenizer, replicas ready,
  Accepted/ResolvedRefs/Programmed/Available, `namespaceAllowedByCneInstance`.
- `epp-logs`: per F5EPP its pods, the log window and `facts`: `natsAuthorizationErrors`,
  `natsDisconnects`, `kvEventStreamProblems` (count, newest line, last seen), plus message groups
  with `fieldValues` (for example the scheduling profile or endpoint mix).
- `token-counting`: per Gateway whether counting is enabled, user id source and header, fallback to
  IP, enforcement, policy, per-model limits, action, token source, HSL publisher and whether it
  resolves, unknown keys and parse problems; the semantic cache and LLM router annotations.
- `analyzers`: per F5BigAnalyzer its schedule, script, metrics and data sources (no passwords), the
  routes it steers with the weights it last wrote; intelligentLB per CNEInstance and the analyzer
  Deployments.

## How to read the result

- Every CR Ready but `natsAuthorizationErrors` or `kvEventStreamProblems` climbing: the picker lost
  its KV-event feed (for example NATS turned on token auth and the F5EPP's `natsURL` carries none).
  It then schedules by load alone, prefix-cache hits fall and time to first token rises, with no error
  anywhere else. Fix the F5EPP's NATS credentials.
- `endpoints.ready` below `total`: model-server pods are not ready (crash loops, pending on GPUs):
  the pool has less capacity; check the workers.
- `namespaceAllowedByCneInstance: false`: the CNEInstance's `eppNamespaces` does not include this
  namespace, so the controller will not reconcile the F5EPP.
- Token counting: `action: drop` answers 429 over the limit; `fallbackToIp: false` with no API key
  answers 401 user_identity_missing; `hslPublisherResolves: false` means usage records go nowhere.
- `analyzers` empty with intelligentLB false is the normal state when the feature is unused.

## What to try next

- Lost KV events: the Dynamo side (`kubernetes:k8s-dynamo-health`), NATS logs
  (`kubernetes:k8s-workload-logs/recent-logs` on dynamo-platform-nats), Prometheus
  `f5_epp_prefix_index_lookups_total` hit/miss and `f5_epp_kv_event_lag_seconds` (prometheus plugin).
- Workers not ready: `kubernetes:k8s-gpu-operator-health`, `kubernetes:k8s-workload-health/pod-status`.
- Routing to the pool: `f5-bnk:f5-bnk-gateway-api/routes`.
- 429s: `f5-bnk:f5-bnk-tmm/tmm-stats` with `profile_http_stat`.
