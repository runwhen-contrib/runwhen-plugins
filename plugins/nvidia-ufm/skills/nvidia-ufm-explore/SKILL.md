---
name: nvidia-ufm-explore
description: >-
  GET any allow-listed NVIDIA UFM Enterprise REST read path (resources/systems, ports, links, modules;
  app/events, alarms, unhealthy_ports, unhealthy_devices, non_optimal_ports, ufm_version, ufm_config;
  periodic_health reports; system_monitoring; telemetry; monitoring/attributes, inventory, congestion)
  with any query parameters, and read the raw JSON. Use when no other UFM skill fits the question, or
  to explore what UFM holds before a specific skill exists. Read-only; never reaches tokens, users,
  roles or credentials.
runwhen:
  appliesTo:
    types: [nvidia-ufm]
  tags: [nvidia-ufm, infiniband, explore, api]
---

## When to use

- The question needs a path or a parameter the other skills do not expose: HCA and switch modules
  (`resources/modules?type=hca&system=<guid>`), ports UFM marks non-optimal (`app/non_optimal_ports`),
  devices OpenSM holds unhealthy (`app/unhealthy_devices`), the inventory summary
  (`monitoring/inventory`), the last periodic fabric health report (`periodic_health/last_report`), a
  telemetry query the telemetry skill does not build (`type=topX`, other attributes).
- Reading the raw answer of a route another skill summarizes, to see fields it leaves out.

## What it tells you

- `path` is the route sent, relative to the connection's API prefix (an access-token connection uses
  /ufmRestV3, a Basic one /ufmRest; a path given with any of /ufmRest, /ufmRestV2 or /ufmRestV3 is sent
  under the connection's own). `body` is UFM's answer unchanged, except that long lists are cut from
  the end to stay under `maxBytes`; `truncated` and `omitted` say what was cut (`$` is the top-level list).
- Errors come back as task errors with UFM's message: `not_found` for an unknown name or a route this UFM
  does not serve, `invalid_input` for a bad parameter, `permission_denied` when the identity's role may
  not read the route (403) or the credential was refused (401).

## Parameters

- List parameters go as JSON lists or as UFM's own text: `{"attributes": ["SymbolErrorCounter"]}` and
  `{"attributes": "[SymbolErrorCounter]"}` send the same thing.
- Useful filters: `resources/systems?type=switch|host&role=core|tor|endpoint&model=<sku>`,
  `resources/ports?system=<guid>&active=true&high_ber_only=true&cable_info=true`,
  `resources/links?system=<guid>&cable_info=true`, `app/events?severity=Critical&object_name=<port>`,
  `app/alarms?device_id=<guid>`, `resources/ports?rpp=50&page_number=1` (paged answers carry
  `total_resources` and `data`).

## What to try next

- Prefer `nvidia-ufm:nvidia-ufm-systems`, `nvidia-ufm-ports`, `nvidia-ufm-links`, `nvidia-ufm-events`
  and `nvidia-ufm-telemetry` when they fit: their outputs are compact, typed and bounded.
