# Jenkins

Connects RunWhen to a Jenkins controller through its remote-access API (`/api/json`): agents read jobs
and folders, builds with their causes and parameters, console logs and the build queue, and react to jobs
that start failing and recover. Nothing in this plugin writes to Jenkins.

## Connect

1. Give RunWhen a Jenkins user, ideally a dedicated service user, with **Overall/Read** and **Job/Read**
   (everywhere, or on the folders RunWhen should see).
2. Signed in as that user, open the user menu › **Security** › **API Token** › **Add new Token**, and copy
   the token.
3. Store the user id under the key `userId` and the token under `apiToken` in a Kubernetes Secret, a
   Vault path or a file.
4. Create a connection with the `api-token` method: `controllerUrl` is scheme and host only
   (`https://ci.example.com`); a controller served under a path (`https://ci.example.com/jenkins`) also
   sets `contextPath` to `/jenkins`. The check proves Overall/Read and Job/Read with reads; Jenkins has no
   API that lists a user's permissions, so any other permission is reported `unverified`.

Each controller is its own connection.

## What it adds

| Kind | Name | What |
|---|---|---|
| connector | `jenkins` | User + API token (Basic) connection; `check` probes `/me/api/json`, `/api/json` and per-item reads |
| discovery | `jenkins` | `folder` and `job` resources named by percent-encoded full name, `owns` (folder to item) and `triggers` (downstream job) edges |
| event | `job.failing` | `created` when a job's build fails or turns unstable, `updated` on further failures, `closed` when a build passes again, `deleted` if a failing job is removed; polled every minute |
| skill | `jenkins-jobs` | `list-jobs` (status of every job under a folder), `get-job` (one job or folder in full) |
| skill | `jenkins-builds` | `list-builds`, `get-build` (causes, parameters, tests, changes), `get-build-log` (console tail or matching lines), `list-queue` |
| skill | `jenkins-explore` | `api-get`: one GET of an allow-listed JSON read path (explore task) |

## Develop

```
rwtask validate plugins/jenkins
python -m pytest plugins/jenkins/tests/unit -q
rwtask test connector-jenkins --plugin-dir plugins/jenkins     # also discovery-jenkins, event-jenkins-job-failing, jenkins-jobs, jenkins-builds, jenkins-explore
```

Every folder carries the same `lib/jenkins_base` package; `connectors/jenkins/lib` is the copy to edit,
then copy it to the others. Fixtures named `sut-*` were recorded against rw-sut topology 212 (two simulated
controllers, `jenkins-eu` and `jenkins-us`); the others are hand-written from Jenkins' documentation, which
each file's header says.
