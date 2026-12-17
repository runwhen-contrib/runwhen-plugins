"""k8s-cilium-health: policy selection and rule tests, cilium-dbg status parsing, Hubble grouping."""

import ipaddress
import json
from pathlib import Path

import pytest
from k8s_cilium_health import agents, hubble, policy
from k8s_cilium_health.common import parse_duration
from k8s_cilium_health.errors import RwError
from k8s_cilium_health.inputs import probe_cidr, probe_fqdn
from k8s_cilium_health.project import POD, Projection

SKILLS = Path(__file__).parents[2] / "skills"


def cep(name, ns, labels, ingress=True, egress=False):
    return {
        "metadata": {"name": name, "namespace": ns},
        "status": {
            "identity": {"id": 1000, "labels": [f"k8s:{k}={v}" for k, v in labels.items()] + [f"k8s:io.kubernetes.pod.namespace={ns}"]},
            "policy": {"ingress": {"enforcing": ingress}, "egress": {"enforcing": egress}},
            "networking": {"addressing": [{"ipv4": "10.8.0.9"}]},
            "state": "ready",
        },
    }


def cnp(name, ns, spec, valid="True"):
    return {
        "kind": "CiliumNetworkPolicy",
        "metadata": {"name": name, "namespace": ns, "annotations": {"nordlys.ai/change": "CHG1", "kubectl.kubernetes.io/last-applied-configuration": "{}"}},
        "spec": spec,
        "status": {"conditions": [{"type": "Valid", "status": valid, "message": "m"}]},
    }


SNAT = {"endpointSelector": {}, "ingress": [{"fromCIDR": ["100.64.10.0/28"], "toPorts": [{"ports": [{"port": "8000", "protocol": "TCP"}]}]}]}
ALLOWLIST = {
    "kind": "CiliumClusterwideNetworkPolicy",
    "metadata": {"name": "egress-fqdn-allowlist"},
    "spec": {
        "endpointSelector": {"matchExpressions": [{"key": "k8s:io.kubernetes.pod.namespace", "operator": "In", "values": ["f5-cne-core"]}]},
        "egress": [
            {"toFQDNs": [{"matchName": "repo.f5.com"}, {"matchPattern": "*.ngc.nvidia.com"}], "toPorts": [{"ports": [{"port": "443", "protocol": "TCP"}]}]},
            {"toEntities": ["cluster"]},
        ],
    },
}


def test_selector_matches_source_prefixed_and_plain_keys():
    labels = policy.endpoint_labels(["k8s:app=web", "k8s:io.kubernetes.pod.namespace=a", "reserved:host"])
    assert policy.selects({}, labels)
    assert policy.selects({"matchLabels": {"app": "web"}}, labels)
    assert policy.selects({"matchLabels": {"k8s:app": "web", "any:io.kubernetes.pod.namespace": "a"}}, labels)
    assert not policy.selects({"matchLabels": {"reserved:app": "web"}}, labels)
    assert policy.selects({"matchExpressions": [{"key": "k8s:io.kubernetes.pod.namespace", "operator": "In", "values": ["a", "b"]}]}, labels)
    assert not policy.selects({"matchExpressions": [{"key": "app", "operator": "DoesNotExist"}]}, labels)
    assert policy.selects({"matchExpressions": [{"key": "host", "operator": "Exists"}]}, labels)  # reserved:host has no value
    assert not policy.selects(None, labels)


@pytest.mark.parametrize(
    "pattern,name,exact,want",
    [
        ("repo.f5.com", "REPO.f5.com.", True, True),
        ("repo.f5.com", "x.repo.f5.com", True, False),
        ("*.ngc.nvidia.com", "api.ngc.nvidia.com", False, True),
        ("*.ngc.nvidia.com", "a.b.ngc.nvidia.com", False, False),
        ("**.ngc.nvidia.com", "a.b.ngc.nvidia.com", False, True),
        ("*", "anything.example", False, True),
        ("product.*.f5.com", "product.apis.f5.com", False, True),
    ],
)
def test_fqdn_patterns(pattern, name, exact, want):
    assert policy.fqdn_matches(pattern, name, exact) is want


