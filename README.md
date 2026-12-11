# runwhen-plugins

The V13 content repo. Each plugin bundles one or more connectors (their resource types,
facets and credential shapes, data only) with the skills that target them, and
each skill holds the tasks that do the work: plugin -> connector -> skills ->
tasks. All plugins live in this one repo; each is versioned and released
independently with its own `<plugin>/vX.Y.Z` tag.

## Layout

```
plugins/
  <plugin>/                  kubernetes, postgres, azure, aws, gcp, linear, servicenow, github, slack, misc,
                             plugin-tools; estate APIs: dynatrace, xmatters, harness, jenkins,
                             carbon-black-app-control, zabbix, bigpanda, netcool
    plugin.yaml              name, version, description, requires
    connectors/<connector>/  connector.yaml (credential types, auth methods, check), auth/, tasks.yaml
    discovery/<connector>/   discovery.yaml, types.yaml (below the connection root, D160), tasks.yaml
    events/<event>/          event.yaml (matchFields, sources), tasks.yaml (poll / refetch)
    skills/<skill>/          SKILL.md, tasks.yaml
    templates/agents/<a>/    agent.md, params.yaml, subscriptions.yaml
                             connectors, discovery, events and skills also hold scripts/ lib/ (own copy, D162) schemas/ tests/
ci/                          repo tooling (changed-plugin selection, tag checks) and its tests
runtimes/                    runtime images plugin tasks run in (universal@1), with their runtime.yaml
porting/                     classic-bundle inventory and parity tracking
.github/workflows/           per-plugin CI and release
```

## Working here

- [CONTRIBUTING.md](CONTRIBUTING.md): the porting checklist every ported skill follows.
- [RELEASING.md](RELEASING.md): version bump rules and per-plugin tags.
- [runtimes/README.md](runtimes/README.md): the runtime images, their `runtime.yaml` and release flow.

The **generic connector** supplies `generic/env`, `generic/bearer` and `generic/basic` credential types for tasks that use an existing connection without a vendor-specific connector.
