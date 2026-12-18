# universal@1 -- the one runtime image for V13 skills: Kubernetes, GitOps and the three cloud CLIs,
# plus the python libraries skills commonly import.
#
# Built on the rw-task image (runwhen-contrib/rw-tasks-codecollection, branch v13/plugins): python
# 3.12, the runwhen-capability SDK (with google-re2), kubectl, yq, jq, curl, psql, redis-cli and the
# non-root `runwhen` user (uid 1000). This image adds:
#   git, tzdata, ssh (OpenSSH built from the upstream release), gke-gcloud-auth-plugin, helm, oc,
#   flux, argocd, aws CLI v2, az (own venv), gcloud (without bq, gsutil, gcloud-crc32c and its
#   bundled python), hash-pinned python libraries, and an /etc/passwd entry for the runner's uid
#   65532 (ssh refuses to run without one).
# It also upgrades the base's Debian packages, replaces the base's kubectl and yq with newer pinned
# releases, and removes the `mount` package.
# Every downloaded binary is pinned by version and by sha256 per architecture (amd64, arm64).
#
# FROM is the multi-arch INDEX digest of tag pfv2-sdk-2991e38-3d3a531 (rw-tasks-codecollection#13, runwhen-capability 2991e38c; see runtimes/README.md for how to re-resolve it).
ARG BASE_IMAGE=ghcr.io/runwhen-contrib/rw-tasks-codecollection@sha256:3e757f95b195595b4a6770ed6d37b934c55522c8ca2a28c86f205878faba67ed

# ssh (the linux-ssh plugin): OpenSSH portable, built from the upstream release instead of Debian's
# openssh-client. Trixie's 1:10.0p1 carries CVE-2026-60002 (CRITICAL, client side) and five HIGHs
# that Debian rates <no-dsa> and has not fixed; upstream fixed them in 10.4 to 10.6. Scanners match
# the dpkg record against Debian's tracker, so even trixie-backports' 10.6p2 is still reported. A
# build with no dpkg record and the fixed version is not. sbom/openssh.cdx.json names it for SBOM
# tools. No Debian security update reaches this build: move OPENSSH_VERSION on every OpenSSH
# advisory (https://www.openssh.org/security.html), and go back to Debian's package once trixie
# ships a fix. OPENSSH_SHA256 is the release notes' SHA256 line (base64 there, hex here):
#   https://www.openssh.org/releasenotes.html
# The stage builds on the same base as the image, so the binaries link the libc, OpenSSL and zlib
# the image has; only the client programs leave it.
FROM ${BASE_IMAGE} AS openssh
ARG OPENSSH_VERSION=10.6p2
ARG OPENSSH_SHA256=9ae44872090cf2f06b3cf9ff147e7f16f309671340763ed2f99248398ae29d5b
USER root
RUN set -eu; \
    export TMPDIR=/tmp; \
    apt-get update; \
    apt-get install -y --no-install-recommends build-essential libssl-dev zlib1g-dev; \
    curl -fsSL --retry 3 -o /tmp/openssh.tar.gz \
      "https://cdn.openbsd.org/pub/OpenBSD/OpenSSH/portable/openssh-${OPENSSH_VERSION}.tar.gz"; \
    echo "${OPENSSH_SHA256}  /tmp/openssh.tar.gz" | sha256sum -c -; \
    tar -xzf /tmp/openssh.tar.gz -C /tmp; \
    cd "/tmp/openssh-${OPENSSH_VERSION}"; \
    ./configure --prefix=/usr --sysconfdir=/etc/ssh --without-pam --without-selinux; \
    make -j"$(nproc)" ssh scp sftp ssh-keygen ssh-keyscan; \
    install -d /out; \
    install -m 0755 ssh scp sftp ssh-keygen ssh-keyscan /out/

FROM ${BASE_IMAGE}

# Install the immutable SDK commit required by file-based task inputs, credential-free auth plans
# and conversation review messages. Several unreleased SDK
# commits report 0.7.0, so the package version alone cannot identify the compiler contract.
# Keep the inherited toolbox base pinned and replace only its SDK without resolving dependencies.
ARG SDK_VERSION=0.7.0
ARG SDK_REF=e6b03bd29966e7213b3dc43129864ef7db5518e5
ARG TARGETARCH

