"""prometheus_base: the prometheus plugin's code, one copy per folder (every folder is self-contained).

client     one Prometheus HTTP API v1 GET through curl, recorded and replayed like any CLI call
util       times, durations, numbers and bounds (pure)
check      the connector's check: one cheap read per API family a rule names
query      instant and range PromQL queries, metric names with their metadata
rules      alerts and alerting/recording rules with group health
targets    scrape targets: health, last error and scrape duration per job
discovery  scrape jobs as resources (from `up`)
explore    api-get: one GET of an allow-listed /api/v1 read path
signals    the curated AI-factory health signals (GPU, BNK TMM, F5 EPP, Dynamo, Hubble, InfiniBand)
"""
