# Changelog

## 0.2.1

- `check` with no rules fails with the probe's own error when the user lookup failed and the default probe
  (`problem.get`) answered an error that is not a refusal, instead of passing: nothing proved the token.

## 0.2.0

- Declare the problem subject and its existing event identity field for the conversation v2 SDK. No permission changes.

## 0.1.0

- New plugin for Zabbix (API 6.4+, JSON-RPC 2.0).
- Connector `zabbix`: credential type `zabbix/api` (`ZABBIX_URL`, `ZABBIX_AUTH`, `ZABBIX_AUTH_TYPE`), auth
  methods `api-token` (an API token sent as `Authorization: Bearer`) and `password` (user.login, the
  session id sent the same way), both with the `frontendUrl` and `apiPath` inputs. Permissions are API
  methods (`{method: problem.get}`); `check` reads the user's role with user.checkAuthentication and
  role.get and decides each method as Zabbix does, and falls back to one limit-1 read per method.
- Discovery: `host-group` and `host`, named by groupid and hostid, with `member_of` edges, every 30
  minutes; `hostGroups`, `monitoredOnly` and `maxItems` settings.
- Event `problem.changed` (subject `problem`): a state-diff poll of problem.get every minute emits
  `created`, `updated`, `closed` and `deleted`. Match fields: severity, host, hostGroup, tag.
- Read-only skills: `zabbix-problems` (list-problems, get-problem, list-events), `zabbix-hosts`
  (find-hosts, get-host), `zabbix-items` (find-items, get-history, get-trends) and the explore task
  `zabbix-explore/api-call`.
