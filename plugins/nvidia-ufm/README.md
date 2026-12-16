# NVIDIA UFM Enterprise

Connects RunWhen to NVIDIA UFM Enterprise (REST API, 6.26) managing an InfiniBand fabric: agents read the
fabric's switches and hosts, ports, links, alarms and events, and port counters over time, and react to UFM
alarms as they are raised, recur and clear. Nothing in this plugin writes to UFM.

## Connect

1. In UFM, open **Settings › User Management › New** and create a user in the **Monitoring Only** group
   (RunWhen only reads).
2. Signed in as that user, open **Settings › Access Tokens** and create a token (or
   `POST /ufmRest/app/tokens` with the user's credentials). Store it under the key `accessToken` in a
   Kubernetes Secret, a Vault path or a file.
3. Create a connection with the `access-token` method and the UFM server URL, scheme and host only
   (`https://ufm.example.com`). Set `verifyTls: false` only for a UFM still on its self-signed certificate.

Without tokens, the `basic` method takes the same user as one key, `credentials`, holding
`<username>:<password>` (a local or LDAP user). The token method calls `/ufmRestV3`, Basic calls `/ufmRest`;
the routes are the same.

## What it adds

| Kind | Name | What |
|---|---|---|
| connector | `nvidia-ufm` | Access-token or Basic connection; `check` proves the credential and probes each declared GET route (UFM's role reads are System_Admin only) |
| discovery | `nvidia-ufm` | `switch` and `host` resources named by system GUID, with model, firmware, state and port count, and `connects_to` edges from UFM's links |
| event | `alarm.changed` | `created` when UFM raises an alarm, `updated` when its event count grows (another flap), `closed` when it clears; a poll every minute |
| skill | `nvidia-ufm-systems` | `list-systems`, `get-system` (with every port's state, speed, width, BER severity and peer) |
| skill | `nvidia-ufm-ports` | `list-ports`, `get-port` (cable and recent symbol errors, link downs and effective BER), `list-unhealthy-ports` |
| skill | `nvidia-ufm-links` | `list-links` (both ends, width, severity, cable) |
| skill | `nvidia-ufm-events` | `list-alarms`, `get-alarm`, `list-events` |
| skill | `nvidia-ufm-telemetry` | `port-telemetry`: counters and BER of up to 20 ports over a window |
| skill | `nvidia-ufm-explore` | `api-get`: one GET of an allow-listed read path (explore task) |

Permissions are UFM REST routes and methods, as UFM's role access control lists them
(`{route: /resources/ports, method: GET}`); every task is a GET.

## Develop

```
rwtask validate plugins/nvidia-ufm
python -m pytest plugins/nvidia-ufm/tests/unit -q
rwtask test connector-nvidia-ufm --plugin-dir plugins/nvidia-ufm     # also discovery-nvidia-ufm, event-nvidia-ufm-alarm, nvidia-ufm-ports, ...
```

Fixtures named `sut-*` were recorded against rw-sut topology 215 (a simulated UFM 6.26 over a rack's NDR
fabric, healthy and with a failing InfiniBand link); the others are hand-written from UFM's REST API guide,
which each file's header says.

## Not yet verified against a live UFM

The fixtures cover these from the vendor's documentation; a real system may differ.

- A `denied` verdict from a real 403 for a custom role (rw-sut enforces no UFM roles), and whether UFM
  answers a route a role may not call with 403 before it looks the name up (the check relies on it).
- The telemetry history answer: rw-sut answers per member, UFM's guide documents a by-time shape; both
  are parsed, and the attribute names (SymbolErrorCounter, Effective_BER, ...) follow UFM telemetry.
- Alarm fields: UFM's guide documents `event_type` and `event_count`; rw-sut sends `event_type_id` and a
  numeric `counter`. Both are read. UFM timestamps are read as UTC.
- TLS with `verifyTls: false` against a self-signed UFM, and a UFM HA pair behind its virtual IP.
- The sync push of discovery to a real platform (`RW_SYNC_CREDENTIAL`).
