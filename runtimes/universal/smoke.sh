# Smoke test for the universal@1 runtime image, and the conformance check for custom images built
# on it. Run it inside the image:
#   docker run --rm -i --entrypoint sh <image> -s < runtimes/universal/smoke.sh
# It never contacts a cloud provider: `--version` and `help` read the installed CLI only, and every
# CLI's state goes to a throwaway directory, so no credential of the machine running it is used.
# A custom image may add tools; it must keep every tool and version below.
set -eu

# Non-root, like the base image.
[ "$(id -u)" != "0" ] || { echo "image runs as root" >&2; exit 1; }

# The image sets no per-CLI state directory: the SDK points each CLI at a private one per task run.
for var in CLOUDSDK_CONFIG AZURE_CONFIG_DIR AWS_CONFIG_FILE AWS_SHARED_CREDENTIALS_FILE; do
  eval "val=\${$var:-}"
  if [ -n "$val" ]; then
    echo "image sets $var=$val" >&2
    exit 1
  fi
done

# The runner mounts only /work writable (read-only root), so use scratch directories under it.
scratch=/work
[ -w "$scratch" ] || scratch=/tmp
TMPDIR="$scratch/smoke.$$"
HOME="$TMPDIR/home"
mkdir -p "$TMPDIR" "$HOME"
export TMPDIR HOME
export CLOUDSDK_CONFIG="$TMPDIR/gcloud" AZURE_CONFIG_DIR="$TMPDIR/az" XDG_CONFIG_HOME="$HOME/.config" XDG_CACHE_HOME="$HOME/.cache"
trap 'rm -rf "$TMPDIR"' EXIT

# expect <what> <expected substring> <command output>: the pinned version, as runtime.yaml says.
expect() {
  case "$3" in
    *"$2"*) echo "$1 $2" ;;
    *) echo "$1: expected $2 in: $3" >&2; exit 1 ;;
  esac
}

expect kubectl v1.37.4 "$(kubectl version --client)"
expect helm v4.3.2 "$(helm version --short)"
expect oc 5.0.7 "$(oc version --client)"
expect flux 2.10.1 "$(flux --version)"
expect argocd v3.6.7 "$(argocd version --client)"
expect aws aws-cli/2.44.4 "$(aws --version)"
# `az version` asks PyPI for updates; read the installed package instead, so the check stays offline.
expect az 2.92.0 "$(/opt/az/bin/python -c 'import importlib.metadata as m; print(m.version("azure-cli"))')"
expect gcloud 596.0.1 "$(gcloud --version)"
expect yq v4.55.1 "$(yq --version)"
# Debian's jq 1.7.1 reports itself as "jq-1.7".
expect jq jq-1.7 "$(jq --version)"
expect curl 8.14.1 "$(curl --version | head -n 1)"
expect git 2.47.3 "$(git --version)"
# ssh (the linux-ssh plugin) looks the running uid up in /etc/passwd before it reads any option and
# exits 255 without an entry: this smoke runs as `runwhen` and as the runner's uid 65532.
getent passwd "$(id -u)" >/dev/null || { echo "uid $(id -u) has no /etc/passwd entry; ssh refuses to run" >&2; exit 1; }
# `ssh -V` prints to stderr. `-G` resolves a configuration and exits: no network, no ssh_config
# (`-T`, as the plugin passes it, keeps the "Pseudo-terminal will not be allocated" notice away).
expect ssh OpenSSH_10.6p2 "$(ssh -V 2>&1)"
expect "ssh -G" "hostname localhost" "$(ssh -T -G -F /dev/null localhost)"
expect psql 17.12 "$(psql --version)"
expect redis-cli 8.0.2 "$(redis-cli --version)"
expect python 3.12.14 "$(python3 --version)"
# The kubernetes plugin's `gke` auth method (kubeconfig exec entry); a static binary, so no gcloud.
gke-gcloud-auth-plugin --version

# No login happened: asking for the account must fail, not hang on a prompt or a device code.
if az account show >/dev/null 2>&1; then
  echo "az account show succeeded without a login" >&2
  exit 1
fi
az keyvault list --help >/dev/null
az rest --help >/dev/null
gcloud storage --help >/dev/null
gcloud config list --format=json >/dev/null
[ "${CLOUDSDK_PYTHON:-}" = "python3" ] || { echo "CLOUDSDK_PYTHON is not python3" >&2; exit 1; }
[ -z "${AWS_PAGER-unset}" ] || { echo "AWS_PAGER is not empty" >&2; exit 1; }
# gsutil, bq, gcloud-crc32c and gcloud's bundled python are not in the image.
for tool in gsutil bq; do
  if command -v "$tool" >/dev/null 2>&1; then
    echo "unexpected tool in the image: $tool" >&2
    exit 1
  fi
