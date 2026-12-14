---
name: f5-bnk-explore
description: >-
  Run one allow-listed, read-only TMM debug command in a BNK TMM pod and get its output (parsed for
  tmctl tables and show bgp summary): any `tmctl` table, OcNOS `cmlsh -e "show ..."` commands,
  `configview` lookups and `bdt_cli` route/arp/check/connection list. For exploring BNK's data plane
  and as a fallback when no other f5-bnk task covers the question. Never changes anything.
runwhen:
  appliesTo:
    types: [kubernetes]
  tags: [f5, bnk, explore, tmm, tmctl, cmlsh]
---

## When to use

When the question needs a TMM view no other f5-bnk task returns: another tmctl table
(`profile_udp_stat`, `dns_cache_resolver_stat`, `tmm/flow_redir_stats`, ...), the BGP table
(`cmlsh -e "show ip bgp"`, `show bgp l2vpn evpn`, `show nvo vxlan tunnel`), a configuration object as
TMM sees it (`configview uuid <id>`), or TMM's routes and ARP (`bdt_cli route`, `bdt_cli arp`).
Prefer the specific tasks when they fit: they parse and join more.

## What each task tells you

- `tmm-cli`: the pod, node and container used, the exact argv, the output (cut at maxOutputBytes,
  `truncated` says so) and, for tmctl and `show bgp summary`, `parsed` rows.

## How to read the result

- The command runs in the first running TMM pod unless `pod` names one; TMMs differ (one per DPU),
  so name the pod when comparing.
- Refused commands fail with invalid_input before anything runs: anything not on the allow-list,
  shell syntax, bdt_cli connection delete or logLevel, tcpdump, core-tmm.
- tmctl counters are cumulative since TMM started.

## What to try next

- Recurring questions deserve their own task: ask for one, or use `f5-bnk:f5-bnk-tmm/tmm-stats` for
  the common tables and `f5-bnk:f5-bnk-bgp/bgp-summary` for sessions.
