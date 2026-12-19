# universal@1

The one runtime image for V13 skills. A skill names it as `universal@1`; the plugin registry
serves the newest `runtimes/universal/vX.Y.Z` release of major 1, with the image and its index
digest. Image: `ghcr.io/runwhen-contrib/runwhen-plugins-runtime-universal`.

## What is in it

Built on the rw-task base from `runwhen-contrib/rw-tasks-codecollection` (the pin in `BASE_IMAGE`,
see Dockerfile): python 3.12, the `runwhen-capability` SDK with `google-re2`, `kubectl`,
`yq`, `jq`, `curl`, `psql`, `redis-cli`, and the non-root `runwhen` user. This runtime adds:

| Added | How it is pinned |
| --- | --- |
| `git`, `tzdata` | Debian packages (not version-pinned; the pushed digest is the pin) |
| `ssh`, `scp`, `sftp`, `ssh-keygen`, `ssh-keyscan` | OpenSSH portable built from the upstream release tarball (sha256 from the release notes) in a build stage; named in `/usr/share/runwhen/sbom/openssh.cdx.json` |
| `kubectl`, `yq` (replacing the base's) | release binary by version, sha256 per arch |
| `gke-gcloud-auth-plugin` | Cloud SDK component tarball by revision, sha256 per arch |
| `helm`, `oc`, `flux`, `argocd` | release tarball or binary by version, sha256 per arch |
| `aws` (CLI v2) | `awscli-exe-linux-<arch>-<version>.zip`, sha256 per arch |
| `az` | PyPI into its own venv `/opt/az`, `requirements-az.txt` with hashes |
| `gcloud` | Google's apt repository at an exact version, repository key pinned by sha256; `bq`, `gsutil`, `gcloud-crc32c` and the bundled python are removed |

It also runs `apt-get upgrade`, so the base's Debian packages carry every fix published by build
time, and removes the `mount` package.
| `requests`, `PyYAML`, `jmespath`, `python-dateutil`, `kubernetes`, `boto3`, and the database clients `PyMySQL`, `oracledb` (thin mode) and `python-tds` | `requirements.txt` with hashes, installed into the SDK venv |

The Dockerfile has a comment with the vendor's checksum URL at every pinned download. Builds are
`linux/amd64` and `linux/arm64` only.

The image sets no `CLOUDSDK_CONFIG`, `AZURE_CONFIG_DIR` or AWS config path: the SDK points each CLI
at a private directory for the task run. Update checks, usage reporting, prompts, the aws pager
and az telemetry are off.

`requirements.in` repeats the versions the base already ships for what the SDK depends on, so the
lock never moves them. One exception: `python-dateutil` is `2.9.0.post0` (the base has 4.0.0)
because `botocore` requires `< 3`; `pip check` passes for the whole venv. `SDK_VERSION` in the
Dockerfile checks the package version in `runtime.yaml` `tools.runwhen-capability`. `SDK_REF`
pins the installed SDK to `e6b03bd29966e7213b3dc43129864ef7db5518e5`, replacing the base's SDK
without resolving its dependencies. Build and smoke checks verify pip's recorded git commit;
smoke also verifies the dependency-aware validate/compile APIs and executes a Python task with
more than 1 MiB of inputs through the private file transport. A package version of `0.7.0`
alone cannot distinguish these unreleased SDK changes.

Universal **1.2.2** moves the SDK to a commit that combines per-field credential references
(`fieldRefs`, SDK PR 70) and private file task inputs (PR 71, pinned in the source after 1.2.0
and never built as a release). 1.2.0 and older resolve a connection's credentials as one reference
and refuse a `fieldRefs` lease, so they must not run on a platform that issues per-field leases.
1.2.2 was never pinned or tagged: 1.3.0 ships the same SDK commit and supersedes it.

Universal **1.3.0** adds the database clients in one release, so new database plugins need no runtime change:

| Family | Client | Covers |
|---|---|---|
| MySQL | `PyMySQL` 1.1.2, pure Python | MySQL, Aurora and RDS for MySQL (IAM tokens over the cleartext plugin), Cloud SQL for MySQL, MariaDB |
| Postgres | the base's `psql` (libpq) | Postgres, Aurora and RDS for PostgreSQL, Cloud SQL for PostgreSQL, AlloyDB |
| Oracle | `oracledb` 26.2.0 in thin mode | Oracle Database 12.1 and later: on-premises, RAC, Exadata, RDS for Oracle, Autonomous Database (TLS, or mutual TLS with a PEM wallet) |
| SQL Server | `python-tds` 1.17.1, pure Python | SQL Server, Cloud SQL for SQL Server |

IAM tokens come from what the image already has: boto3 for RDS and Aurora, gcloud for Cloud SQL. Two things are left
out on purpose, because each would add native libraries to scan: Oracle Instant Client (thick mode, needed only for
Oracle 11gR2 or for Native Network Encryption without TLS) and the Cloud SQL Auth Proxy (needed only where an instance
enforces connectors). `cryptography` (oracledb's dependency) bundles OpenSSL in its wheels; bump it when OpenSSL
advisories land.

The `digests` block lists the previous release (1.2.0) until 1.3.0 is built and pinned; until then, tasks that need
these clients fail with `dependency`.

Universal **1.3.0** is also a security rebuild. Trivy on its first build (`sha-398207b`, never pinned) reported
1 CRITICAL and 192 HIGH findings per platform. This build removes the CRITICAL and about 70 of the HIGHs.
What changed:
- **Debian packages:** `apt-get upgrade` takes every Debian fix published by build time (openssl, glibc,
  zlib, zstd, pcre2, shadow, apt). `mount` is removed.
- **ssh:** OpenSSH 10.6p2 is built from source. Trixie's `openssh-client` has CVE-2026-60002 (CRITICAL)
  and five HIGHs that Debian rates `<no-dsa>`, and scanners report them even against the trixie-backports
  build.
- **kubectl and yq:** this image replaces the base's copies with kubectl 1.37.4 and yq 4.55.1.
- **Other bumps:** argocd 3.6.7, oc 5.0.7, gke-gcloud-auth-plugin 0.5.22, gcloud 596.0.1 (without `gcloud-crc32c`),
  AWS CLI 2.44.4 (bundled Python 3.14.10), and semver 3.2.2 in the az venv.

The remaining HIGHs are in Debian packages with no fix and in Go binaries waiting for upstream
releases built with Go 1.27.5 or 1.26.12. The `trivy` job fails a change that leaves any CRITICAL in
the image, fixed upstream or not, because customers' scanners count both.

## Public git access, conversation tasks and publication

Universal **1.1.3** added the explicit credential-free reference (`kind: none`) that plugin-tools
2.2.0 uses to sync public git repositories; 1.1.2 and older refuse that auth plan.

Universal **1.1.4** adds optional conversation `message.outcome`, `message.revision`
and `message.author`, with outcomes restricted to final messages. The Dockerfile,
smoke, PR checks and conversation-plugin release entries pin the merged SDK commit.

Conversation tasks without this metadata need 1.1.2 or newer. The 1.1.1 SDK refuses
`conversations/<name>` lease task directories and scalar output names such as `root_ts`.
The offline conversation smoke runs an inline lease through the SDK child runner and checks
that `operationStartedAt` stays a string and `message.summary` plus `message.links.continue`
and the review metadata reach the task unchanged. It also checks that the SDK
refuses an outcome on progress messages. It makes no provider calls. Dependency-aware
compilation remains
available for the separately delivered plugin-tools 2.2.0 task archive.

After this PR merges to main, wait for the runtime-universal workflow to build, smoke-test
and publish both architectures. Open a separate PR pinning the published index, amd64 and
arm64 digests in runtime.yaml and remove its TODO. Merge that PR, then tag its main commit
`runtimes/universal/v1.1.4`; the tag workflow verifies the pinned image without rebuilding it.
Only then sync the public source to register universal 1.1.4 before using conversation
review metadata. This PR leaves unreleasable placeholder digests and performs no publication,
tagging or runtime registration.

## SSH

Universal **1.2.0** adds the OpenSSH client (`ssh`, Debian's `openssh-client`) for the `linux-ssh`
plugin, which reaches GPU servers and BlueField DPUs over SSH. 1.1.4 and older have no ssh, and
every linux-ssh task fails there with `dependency`.

ssh looks the running uid up in `/etc/passwd` before it reads any option and exits 255 without an
entry. The runner runs every task as uid 65532, which the base never created, so the image adds
`nonroot` (uid and gid 65532, home `/nonexistent`, shell `nologin`). A container started as uid
65532 without a group now gets gid 65532 from that entry instead of 0. `smoke.sh` checks
`ssh -V`, an offline `ssh -T -G -F /dev/null localhost`, and that the uid it runs as has an entry.

Since **1.3.0**, ssh is OpenSSH portable built from the upstream release, not Debian's package.
Trixie's `openssh-client` carries CVE-2026-60002 (CRITICAL) with no Debian fix. The build has no dpkg
record, so no Debian security update reaches it either. Move `OPENSSH_VERSION` and `OPENSSH_SHA256`
(Dockerfile) and `sbom/openssh.cdx.json` together on every OpenSSH advisory
(https://www.openssh.org/security.html). Go back to Debian's package once trixie ships a fix.

## Size budget

Compressed 1.2 GiB (the registry layers), unpacked 3.0 GiB on amd64. The `smoke` job in
`runtime-universal.yml` fails above either: unpacked is `du` of the image's root filesystem,
compressed is `docker save | gzip`. The gcloud and az CLIs are most of it.

## Version and digest

`runtime.yaml` `version` is a semver and the git tag is `runtimes/universal/v<version>`. The
registry's identity for it is `(universal, major)`. Bumps follow `runtimes/README.md`: a new or
removed tool or a breaking change is a major, a new tool a minor, a tool patch or security rebuild
a patch. `RUNTIME_VERSION` in the Dockerfile (the `io.runwhen.runtime.version` label) equals it;
`ci/tests/test_universal_runtime.py` checks that. The digests in `runtime.yaml` are the pin that
reaches clusters. Until the first release PR they are the all-zero placeholder. The release flow is the one in
`runtimes/README.md` with `--runtime-dir runtimes/universal`.

Local check, native architecture:

```
docker build -t rwp-runtime-universal:dev runtimes/universal
docker run --rm -i --entrypoint sh rwp-runtime-universal:dev -s < runtimes/universal/smoke.sh
docker run --rm -i --user 65532 --read-only --tmpfs /work:rw,mode=1777 --entrypoint sh rwp-runtime-universal:dev -s < runtimes/universal/smoke.sh
python ci/check_runtime.py validate --allow-placeholder --runtime-dir runtimes/universal
```

## Custom images

A workspace can run its own image (an admin registers it in the plugin registry's
`pluginRegistry.config.runtimes` with the same fields as `runtime.yaml`, then names it
`<name>@<major>`). The contract:

1. Build `FROM ghcr.io/runwhen-contrib/runwhen-plugins-runtime-universal@sha256:<digest>`.
2. Keep the base's `CMD` (`rwtask serve ... --allow-bundles`), `ENTRYPOINT` and `/work`.
3. Run as a non-root user and work with uid 65532 and a read-only root filesystem (`/work` is the
   only writable mount). Keep uid 65532's `/etc/passwd` entry: ssh refuses to run without one.
4. Add tools only: remove or replace nothing the universal runtime ships.
5. Label the image `io.runwhen.runtime.base=universal@1`.
6. Run `smoke.sh` in your own CI, both plain and as `--user 65532 --read-only --tmpfs /work`:
   `docker run --rm -i --entrypoint sh <your image> -s < runtimes/universal/smoke.sh`. It is the
   conformance check.
7. Push to a registry your org trusts. The platform pulls only from the registries in the org policy
   (`orgPolicy.trustedRuntimeRegistries`) and checks that on every task run.

The platform does not read the `FROM` line or the label yet; the trusted registry is the control.