def test_a_moved_snat_range_is_not_admitted_and_the_old_one_is():
    ceps = [cep("claims-0", "tenant-halberd", {"app": "claims"}), cep("other", "tenant-quillon", {"app": "x"})]
    obj = cnp("allow-bnk-snat", "tenant-halberd", SNAT)
    view, selected = policy.policy_view(obj, ceps, {}, ipaddress.ip_network("100.64.11.5"))
    assert [c["metadata"]["name"] for c in selected] == ["claims-0"]  # a CNP only selects in its namespace
    assert view["admitsCidrIngress"] is False and view["admitsCidrEgress"] is None
    assert view["rules"][0]["cidrs"] == ["100.64.10.0/28"] and view["rules"][0]["ports"] == ["8000/TCP"]
    assert view["annotations"] == {"nordlys.ai/change": "CHG1"}
    view, _ = policy.policy_view(obj, ceps, {}, ipaddress.ip_network("100.64.10.0/30"))
    assert view["admitsCidrIngress"] is True


def test_cidr_sets_excepts_groups_and_deny_rules():
    spec = {
        "endpointSelector": {},
        "ingress": [{"fromCIDRSet": [{"cidr": "10.0.0.0/8", "except": ["10.9.0.0/16"]}, {"cidrGroupRef": "partners"}, {"cidrGroupRef": "gone"}]}],
        "ingressDeny": [{"fromCIDR": ["192.0.2.0/24"]}],
    }
    groups = policy.cidr_group_map([{"metadata": {"name": "partners"}, "spec": {"externalCIDRs": ["192.0.2.0/24"]}}])
    obj = cnp("p", "a", spec)
    rule = policy.policy_view(obj, [], groups)[0]["rules"][0]
    assert rule["cidrs"] == ["10.0.0.0/8", "192.0.2.0/24"] and rule["unresolvedCidrGroups"] == ["gone"]
    assert policy.policy_view(obj, [], groups, ipaddress.ip_network("10.1.2.3"))[0]["admitsCidrIngress"] is True
    assert policy.policy_view(obj, [], groups, ipaddress.ip_network("10.9.0.1"))[0]["admitsCidrIngress"] is False
    assert policy.policy_view(obj, [], groups, ipaddress.ip_network("192.0.2.7"))[0]["admitsCidrIngress"] is False  # denied wins


def test_a_ports_only_rule_and_world_entity_cover_any_address():
    obj = cnp("p", "a", {"endpointSelector": {}, "ingress": [{"toPorts": [{"ports": [{"port": "80"}]}]}]})
    view = policy.policy_view(obj, [], {}, ipaddress.ip_network("203.0.113.9"))[0]
    assert view["rules"][0]["allPeers"] and view["admitsCidrIngress"] is True
    obj = cnp("p", "a", {"endpointSelector": {}, "egress": [{"toEntities": ["world"]}]})
    assert policy.policy_view(obj, [], {}, ipaddress.ip_network("203.0.113.9"))[0]["admitsCidrEgress"] is True


def test_an_allowlist_that_lost_a_name_does_not_allow_it():
    ceps = [cep("cwc", "f5-cne-core", {"app": "cwc"}), cep("nim", "nim-shared", {"app": "nim"})]
    view, selected = policy.policy_view(ALLOWLIST, ceps, {}, None, "product.apis.f5.com")
    assert view["allowsFqdnEgress"] is False and [c["metadata"]["name"] for c in selected] == ["cwc"]
    assert policy.policy_view(ALLOWLIST, ceps, {}, None, "api.ngc.nvidia.com")[0]["allowsFqdnEgress"] is True


def test_output_orders_invalid_first_and_marks_selected_endpoints():
    ceps = [cep("claims-0", "tenant-halberd", {"app": "claims"}), cep("lonely", "tenant-halberd", {"app": "x"})]
    pols = [cnp("allow-bnk-snat", "tenant-halberd", {"endpointSelector": {"matchLabels": {"app": "claims"}}, "ingress": [{}]}), cnp("bad", "tenant-halberd", SNAT, valid="False")]
    views, eps, counts = policy.policies_output(pols, ceps, {}, None, None, 200)
    assert views[0]["name"] == "bad" and views[0]["valid"] is False
    assert counts == {"policies": 2, "invalid": 1, "endpoints": 2, "ingressEnforced": 2, "egressEnforced": 0, "notReady": 0, "unselected": 0}
    assert {e["name"]: e["selectedBy"] for e in eps}["lonely"] == ["CiliumNetworkPolicy/tenant-halberd/bad"]