done
[ ! -e /usr/lib/google-cloud-sdk/platform/bundledpythonunix ] || { echo "bundled python is in the image" >&2; exit 1; }
[ ! -e /usr/lib/google-cloud-sdk/bin/gcloud-crc32c ] || { echo "gcloud-crc32c is in the image" >&2; exit 1; }

# CronJob spec.timeZone is resolved with zoneinfo. The system files prove the apt tzdata install:
# the PyPI tzdata package in the venv would let the zoneinfo call below pass without it.
test -f /usr/share/zoneinfo/America/New_York
python3 -c "import zoneinfo; zoneinfo.ZoneInfo('America/New_York')"

# The SDK, its RE2 dependency and the libraries skills import, at the pinned versions.
python3 - <<'PY'
import importlib.metadata as md
import inspect
import json

import boto3, dateutil, jmespath, kubernetes, oracledb, pymysql, pytds, re2, requests, runwhen_capability, yaml  # noqa: F401,E401
from runwhen_capability.contracts import validate
from runwhen_capability.plugin import compile_entries, validate_entries
from runwhen_capability.serve import resolve_concurrency  # noqa: F401  (0.6.0: parallel runs per pod)

# A version-string check also passed with the older 0.7.0 compiler inherited from the base.
sdk_ref = "e6b03bd29966e7213b3dc43129864ef7db5518e5"
provenance = json.loads(md.distribution("runwhen-capability").read_text("direct_url.json"))
if provenance.get("vcs_info", {}).get("commit_id") != sdk_ref:
    raise SystemExit(f"runwhen-capability: expected SDK commit {sdk_ref}")
for api in (validate_entries, compile_entries):
    if "dependencies" not in inspect.signature(api).parameters:
        raise SystemExit(f"{api.__name__} lacks dependency-aware compilation")
print("runwhen-capability commit", sdk_ref)

# Public git connections carry an explicit credential-free reference; an empty one stays invalid.
plan = {
    "connection": "public-git",
    "connector": "git@2.2.0",
    "authMethod": "public",
    "credentialType": "git/https-token",
    "reference": {"kind": "none"},
    "method": {"script": {"path": "auth/public.py", "archive": {"sha256": "sha256:" + "a" * 64, "size": 128}}},
    "materialize": {"env": ["GIT_AUTH_METHOD"]},
}
if validate("auth-plan", plan):
    raise SystemExit("auth-plan: the credential-free reference is refused")
if not validate("auth-plan", {**plan, "reference": {}}):
    raise SystemExit("auth-plan: an empty reference is accepted")
print("credential-free auth plan ok")

want = {
    "runwhen-capability": "0.7.0",
    "requests": "2.34.2",
    "PyYAML": "6.0.3",
    "jmespath": "1.1.0",
    "python-dateutil": "2.9.0.post0",
    "kubernetes": "37.0.3",
    "boto3": "1.44.12",
    "PyMySQL": "1.1.2",
    "oracledb": "26.2.0",
    "python-tds": "1.17.1",
    "cryptography": "51.0.1",
}
for name, version in want.items():
    got = md.version(name)
    if got != version:
        raise SystemExit(f"{name}: expected {version}, found {got}")
    print(name, got)
# python-oracledb must stay in thin mode: the image ships no Oracle Client libraries (thick mode).
if not oracledb.is_thin_mode():
    raise SystemExit("oracledb: expected thin mode")
print("oracledb thin mode")
PY

# The conversation ABI must work in the runtime, independently of the compiler on papi.
python3 - <<'PY'
import tempfile
from pathlib import Path

from runwhen_capability.contracts import TreeEntry, archive, archive_sha256, validate
from runwhen_capability.plugin.lease import run_lease
from runwhen_capability.plugin.conversations import conversation_task_inputs
from runwhen_capability.plugin.tree import SkillTree
from runwhen_capability.contracts import validator_for_plugin_schema

