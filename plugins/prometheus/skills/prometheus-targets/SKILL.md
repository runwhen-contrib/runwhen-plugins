---
name: prometheus-targets
description: >-
  List Prometheus's scrape targets: per job how many are up or down, and each target's health, last scrape
  error, last scrape time and duration, scrape URL and labels, down first. Use when a metric is missing or
  stale, when an exporter (DCGM, node-exporter, an application) may have stopped reporting, or to see what a
  job scrapes and how often.
runwhen:
  appliesTo:
    types: [prometheus]
  tags: [prometheus, targets, scrape, exporters]
---

## When to use

- A query returns nothing or a series stops: is its target down? `list-targets` with `job` set to the
  series' job.
- "Which exporters are failing": `health` down.
- How often a job is scraped (`scrapeIntervals`) and how slow it is (`maxScrapeSeconds`).

## What each task tells you

- `jobs`: per job `targets`, `up`, `down`, `unknown`, `scrapePools`, `scrapeIntervals`, `maxScrapeSeconds`,
  jobs with down targets first.
- `items`: per target `job`, `instance`, `health`, `lastError` (Prometheus's own text, e.g. `connection
  refused`, `context deadline exceeded`, `server returned HTTP status 401`), `lastScrape`,
  `lastScrapeSeconds`, `scrapeUrl`, `labels` (namespace, pod, service, node where relabeling kept them).
- `droppedTargets`: how many discovered targets relabeling dropped.

## How to read the result

- `down` with `connection refused` or `no route to host`: the exporter or its pod is gone; `context
  deadline exceeded`: it answers too slowly (compare `lastScrapeSeconds` with `scrapeTimeout`).
- A target that is missing entirely (not down) was not discovered: its Service or ServiceMonitor labels
  changed. Compare with `prometheus:prometheus-explore/api-get` on `status/config`.
- A Thanos, Mimir or managed querier may not serve targets at all (`not_found`): ask the Prometheus that
  scrapes them.

## What to try next

- `prometheus:prometheus-query/instant-query` on `up{job="<job>"} == 0` for the same answer from the query API.
