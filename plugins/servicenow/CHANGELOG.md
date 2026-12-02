# Changelog

## 0.2.1

- The `ticket-agent` template's model is `primary: chat` (was `primary: standard, helpers: [fast]`): `standard` is not a
  platform tier and `fast` can be Azure-only, so agents created from the template fell back to a model the
  gateway refused (502).

## 0.2.0

- Plugin format v2 (D158 D159 D160 D162): the connector, discovery and platform tasks move out of
  `integration/` and the `*-base` skills into `connectors/`, `discovery/`, `events/` folders; each item carries its own `lib/`. **Breaking:** task refs
  change (`snow-base/check` is `connector-servicenow/check`; the four poll and refetch tasks move to `event-servicenow-*`), and the connection is the resource root: resource paths are `servicenow/connections/<connection>/...`, the
  root type `instance` and the `root.canonicalKey` outputs are gone.
- `events/*/event.yaml` declare `matchFields` (and `incident.updated` `followUps: true`, replacing `updates:`); the
  refetch task takes `ref` (was `id`); the poll and refetch tasks no longer take `principal` (a `principal` setting
  holds it for recorded runs; a live run reads `SNOW_USERNAME`). The agent template subscribes with `event:`.