# No provider calls: exercise the same conversation directory, scalar output and inputs
# that the runner receives for a compiled conversation open task.
script = "conversations/thread/scripts/open.py"
source = (
    "def main(ctx, operation_started_at, message):\n"
    "    assert isinstance(operation_started_at, str)\n"
    "    return {'root_ts': operation_started_at, 'state': message}\n"
)
code_sha = archive_sha256(archive.build([TreeEntry(script, source.encode(), False)]))
started_at = "2026-12-14T00:00:00.123456Z"
message = {
    "kind": "final",
    "text": "Synthetic report",
    "summary": "Synthetic summary",
    "links": {"continue": "https://example.com/conversation"},
    "outcome": "success",
    "revision": "a" * 40,
    "author": {"id": "synthetic-agent", "name": "Synthetic agent"},
}
# Use the installed compiler's ABI, rather than a hand-written schema that an old SDK could accept.
unit = SkillTree("conversation-thread", {}, "", {"tasks": [{"name": "open"}]})
abi = conversation_task_inputs(unit, {"name": "open"}, {"open": [{"task": "open"}]})
message_validator = validator_for_plugin_schema(abi["message"]["schema"])
message_validator.validate(message)
assert list(message_validator.iter_errors({**message, "kind": "progress"})), "progress outcome accepted"
message_validator.validate({key: value for key, value in {**message, "kind": "progress"}.items() if key != "outcome"})
lease = {
    "apiVersion": "runwhen.com/lease/v1",
    "leaseId": "synthetic-lease",
    "taskRun": "synthetic-run",
    "task": {
        "ref": "synthetic:conversation-thread/open",
        "plugin": "synthetic",
        "version": "1.0.0",
        "skill": "conversation-thread",
        "name": "open",
        "hash": "sha256:" + "a" * 64,
        "script": script,
        "dir": "conversations/thread",
        "readOnly": True,
        "dryRun": False,
    },
    "inputs": {"operationStartedAt": started_at, "message": message},
    "settings": {},
    "runtime": {"name": "universal", "major": 1, "image": "synthetic/runtime", "digest": "sha256:" + "b" * 64},
    "code": {"inline": {"sha256": code_sha, "files": [{"path": script, "content": source, "executable": False}]}},
    "credentials": [],
    "limits": {"timeout": "10s"},
    "outputs": {"root_ts": {"jsonSchema": {"type": "string"}}, "state": {"jsonSchema": {"type": "object"}}},
}
assert validate("lease", lease) == [], validate("lease", lease)
with tempfile.TemporaryDirectory() as scratch:
    result = run_lease(lease, scope_dir=Path(scratch) / "run")
assert result["status"] == "ok", result
assert result["outputs"] == {"root_ts": started_at, "state": message}, result
print("conversation lease ok: directory, root_ts, datetime, summary, links and review metadata")
PY

# Large Python task inputs must use the file transport.
python3 - <<'PY'
import tempfile
from pathlib import Path

from runwhen_capability.contracts import TreeEntry, archive, archive_sha256, validate
from runwhen_capability.plugin.lease import run_lease

script = "skills/file-inputs/scripts/check.py"
source = (
    "def main(ctx, payload):\n"
    "    return {'size': len(payload), 'tail': payload[-16:]}\n"
)
code_sha = archive_sha256(archive.build([TreeEntry(script, source.encode(), False)]))
payload = "x" * (1024 * 1024 + 17) + "file-input-tail!"
lease = {
    "apiVersion": "runwhen.com/lease/v1",
    "leaseId": "synthetic-lease",
    "taskRun": "synthetic-run",
    "task": {
        "ref": "synthetic:file-inputs/check",
        "plugin": "synthetic",
        "version": "1.0.0",
        "skill": "file-inputs",
        "name": "check",
        "hash": "sha256:" + "a" * 64,
        "script": script,
        "dir": "skills/file-inputs",
        "readOnly": True,
        "dryRun": False,
    },
    "inputs": {"payload": payload},
    "settings": {},
    "runtime": {"name": "universal", "major": 1, "image": "synthetic/runtime", "digest": "sha256:" + "b" * 64},
    "code": {"inline": {"sha256": code_sha, "files": [{"path": script, "content": source, "executable": False}]}},
    "credentials": [],
    "limits": {"timeout": "10s"},
    "outputs": {"size": {"jsonSchema": {"type": "integer"}}, "tail": {"jsonSchema": {"type": "string"}}},
}
assert validate("lease", lease) == [], validate("lease", lease)
with tempfile.TemporaryDirectory() as scratch:
    result = run_lease(lease, scope_dir=Path(scratch) / "run")
assert result["status"] == "ok", result
assert result["outputs"] == {"size": len(payload), "tail": payload[-16:]}, result
print("large Python inputs lease ok: full size and tail preserved")
PY

# The task host the runner starts must still be on PATH.
command -v rwtask >/dev/null || { echo "rwtask is not on PATH" >&2; exit 1; }
echo "smoke ok"
