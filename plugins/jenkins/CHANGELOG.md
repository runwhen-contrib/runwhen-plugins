# Changelog

## 0.4.1

- `check` with no rules fails with permission_denied when `GET /me/api/json` answers 403 or answers as the
  anonymous user, instead of passing: neither proves the credential reached Jenkins.

## 0.4.0

- Breaking: auth method `api-token` reads the keys `userId` and `apiToken` again, in place of 0.2.0's one key,
  `credentials`, holding `<user id>:<API token>`. That one key was a workaround for papi holding one secret key
  per plugin connection; papi has taken per-field credential references since 468-platform#4567. Re-point an
  existing connection's reference at a Secret (or RunWhen store entries) with the two keys. The environment the
  auth script writes is unchanged, so tasks and fixtures are too.

## 0.3.0

- Declare the job subject and expose its canonical `jobKey` in event payloads for the conversation v2 SDK. Long job names retain their existing bounded key. No permission changes.

## 0.2.0

- Auth method `api-token` reads one secret key, `credentials`, holding `<user id>:<API token>`, in place of
  `userId` and `apiToken`. papi holds one key of a plugin connection's credential (`credentialRef.keys` is for
  its generic integration only, E_INPUT_KEYS), so 0.1.0's two-key credential could not be connected. The
  script splits on the first `:`; a token may contain one. Breaking: rewrite an existing Secret as one key.

## 0.1.0

- New plugin for Jenkins (controller remote-access API, JSON).
- Connector `jenkins`: credential type `jenkins/api-token` (`JENKINS_URL`, `JENKINS_USER_ID`,
  `JENKINS_API_TOKEN`), auth method `api-token` (a user id and API token from a Secret, Vault or a file, plus
  the `controllerUrl` and optional `contextPath` inputs). Permissions are Jenkins permissions, optionally on
  one item (`{permission: Job/Read, item: Folder/job}`); `check` proves Overall/Read and Job/Read with reads
  and reports any other permission unverified.
- Discovery: `folder` and `job` under the connection, named by percent-encoded full name, with `owns` and
  `triggers` edges, every 30 minutes; `rootFolder`, `includeBranchJobs` and `maxItems` settings.
- Event `job.failing` (subject `job`): a poll every minute emits `created`, `updated`, `closed` and
  `deleted` for a job's red streak. Match fields: folder, job, result, trigger; `folder` is pushed down.
- Read-only skills: `jenkins-jobs` (list-jobs, get-job), `jenkins-builds` (list-builds, get-build,
  get-build-log, list-queue) and the explore task `jenkins-explore/api-get`.
- Required permissions: Overall/Read, Job/Read.