STATUS = """KVStore:                 Disabled
Kubernetes:              Ok         1.35 (v1.35.2) [linux/amd64]
Cilium:                  Ok   1.20.3 (v1.20.3-5d0f0f91)
Cilium health daemon:    Ok
IPAM:                    IPv4: 15/254 allocated from 10.8.5.0/24,
Controller Status:       127/129 healthy
  Name                                 Last success   Last error   Count   Message
  sync-policymap-1234                  never          2m ago       14      failed
Hubble:                  Ok              Current/Max Flows: 4,095/4,095 (100.00%), Flows/s: 23.66   Metrics: Ok
Cluster health:          12/13 reachable   (2026-12-14T23:12:21Z)
Modules Health:          Stopped(0) Degraded(1) OK(73)
"""


def test_cilium_dbg_status_is_parsed_into_facts():
    s = agents.parse_status(STATUS)
    assert s["cilium"] == "Ok" and s["version"] == "1.20.3" and s["kubernetes"] == "Ok"
    assert s["controllers"] == {"healthy": 127, "total": 129} and s["allControllersHealthy"] is False
    assert s["clusterHealth"] == {"reachable": 12, "nodes": 13} and s["allNodesReachable"] is False
    assert s["ipam"] == {"allocated": 15, "total": 254} and s["hubbleFlows"] == {"current": 4095, "max": 4095}
    assert s["modules"] == {"stopped": 0, "degraded": 1, "ok": 73}
    assert agents.problem_free(s) is False
    assert agents.problem_free(agents.parse_status("Cilium: Ok 1.20.3\nKubernetes: Ok\n")) is True
    assert agents.parse_status("")["cilium"] is None and agents.problem_free(None) is None


def flow(reason, src_ns, src_pod, dst, port, when, direction="INGRESS", src_ip="100.64.11.2", names=None):
    return {
        "time": when, "verdict": "DROPPED", "drop_reason_desc": reason, "traffic_direction": direction,
        "IP": {"source": src_ip, "destination": "10.8.1.1"}, "l4": {"TCP": {"destination_port": port}},
        "source": {"namespace": src_ns, "pod_name": src_pod, "identity": 2 if not src_pod else 4000,
                   "labels": ["reserved:world"] if not src_pod else ["k8s:app=x"],
                   "workloads": [{"name": "cwc", "kind": "Deployment"}] if src_pod else []},
        "destination": dst, "destination_names": names, "node_name": "gpu01",
    }


def test_hubble_drops_are_grouped_by_reason_peers_and_port():
    dst = {"namespace": "tenant-halberd", "pod_name": "claims-0", "workloads": [{"name": "claims", "kind": "ReplicaSet"}], "identity": 31170}
    lines = [json.dumps({"flow": flow("POLICY_DENIED", None, None, dst, 8000, f"2026-12-14T23:0{i}:00Z")}) for i in range(3)]
    lines.append(json.dumps({"flow": flow("POLICY_DENIED", "f5-cne-core", "cwc-1", {"identity": 2, "labels": ["reserved:world"]}, 443,
                                          "2026-12-14T23:05:00Z", "EGRESS", "10.8.0.4", ["product.apis.f5.com"])}))
    lines.append(json.dumps({"lost_events": {"num_events_lost": 3}}))
    lines.append("not json")
    flows, other = hubble.parse_lines("\n".join(lines))
    assert len(flows) == 4 and other == 2
    groups, reasons = hubble.group_drops(flows, 200)
    assert reasons == [{"reason": "POLICY_DENIED", "count": 4}]
    top = groups[0]
    assert top["count"] == 3 and top["firstSeen"] == "2026-12-14T23:00:00Z" and top["lastSeen"] == "2026-12-14T23:02:00Z"
    assert top["source"]["reserved"] == ["world"] and top["source"]["ips"] == ["100.64.11.2"]
    assert top["destination"]["workload"] == "claims" and top["destination"]["pods"] == ["claims-0"]
    egress = groups[1]
    assert egress["direction"] == "EGRESS" and egress["destination"]["names"] == ["product.apis.f5.com"]
    assert egress["source"]["workload"] == "cwc" and egress["port"] == 443
    assert hubble.group_drops(flows, 1)[0] == [top]


