"""The universal runtime's Dockerfile, runtime.yaml, smoke.sh and lock files say the same thing."""

import json
import re
from pathlib import Path

import pytest
import yaml

DIR = Path(__file__).resolve().parents[2] / "runtimes" / "universal"
RUNTIME = yaml.safe_load((DIR / "runtime.yaml").read_text())
DOCKERFILE = (DIR / "Dockerfile").read_text()
SMOKE = (DIR / "smoke.sh").read_text()


def arg(name: str) -> str:
    m = re.search(rf"^ARG {name}=(\S+)$", DOCKERFILE, re.MULTILINE)
    assert m, f"Dockerfile has no ARG {name}"
    return m.group(1)


def test_label_version_default_is_the_runtime_version():
    assert arg("RUNTIME_VERSION") == RUNTIME["version"]


def test_sdk_version_default_is_the_runtime_tool():
    assert arg("SDK_VERSION") == RUNTIME["tools"]["runwhen-capability"]


@pytest.mark.parametrize(
    "tool,dockerfile_arg",
    [
        ("kubectl", "KUBECTL_VERSION"),
        ("yq", "YQ_VERSION"),
        ("ssh", "OPENSSH_VERSION"),
        ("helm", "HELM_VERSION"),
        ("oc", "OC_VERSION"),
        ("flux", "FLUX_VERSION"),
        ("argocd", "ARGOCD_VERSION"),
        ("aws", "AWSCLI_VERSION"),
        ("az", "AZURE_CLI_VERSION"),
        ("gcloud", "GCLOUD_VERSION"),
    ],
)
def test_pinned_tool_versions_match_the_dockerfile(tool, dockerfile_arg):
    assert RUNTIME["tools"][tool] == arg(dockerfile_arg)


@pytest.mark.parametrize("tool", sorted(RUNTIME["tools"]))
def test_smoke_checks_every_tool_at_its_version(tool):
    version = RUNTIME["tools"][tool]
    if tool in {"jq", "tzdata", "git", "curl", "gke-gcloud-auth-plugin"}:
        pytest.skip(
            "not version-checked in smoke.sh (jq prints jq-1.7; tzdata is a file check; the plugin prints the client-go version)"
        )
    assert version in SMOKE, f"smoke.sh never mentions {tool} {version}"


def test_every_downloaded_binary_has_a_checksum_per_arch():
    for name in ("GKE_PLUGIN", "KUBECTL", "YQ", "HELM", "OC", "FLUX", "ARGOCD", "AWSCLI"):
        for arch in ("AMD64", "ARM64"):
            assert re.search(
                rf"^ARG {name}_SHA256_{arch}=[0-9a-f]{{64}}$", DOCKERFILE, re.MULTILINE
            ), (
                name,
                arch,
            )


def test_python_lock_is_hash_pinned():
    for lock in ("requirements.txt", "requirements-az.txt"):
        text = (DIR / lock).read_text()
        pins = re.findall(r"^[A-Za-z0-9_.-]+==\S+ \\$", text, re.MULTILINE)
        hashes = text.count("--hash=sha256:")
        assert pins and hashes >= len(pins), lock


def test_debian_packages_are_upgraded_and_mount_is_removed():
    # The base never upgrades its Debian packages; every rebuild takes the fixes published so far.
    m = re.search(r"apt-get update; \\\n\s+apt-get -y upgrade; \\\n", DOCKERFILE)
    assert m, "the first install RUN does not run apt-get -y upgrade after apt-get update"
    assert "apt-get purge -y mount;" in DOCKERFILE


def test_ssh_is_openssh_built_from_the_pinned_release():
    # Debian's openssh-client is not installed: trixie's carries CVE-2026-60002 with no fix.
    m = re.search(r"apt-get install -y --no-install-recommends ([^;\n]+);", DOCKERFILE.split("\nFROM ${BASE_IMAGE}\n", 1)[1])
    assert m, "the image stage has no apt-get install --no-install-recommends line"
    assert not any(p.startswith("openssh") for p in m.group(1).split())
    assert "FROM ${BASE_IMAGE} AS openssh" in DOCKERFILE
    assert re.fullmatch(r"[0-9a-f]{64}", arg("OPENSSH_SHA256"))
    assert 'echo "${OPENSSH_SHA256}  /tmp/openssh.tar.gz" | sha256sum -c -' in DOCKERFILE
    assert "COPY --from=openssh /out/ /usr/bin/" in DOCKERFILE
    assert "-G -F /dev/null localhost" in SMOKE


def test_the_openssh_sbom_names_the_built_release():
    # Package scanners cannot see a binary with no dpkg record; the SBOM in the image names it.
    sbom = json.loads((DIR / "sbom" / "openssh.cdx.json").read_text())
    (component,) = sbom["components"]
    version = arg("OPENSSH_VERSION")
    assert component["name"] == "openssh" and component["version"] == version
    assert component["purl"].startswith(f"pkg:generic/openssh@{version}?")
    assert component["cpe"].startswith("cpe:2.3:a:openbsd:openssh:")
    (dist,) = [r for r in component["externalReferences"] if r["type"] == "distribution"]
    assert dist["url"].endswith(f"/openssh-{version}.tar.gz")
    assert dist["hashes"] == [{"alg": "SHA-256", "content": arg("OPENSSH_SHA256")}]
    assert "COPY sbom/openssh.cdx.json /usr/share/runwhen/sbom/openssh.cdx.json" in DOCKERFILE


def test_the_runner_uid_has_a_passwd_entry_for_ssh():
    # ssh exits 255 when getpwuid() fails, and the runner runs every task as uid 65532.
    assert re.search(r"useradd --uid 65532 --gid 65532 [^;]*--no-log-init", DOCKERFILE)
    assert 'getent passwd "$(id -u)"' in SMOKE