# The base is Debian (trixie) with apt, so git and tzdata come from the distribution. They are not
# version-pinned: a pinned Debian point release disappears from the mirror on the next security
# update and breaks the build. The pushed image digests in runtime.yaml are the pin. For the same
# reason `apt-get upgrade` takes every Debian fix published by build time: the base pins
# python:3.12-slim from 2026-09-28 and never upgrades. `mount` goes: a container that runs as uid
# 65532 on a read-only root cannot mount anything, so its setuid binaries are only scanner
# findings. (`login` is Protected in Debian and stays.) The base sets TMPDIR=/work/tmp, which does
# not exist at build time, and package scripts need a temporary directory: point it at /tmp. The
# base ends on a non-root user, so every install below switches to root and the last one switches
# back.
#
# ssh looks its own uid up in /etc/passwd before it reads any option, and exits 255 ("No user
# exists for uid ...") when there is none, even for `ssh -V`. The runner runs every task as uid
# 65532, which the base never created (its own user is `runwhen`, uid 1000), so give that uid an
# entry here. Its home directory does not exist and is never created: the root filesystem is
# read-only at run time.
# --no-log-init: a high uid would otherwise grow /var/log/lastlog and faillog by megabytes.
USER root
RUN set -eu; \
    export TMPDIR=/tmp; \
    apt-get update; \
    apt-get -y upgrade; \
    apt-get install -y --no-install-recommends git tzdata; \
    apt-get purge -y mount; \
    rm -rf /var/lib/apt/lists/*; \
    groupadd --gid 65532 nonroot; \
    useradd --uid 65532 --gid 65532 --no-create-home --home-dir /nonexistent \
      --shell /usr/sbin/nologin --no-log-init nonroot
COPY --from=openssh /out/ /usr/bin/
COPY sbom/openssh.cdx.json /usr/share/runwhen/sbom/openssh.cdx.json
RUN /opt/venv/bin/pip install --no-cache-dir --force-reinstall --no-deps \
      "runwhen-capability @ git+https://github.com/runwhen-contrib/runwhen-capability@${SDK_REF}" \
    && /opt/venv/bin/python -c 'import importlib.metadata as m, json, sys; d=m.distribution("runwhen-capability"); assert d.version == sys.argv[1]; assert json.loads(d.read_text("direct_url.json"))["vcs_info"]["commit_id"] == sys.argv[2]' "${SDK_VERSION}" "${SDK_REF}" \
    && /opt/venv/bin/pip check

# gke-gcloud-auth-plugin (the kubernetes plugin's `gke` auth method writes a kubeconfig that runs
# it): Google's release tarball of the Cloud SDK component, pinned by revision and checked against
# the sha256 Google publishes in
#   https://dl.google.com/dl/cloudsdk/channels/rapid/components-2.json
# (component gke-gcloud-auth-plugin-linux-<arch>; version 0.5.22 in Cloud SDK 596.0.1). A static Go
# binary, so no gcloud is needed. `x86_64` is the amd64 build and `arm` the arm64 one.
ARG GKE_PLUGIN_REVISION=20261204081843
ARG GKE_PLUGIN_SHA256_AMD64=2489779e03656aaf4b850913651e31c5cf003e048a3723456b50193c65475cf5
ARG GKE_PLUGIN_SHA256_ARM64=e138f7ae33eb4b7ada811034b37dde90aea0c670d4e378ce12d999901affabc0
RUN set -eu; \
    case "${TARGETARCH}" in \
      amd64) arch=x86_64; sha256="${GKE_PLUGIN_SHA256_AMD64}" ;; \
      arm64) arch=arm; sha256="${GKE_PLUGIN_SHA256_ARM64}" ;; \
      *) echo "unsupported TARGETARCH: ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    tarball="google-cloud-sdk-gke-gcloud-auth-plugin-linux-${arch}-${GKE_PLUGIN_REVISION}.tar.gz"; \
    curl -fsSL --retry 3 -o "/tmp/${tarball}" \
      "https://dl.google.com/dl/cloudsdk/channels/rapid/components/${tarball}"; \
    echo "${sha256}  /tmp/${tarball}" | sha256sum -c -; \
    tar -xzf "/tmp/${tarball}" -C /usr/local bin/gke-gcloud-auth-plugin; \
    rm -f "/tmp/${tarball}"; \
    chmod 0755 /usr/local/bin/gke-gcloud-auth-plugin

# kubectl and yq replace the base's (kubectl 1.37.1, yq 4.53.6), which were built with Go releases
# that have since had security fixes, until the base itself moves (runtimes/README.md). Checksums:
#   kubectl: https://dl.k8s.io/release/v<KUBECTL_VERSION>/bin/linux/<arch>/kubectl.sha256
#   yq: https://github.com/mikefarah/yq/releases/download/v<YQ_VERSION>/checksums (the SHA-256
#   column; checksums_hashes_order says which one that is)
# The base's tool SBOM, /usr/share/rw-task/tools.cdx.json, would go on naming the replaced
# versions; its io.runwhen.sbom label is blanked below, so the file goes too.
ARG KUBECTL_VERSION=1.37.4
ARG KUBECTL_SHA256_AMD64=dbb78632a3ce9f64c5dbe98bf4200d3063ef67f806745cdf95caf0e1497f4ca8
ARG KUBECTL_SHA256_ARM64=266da77a984d697e61062c7e37ddfee81b95804913ea7e564a9188a04784d871
ARG YQ_VERSION=4.55.1
ARG YQ_SHA256_AMD64=6e92be74575f4a03255b0aff9f7fcba37071a26c955387d4f62ca21ed4e190e9
ARG YQ_SHA256_ARM64=69d0349df0e6b6bcedc7261d4672c09169505fbbbce277e4a20dcec8ee7580e9
RUN set -eu; \
    case "${TARGETARCH}" in \
      amd64) kubectl_sha="${KUBECTL_SHA256_AMD64}"; yq_sha="${YQ_SHA256_AMD64}" ;; \
      arm64) kubectl_sha="${KUBECTL_SHA256_ARM64}"; yq_sha="${YQ_SHA256_ARM64}" ;; \
      *) echo "unsupported TARGETARCH: ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    curl -fsSL --retry 3 -o /tmp/kubectl \
      "https://dl.k8s.io/release/v${KUBECTL_VERSION}/bin/linux/${TARGETARCH}/kubectl"; \
    echo "${kubectl_sha}  /tmp/kubectl" | sha256sum -c -; \
    curl -fsSL --retry 3 -o /tmp/yq \
      "https://github.com/mikefarah/yq/releases/download/v${YQ_VERSION}/yq_linux_${TARGETARCH}"; \
    echo "${yq_sha}  /tmp/yq" | sha256sum -c -; \
    install -m 0755 /tmp/kubectl /tmp/yq /usr/local/bin/; \
    rm -f /tmp/kubectl /tmp/yq /usr/share/rw-task/tools.cdx.json

# helm. Checksums: https://get.helm.sh/helm-v<HELM_VERSION>-linux-<arch>.tar.gz.sha256sum
ARG HELM_VERSION=4.3.2
ARG HELM_SHA256_AMD64=d1c0278d46beab79582d7e50f5b3dc206944ba8e577cde618513fd07daa53983
ARG HELM_SHA256_ARM64=df31cb61680ef728f82c770e5280dd565617bee6b039d37e85c677288be4bbb0
RUN set -eu; \
    case "${TARGETARCH}" in \
      amd64) sha256="${HELM_SHA256_AMD64}" ;; \
      arm64) sha256="${HELM_SHA256_ARM64}" ;; \
      *) echo "unsupported TARGETARCH: ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    curl -fsSL --retry 3 -o /tmp/helm.tgz "https://get.helm.sh/helm-v${HELM_VERSION}-linux-${TARGETARCH}.tar.gz"; \
    echo "${sha256}  /tmp/helm.tgz" | sha256sum -c -; \
    tar -xzf /tmp/helm.tgz -C /usr/local/bin --strip-components=1 "linux-${TARGETARCH}/helm"; \
    rm -f /tmp/helm.tgz; \
    chmod 0755 /usr/local/bin/helm

# oc, the OpenShift client (the tarball also holds a kubectl, which is left out: the base's stays).
# Checksums: https://mirror.openshift.com/pub/openshift-v4/clients/ocp/<OC_VERSION>/sha256sum.txt
# (the rhel9 builds: they need glibc 2.34 or newer, Debian trixie has 2.41).
ARG OC_VERSION=5.0.7
ARG OC_SHA256_AMD64=073d5defd3a60b0ac39b70770d9ac4c33cd03568d4e9eec60998d8832eb9baf3
ARG OC_SHA256_ARM64=7b529f1f04b55a1de7a9ca587af2b1b0ff66afd241b02818f1e17d6f6c914e16
RUN set -eu; \
    case "${TARGETARCH}" in \
      amd64) sha256="${OC_SHA256_AMD64}" ;; \
      arm64) sha256="${OC_SHA256_ARM64}" ;; \
      *) echo "unsupported TARGETARCH: ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    tarball="openshift-client-linux-${TARGETARCH}-rhel9-${OC_VERSION}.tar.gz"; \
    curl -fsSL --retry 3 -o "/tmp/${tarball}" \
      "https://mirror.openshift.com/pub/openshift-v4/clients/ocp/${OC_VERSION}/${tarball}"; \
    echo "${sha256}  /tmp/${tarball}" | sha256sum -c -; \
    tar -xzf "/tmp/${tarball}" -C /usr/local/bin oc; \
    rm -f "/tmp/${tarball}"; \
    chmod 0755 /usr/local/bin/oc

# flux. Checksums: https://github.com/fluxcd/flux2/releases/download/v<FLUX_VERSION>/flux_<FLUX_VERSION>_checksums.txt
ARG FLUX_VERSION=2.10.1
ARG FLUX_SHA256_AMD64=967365ff84aabc97871827ff33713ef0c09f62dd83c18759e3a5e39adcea9285
ARG FLUX_SHA256_ARM64=da18ddb25c9614405d9e2f13ad014fd660bfcbe7218674cabf9325db73f811e2
RUN set -eu; \
    case "${TARGETARCH}" in \
      amd64) sha256="${FLUX_SHA256_AMD64}" ;; \
      arm64) sha256="${FLUX_SHA256_ARM64}" ;; \
      *) echo "unsupported TARGETARCH: ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    tarball="flux_${FLUX_VERSION}_linux_${TARGETARCH}.tar.gz"; \
    curl -fsSL --retry 3 -o "/tmp/${tarball}" \
      "https://github.com/fluxcd/flux2/releases/download/v${FLUX_VERSION}/${tarball}"; \
    echo "${sha256}  /tmp/${tarball}" | sha256sum -c -; \
    tar -xzf "/tmp/${tarball}" -C /usr/local/bin flux; \
    rm -f "/tmp/${tarball}"; \
    chmod 0755 /usr/local/bin/flux

# argocd. Checksums: https://github.com/argoproj/argo-cd/releases/download/v<ARGOCD_VERSION>/cli_checksums.txt
ARG ARGOCD_VERSION=3.6.7
ARG ARGOCD_SHA256_AMD64=ba0626c66c1edb9f2e0b19ed3bae641c9994c915abb586e3ff226a58bd19034b
ARG ARGOCD_SHA256_ARM64=073bd0bb7efd6c3d095aeed40b251e59146cec8cb29b75131a343c9679864bc4
RUN set -eu; \
    case "${TARGETARCH}" in \
      amd64) sha256="${ARGOCD_SHA256_AMD64}" ;; \
      arm64) sha256="${ARGOCD_SHA256_ARM64}" ;; \
      *) echo "unsupported TARGETARCH: ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    curl -fsSL --retry 3 -o /usr/local/bin/argocd \
      "https://github.com/argoproj/argo-cd/releases/download/v${ARGOCD_VERSION}/argocd-linux-${TARGETARCH}"; \
    echo "${sha256}  /usr/local/bin/argocd" | sha256sum -c -; \
    chmod 0755 /usr/local/bin/argocd

# AWS CLI v2: a self-contained bundle from awscli.amazonaws.com at a fixed version, verified against
# the sha256 recorded here (computed from the downloaded zips on 2026-12-18). To move it, change the
# version and both checksums together: `curl -sO https://awscli.amazonaws.com/awscli-exe-linux-<x86_64|aarch64>-<version>.zip`
# then `shasum -a 256` each. unzip is installed for the install only and removed again.
ARG AWSCLI_VERSION=2.44.4
ARG AWSCLI_SHA256_AMD64=b4203a96dca8e9d1e6d0115dda981062c4bd5fdf251ac4909777714ee70eca2a
ARG AWSCLI_SHA256_ARM64=718655c687f8d8d68c441592d27244862e0d1b459e2fb627c44f6dbaa444c0c9
RUN set -eu; \
    case "${TARGETARCH}" in \
      amd64) arch=x86_64; sha="${AWSCLI_SHA256_AMD64}" ;; \
      arm64) arch=aarch64; sha="${AWSCLI_SHA256_ARM64}" ;; \
      *) echo "unsupported TARGETARCH: ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    apt-get update; \
    apt-get install -y --no-install-recommends unzip; \
    cd /tmp; \
    curl -fsSL --retry 3 -o awscliv2.zip "https://awscli.amazonaws.com/awscli-exe-linux-${arch}-${AWSCLI_VERSION}.zip"; \
    echo "${sha}  awscliv2.zip" | sha256sum -c -; \
    unzip -q awscliv2.zip; \
    ./aws/install --install-dir /usr/local/aws-cli --bin-dir /usr/local/bin; \
    rm -rf /usr/local/aws-cli/v2/current/dist/awscli/examples /tmp/aws /tmp/awscliv2.zip; \
    apt-get purge -y --auto-remove unzip; \
    rm -rf /var/lib/apt/lists/*

# az is a Python application with a few hundred dependencies. It goes into its own virtualenv so none
# of them can replace what the SDK in /opt/venv imports. requirements-az.txt is the hash lock of
# azure-cli==${AZURE_CLI_VERSION} and all its dependencies (how it is generated is at its top):
# `--require-hashes --no-deps` installs exactly those files and nothing resolved at build time.
ARG AZURE_CLI_VERSION=2.92.0
COPY requirements-az.txt /tmp/az-requirements.txt
RUN grep -q "^azure-cli==${AZURE_CLI_VERSION} " /tmp/az-requirements.txt \
    && python3 -m venv /opt/az \
    && /opt/az/bin/pip install --no-cache-dir --require-hashes --no-deps -r /tmp/az-requirements.txt \
    && /opt/az/bin/pip check \
    && rm /tmp/az-requirements.txt \
    && ln -s /opt/az/bin/az /usr/local/bin/az

# gcloud: google-cloud-cli from Google's apt repository (amd64 and arm64) at an exact version, which
# Google keeps in the repository. The repository key is armored, which apt reads from a `.asc` file
# without gnupg; it is pinned by sha256, so a key that Google rotates (or a tampered download) fails
# the build instead of being trusted. To move it: download
# https://packages.cloud.google.com/apt/doc/apt-key.gpg, check the new key's fingerprint against
# Google's install page, and put its sha256 in GCLOUD_APT_REPO_SHA256. The base sets
# TMPDIR=/work/tmp, which does not exist at build time, and the package's post-install script needs
# a temporary directory: point it at /tmp.
# The package also installs gsutil and bq and its own python 3.14. A skill uses `gcloud storage`, and
# a tool that is not there cannot be reached by mistake, so all three are removed in the SAME RUN as
# the install (a later RUN would only hide them in a lower layer). gcloud runs on the base's python3
# (3.12, inside gcloud's supported range): CLOUDSDK_PYTHON below says so. gcloud-crc32c goes too: a
# Go helper that hashes object data for `gcloud storage cp` and friends, built with a Go release
# that has since had security fixes. Skills only list buckets and read sizes (`gcloud storage
# buckets list`, `du`); a transfer without it hashes more slowly.
ARG GCLOUD_VERSION=596.0.1
ARG GCLOUD_APT_REPO_SHA256=3ecc63922b7795eb23fdc449ff9396f9114cb3cf186d6f5b53ad4cc3ebfbb11f
RUN install -d -m 0755 /usr/share/keyrings \
    && curl -fsSL https://packages.cloud.google.com/apt/doc/apt-key.gpg -o /usr/share/keyrings/cloud.google.asc \
    && echo "${GCLOUD_APT_REPO_SHA256}  /usr/share/keyrings/cloud.google.asc" | sha256sum -c - \
    && echo "deb [signed-by=/usr/share/keyrings/cloud.google.asc] https://packages.cloud.google.com/apt cloud-sdk main" \
        > /etc/apt/sources.list.d/google-cloud-sdk.list \
    && apt-get update \
    && TMPDIR=/tmp apt-get install -y --no-install-recommends "google-cloud-cli=${GCLOUD_VERSION}-0" \
    && rm -rf /usr/lib/google-cloud-sdk/platform/gsutil /usr/lib/google-cloud-sdk/platform/bq \
        /usr/lib/google-cloud-sdk/platform/bundledpythonunix \
        /usr/lib/google-cloud-sdk/bin/gsutil /usr/lib/google-cloud-sdk/bin/bq /usr/bin/gsutil /usr/bin/bq \
        /usr/lib/google-cloud-sdk/bin/gcloud-crc32c /usr/lib/google-cloud-sdk/platform/gcloud-crc32c_licenses \
    && rm -rf /var/lib/apt/lists/*

# Python libraries for skills, hash-locked into the SDK venv (/opt/venv): requests, PyYAML, jmespath,
# python-dateutil, kubernetes, boto3, the database clients (PyMySQL, oracledb, python-tds) and their dependencies. requirements.in says which versions
# follow the base and why (python-dateutil goes below 3 because botocore requires it). The lock
# repeats the base's own pins for what the SDK depends on, so `pip check` passes for both.
COPY requirements.txt /tmp/requirements.txt
RUN /opt/venv/bin/pip install --no-cache-dir --require-hashes --no-deps -r /tmp/requirements.txt \
    && /opt/venv/bin/pip check \
    && rm /tmp/requirements.txt
USER runwhen

# No CLOUDSDK_CONFIG, AZURE_CONFIG_DIR or AWS_* config paths: the SDK points each CLI at a private
# directory for the task run, and a default would leave state where the next run could find it.
# No update check, no usage reporting, no prompts, no pager, no telemetry: the CLIs are pinned and
# must never wait for a person or phone home; an az extension is never installed on the fly.
ENV CLOUDSDK_PYTHON=python3 \
    CLOUDSDK_COMPONENT_MANAGER_DISABLE_UPDATE_CHECK=true \
    CLOUDSDK_CORE_DISABLE_USAGE_REPORTING=true \
    CLOUDSDK_CORE_DISABLE_PROMPTS=1 \
    AWS_PAGER="" \
    AZURE_CORE_COLLECT_TELEMETRY=false \
    AZURE_EXTENSION_USE_DYNAMIC_INSTALL=no \
    AZURE_CORE_NO_COLOR=true

# The base labels itself as the rw-task skill host. A catalog scan reads those labels off the image,
# so blank the ones that would make this image look like rw-task (a label cannot be removed in a
# child image, only emptied) and say what it is. RUNTIME_VERSION equals runtime.yaml's version
# (ci/tests/test_universal_runtime.py checks it).
ARG RUNTIME_VERSION=1.3.0
LABEL io.runwhen.capability="" \
      io.runwhen.sbom="" \
      com.runwhen.capability.manifest.v1="" \
      com.runwhen.capability.schemas.v1="" \
      com.runwhen.rw-task.toolbox="" \
      io.runwhen.runtime="universal" \
      io.runwhen.runtime.version="${RUNTIME_VERSION}"

ARG REVISION=unknown
ARG CREATED=unknown
LABEL org.opencontainers.image.title="runwhen-plugins-runtime-universal" \
      org.opencontainers.image.description="universal@1 runtime image for RunWhen V13 plugin tasks" \
      org.opencontainers.image.source="https://github.com/runwhen-contrib/runwhen-plugins" \
      org.opencontainers.image.revision="${REVISION}" \
      org.opencontainers.image.created="${CREATED}"

# ENTRYPOINT, CMD, WORKDIR, TMPDIR and /work are inherited from the base: the runner starts the
# image like rw-task (`rwtask serve`, read-only root, /work as the only writable mount).
# The plugin registry reads runtime.yaml at tag runtimes/universal/v<version> (see runtimes/README.md).
