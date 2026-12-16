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
    conversations/<type>/   conversation.yaml, tasks.yaml (open / post, optional update)
    skills/<skill>/          SKILL.md, tasks.yaml
    templates/agents/<a>/    agent.md, params.yaml, subscriptions.yaml
                             connectors, discovery, events, conversations and skills also hold scripts/ lib/ (own copy, D162) schemas/ tests/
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

## How a plugin gets onto a ring

Organization admins can make plugin versions available in three ways:

- **Release snapshot:** the release snapshot image contains only the exact plugin tags in
  [`snapshot.yaml`](snapshot.yaml). The platform imports it at deployment time, without
  fetching plugin repositories. See [Release plugin snapshots](RELEASE-SNAPSHOTS.md) for
  the build and manifest. A disconnected installation must receive the snapshot image
  and the runtime images its tasks need; publishing a snapshot does not itself deliver
  those images to that installation.
- **Git source:** add an organization git connection, then a plugin source for the repository
  using that connection, and sync it to register tagged plugin versions. Public repositories
  use the `public` auth method without a credential; private repositories use the token
  auth method with a read-only HTTPS token stored in the RunWhen store. The organization's
  `trustedSources` policy must allow the repository URL before its plugins can be installed. See
  [plugin-tools](plugins/plugin-tools/README.md) for sync behavior and runtime prerequisites.
- **Upload:** upload a plugin archive to the organization catalog. The platform validates
  and compiles it before registering its version, without a git source.

Registration makes a version available in the catalog. Install that version into a
workspace before running its tasks. Organization policy also governs installation:
snapshots are trusted automatically, while uploads require `upload://papi` in
`trustedSources`; plugin allow and block rules still apply.

## Linear issue conversations

Linear 0.5.0 lets an agent answer on the issue that started its run. An output can also open a
conversation on an existing issue, posting its summary and Continue link. A new comment from a
person continues that conversation; edited comments do not start another turn. Replies use the
existing `issue.changed` event and the same Issues and Comments webhook registration.

Give the Linear API key Read access to observe issues and **Write access to reply**. The
`issue-agent` template uses `say` for its own conversation. The `add-comment`, `update-comment`
and `set-issue-state` skills remain available for other issues and status changes.

Before enabling conversation replies for an existing 0.4.2 agent, republish it with the new
`say` template. Saved instructions that still call `add-comment` or `update-comment` can
produce a second comment alongside the platform's automatic final reply after upgrading.

Comments with the same source timestamp may be combined. An issue change simultaneous with a
comment may also produce an extra update when Linear does not distinguish the two activities.