def test_since_and_input_checks():
    assert [hubble.since_arg(s) for s in (3600, 1800, 90)] == ["1h", "30m", "90s"]
    assert parse_duration("2h", "since", 60, 86400) == 7200
    for bad in ("2 weeks", "0m", "2d"):
        with pytest.raises(RwError) as exc:
            parse_duration(bad, "since", 60, 86400)
        assert exc.value.code == "invalid_input"
    assert probe_cidr("100.64.11.5") == ipaddress.ip_network("100.64.11.5/32") and probe_cidr("") is None
    with pytest.raises(RwError):
        probe_cidr("100.64.11")
    assert probe_fqdn("Product.APIs.f5.com.") == "product.apis.f5.com"
    with pytest.raises(RwError):
        probe_fqdn("not a name")


def test_projection_round_trip_keeps_container_limits_and_never_asks_for_env():
    text = '@\ns:metadata.name=p\ns:spec.nodeName=n\nj:status.conditions=[{"type":"Ready","status":"True"}]\nc:main|img:1|{"nvidia.com/gpu":"4"}\nc:side|img:2|\n'
    doc = POD.parse(text, many=True)["items"][0]
    assert doc["spec"]["containers"] == [{"name": "main", "image": "img:1", "resources": {"limits": {"nvidia.com/gpu": "4"}}}, {"name": "side", "image": "img:2"}]
    assert "env" not in POD.template(True) and "env" not in Projection(values=("status",)).template(False)
    with pytest.raises(RwError):
        POD.parse("garbage", many=False)


SHARED = ("errors", "clock", "budget", "k8s", "common", "project", "pods")
PACKAGES = {
    "k8s-cilium-health": "k8s_cilium_health",
    "k8s-gpu-operator-health": "k8s_gpu_operator_health",
    "k8s-dynamo-health": "k8s_dynamo_health",
    "k8s-slinky-health": "k8s_slinky_health",
}


@pytest.mark.parametrize("module", SHARED)
def test_the_shared_modules_are_the_same_copy_in_every_ai_factory_skill(module):
    """Copied, never imported across skills: the copies must not drift (only the package name differs)."""
    texts = {
        skill: (SKILLS / skill / "lib" / pkg / f"{module}.py").read_text().replace(pkg, "PKG")
        for skill, pkg in PACKAGES.items()
    }
    assert len(set(texts.values())) == 1, sorted(texts)


def test_integer_settings_are_checked_before_they_reach_argv():
    from types import SimpleNamespace

    from k8s_cilium_health.common import setting_int

    assert setting_int(SimpleNamespace(max_flows=100), "max_flows", 1, 20000) == 100
    for bad in (0, 20001, True, "100"):
        with pytest.raises(RwError) as exc:
            setting_int(SimpleNamespace(max_flows=bad), "max_flows", 1, 20000)
        assert exc.value.code == "invalid_input"


def _target_ctx(path):
    from types import SimpleNamespace

    return SimpleNamespace(resource=SimpleNamespace(type=None, path=path, name=path.rsplit("/", 1)[-1]))


def test_the_agent_daemonset_target_means_every_namespace_unless_the_input_names_one():
    from k8s_cilium_health.fetch import policy_target

    daemonset = _target_ctx("kubernetes/connections/c/namespaces/kube-system/daemonsets/cilium")
    assert policy_target(daemonset) == ("kubernetes/daemonset", None)
    assert policy_target(daemonset, "tenant-a") == ("kubernetes/daemonset", "tenant-a")
    namespace = _target_ctx("kubernetes/connections/c/namespaces/tenant-a")
    assert policy_target(namespace) == ("kubernetes/namespace", "tenant-a")
    assert policy_target(namespace, "tenant-a") == ("kubernetes/namespace", "tenant-a")
    for ctx, wanted in ((namespace, "tenant-b"), (daemonset, "Not_A_Name")):
        with pytest.raises(RwError) as exc:
            policy_target(ctx, wanted)
        assert exc.value.code == "invalid_input"
    with pytest.raises(RwError) as exc:
        policy_target(_target_ctx("kubernetes/connections/c/namespaces/kube-system/statefulsets/cilium"))
    assert exc.value.code == "invalid_input"
