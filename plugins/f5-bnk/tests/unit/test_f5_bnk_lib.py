"""Pure parts of the f5_bnk package (one copy per skill folder), with the real SDK's RwError.

Inputs are the shapes F5's BNK 2.4 docs print (bnk-cookbook sections 4 and 5) and objects as the
SUT for topology 215 serves them.
"""

import filecmp
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from runwhen_capability import RwError

ROOT = Path(__file__).resolve().parents[2]
SKILLS = sorted(p for p in (ROOT / "skills").iterdir() if (p / "lib" / "f5_bnk").is_dir())
sys.path.insert(0, str(ROOT / "skills" / "f5-bnk-install" / "lib"))

from f5_bnk import ai, bgp, debugapi, explore, install, kube, logs, network, security, tables  # noqa: E402

NOW = datetime(2026, 12, 14, 23, 0, 0, tzinfo=timezone.utc)


def _tree(path):
    return sorted(p.relative_to(path) for p in path.rglob("*") if p.is_file() and "__pycache__" not in p.parts)


def test_every_skill_carries_an_identical_copy_of_the_package():
    reference = ROOT / "skills" / "f5-bnk-install" / "lib" / "f5_bnk"
    assert len(SKILLS) == 8
    for skill in SKILLS:
        copy = skill / "lib" / "f5_bnk"
        assert _tree(copy) == _tree(reference), skill.name
        for rel in _tree(reference):
            assert filecmp.cmp(reference / rel, copy / rel, shallow=False), f"{skill.name}: {rel} drifted"


# --- tmctl and cmlsh ------------------------------------------------------------------------

DOCA = """port_id type_id type     queue request offloaded deleted total aged fails
------- ------- -------- ----- ------- --------- ------- ----- ---- -----
      0       0 STATIC       0       0        29       0    29    0     0
      0       2 DDOS RWL     0       0         0       0     0    0     0
      0       5 FLOW         0       0         0     123   123    0     0
"""

DOS = """context_name vector_name         profile_name        protocol_type status
------------ ------------------- ------------------- ------------- --------
Device       L3/4 BDoS                               L4 BDoS       Ready
Device       DNS AAAA Query      cnf-dns-ddos-global Device        Learning
attack_detected attack_count drops
--------------- ------------ -----
            0            0     0
"""


def test_tmctl_cells_keep_spaces_and_numbers():
    (t,) = tables.parse_tmctl(DOCA)
    assert t["columns"][:3] == ["port_id", "type_id", "type"]
    assert t["rows"][1]["type"] == "DDOS RWL"
    assert t["rows"][2] == {"port_id": 0, "type_id": 5, "type": "FLOW", "queue": 0, "request": 0,
                            "offloaded": 0, "deleted": 123, "total": 123, "aged": 0, "fails": 0}


def test_tmctl_reads_every_block_and_empty_cells():
    blocks = tables.parse_tmctl(DOS)
    assert [len(b["rows"]) for b in blocks] == [2, 1]
    assert blocks[0]["rows"][0] == {"context_name": "Device", "vector_name": "L3/4 BDoS", "profile_name": "",
                                    "protocol_type": "L4 BDoS", "status": "Ready"}
    assert blocks[1]["rows"][0]["attack_count"] == 0


def test_tmctl_caps_rows():
    (t,) = tables.parse_tmctl(DOCA, max_rows=1)
    assert len(t["rows"]) == 1 and t["omitted"] == 2


BGP = """
BGP router identifier 22.22.22.1, local AS number 2202
BGP table version is 26

Neighbor                                 V    AS     MsgRcv     MsgSen  TblVer    InQ   OutQ   Up/Down  State/PfxRcd   Desc
tmm-spine1(fe80::c4ad:6ff:fefa:5d36)     4 65000        517        579      26      0      0  01:30:16             4
10.200.33.1                              4 65101          0          0       0      0      0     never       Active   osl1-r07-tor-a
10.200.33.2                              4 65101          0          0       0      0      0     never  Idle (Admin)

Total number of neighbors 3

Total number of Established sessions 1
"""


def test_bgp_summary_states_and_interfaces():
    s = tables.parse_bgp_summary(BGP)
    assert (s["routerId"], s["localAs"], s["totalNeighbors"], s["establishedSessions"]) == ("22.22.22.1", 2202, 3, 1)
    a, b, c = s["neighbors"]
    assert (a["interface"], a["address"], a["state"], a["prefixesReceived"]) == ("tmm-spine1", "fe80::c4ad:6ff:fefa:5d36", "Established", 4)
    assert (b["state"], b["established"], b["description"]) == ("Active", False, "osl1-r07-tor-a")
    assert c["state"] == "Idle (Admin)"


def test_sessions_join_configured_peers():
    g = {"name": "global-config", "neighbors": [],
         "peerGroups": [{"name": "tors", "remoteAs": 65101,
                         "nodePeers": [{"node": "dpu3", "addresses": ["10.200.33.1", "10.200.33.2"]}]}]}
    expected = bgp.expected_peers("dpu3", [g], [])
    rows, unexpected = bgp.compare_sessions(tables.parse_bgp_summary(BGP), expected)
    assert [r["established"] for r in rows] == [False, False]
    assert [n["address"] for n in unexpected] == ["fe80::c4ad:6ff:fefa:5d36"]


# --- logs -------------------------------------------------------------------------------------

TMM_KV = ('2026-12-14T23:02:32.000000000Z Dec 14 23:02:32 f5-tmm-pqbbb tmm[15]: 01070638:4: "v"="1.0";"lt"="U";'
          '"l"="warning";"m"="Pool /tenant-halberd/halberd-claims-r0 member 10.8.1.2:8000 monitor status down. [ was up for 32d ]"')
TMM_AUDIT = ('<134>Jan 1 1:10:11 f5-tmm-7d5b489c5b-fffgt tmm1[36]: 01010058:6: audit log: action: CREATE; '
             'UUID: default-net-external-vlan; event: declTmm.vlan; Error: No error')
CWC = ('2026-12-14 18:44:37.534|A|error|1|Message="Error Post "https://product.apis.f5.com/ee/v1/entitlements/telemetry": '
       'context deadline exceeded, Telemetry report failed. Status Telemetry In Progress"')
CTRL = "2023-06-29 03:13:58.119|C|informational|1|CrKind=F5SPKIngressTCP|CrName=fastl4-nginx|AppNS=dp-apps|Event=CR|Operation=Add"
GO = ('"ts"="2026-03-19 17:11:16.889"|"l"="info"|"m"="coremond started"|"lt"="A"|"version"="0.7.27+0.0.6"|"ct"="f5-coremond"|"v"="1.0"')
DPDK = "dpdk[mlx5_core.sf.4]: Error: **** Fatal xnet DPDK Driver Configuration Error **** Failed to bind uio_pci_generic driver"


def test_log_formats():
    e = logs.parse_line(TMM_KV)
    assert (e["format"], e["level"], e["msgid"], e["ts"]) == ("tmm", "warning", "01070638", "2026-12-14T23:02:32.000000000Z")
    assert e["message"].startswith("Pool /tenant-halberd/halberd-claims-r0 member")
    assert logs.parse_line(TMM_AUDIT)["level"] == "info"
    cwc = logs.parse_line(CWC)
    assert cwc["level"] == "error" and cwc["message"].endswith("Status Telemetry In Progress")
    assert 'telemetry": context deadline exceeded' in cwc["message"]
    ctrl = logs.parse_line(CTRL)
    assert ctrl["fields"]["CrKind"] == "F5SPKIngressTCP" and ctrl["level"] == "info"
    go = logs.parse_line(GO)
    assert (go["format"], go["message"], go["fields"]["ct"]) == ("kv", "coremond started", "f5-coremond")
    assert logs.parse_line(DPDK)["level"] == "critical"
    assert logs.parse_line("   ") is None


def test_summary_folds_numbers_durations_and_counts_varying_fields():
    lines = [TMM_KV, TMM_KV.replace("10.8.1.2", "10.8.1.3").replace("32d", "56d")]
    entries = [logs.parse_line(x) for x in lines]
    entries += [{"level": "info", "message": "scheduled request", "fields": {"profile": p}} for p in ("kv", "kv", "least-load")]
    s = logs.summarize(entries)
    assert s["byLevel"] == {"warning": 2, "info": 3}
    warn = s["groups"][0]
    assert warn["count"] == 2 and "<ip>" in warn["template"] and "<dur>" in warn["template"]
    assert s["groups"][1]["fieldValues"] == {"profile": {"kv": 2, "least-load": 1}}


def test_since_must_be_a_kubectl_duration():
    assert logs.validate_since("1h30m") == "1h30m"
    with pytest.raises(RwError) as exc:
        logs.validate_since("7d")
    assert exc.value.code == "invalid_input"


def test_cwc_facts():
    facts = install.cwc_facts([logs.parse_line(CWC), {"message": "Config Report is ready to download"}])
    assert facts["telemetryFailures"]["count"] == 1 and facts["reportReadyToDownload"]["count"] == 1


# --- kubectl classification ---------------------------------------------------------------------

@pytest.mark.parametrize("stderr,code", [
    ('error: the server doesn\'t have a resource type "infras"', "absent"),
    ('Error from server (Forbidden): pods "x" is forbidden: User "u" cannot create resource "pods/exec"', "permission_denied"),
    ('Error from server (NotFound): gateways.gateway.networking.k8s.io "x" not found', "not_found"),
    ("error: unable to upgrade connection: container not found (\"debug\")", "dependency"),
    ("The connection to the server 192.0.2.10:6443 was refused - did you specify the right host or port?", "unreachable"),
    ("dial tcp 192.0.2.10:6443: i/o timeout", "unreachable"),
])
def test_classify(stderr, code):
    assert kube.classify(1, stderr) == code


def test_selector_arg():
    assert kube.selector_arg({"matchLabels": {"app": "f5-spk-cwc"}}) == "app=f5-spk-cwc"
    assert kube.selector_arg({"matchExpressions": [{"key": "tier", "operator": "In", "values": ["a", "b"]}]}) == "tier in (a,b)"
    assert kube.selector_arg({}) is None


# --- explore allow-list ---------------------------------------------------------------------------

@pytest.mark.parametrize("command,container,argv", [
    ("tmctl -d blade -w 999 virtual_server_stat -s name,clientside.tot_conns", "debug",
     ["tmctl", "-d", "blade", "-w", "999", "virtual_server_stat", "-s", "name,clientside.tot_conns"]),
    ("tmctl -w400 -dblade profile_udp_stat", "debug", ["tmctl", "-w400", "-dblade", "profile_udp_stat"]),
    ('cmlsh -e "show   bgp summary"', "f5-tmm-routing", ["cmlsh", "-e", "show bgp summary"]),
    ("configview uuid default-net-external-vlan", "debug", ["configview", "uuid", "default-net-external-vlan"]),
    ("bdt_cli -u -s tmm0:8850 route", "debug", ["bdt_cli", "-u", "-s", "tmm0:8850", "route"]),
])
def test_explore_allows_reads(command, container, argv):
    assert explore.check_command(command) == (container, argv)


@pytest.mark.parametrize("command", [
    "bdt_cli connection delete", "bdt_cli logLevel -l 1", "tcpdump -i any", "bash", "tmctl --reset virtual_server_stat",
    'cmlsh -e "clear ip bgp *"', 'cmlsh -e "show run; reload"', "tmctl -f /etc/shadow x", "tmctl virtual_server_stat | sh",
    "configview delete all", "",
])
def test_explore_refuses_everything_else(command):
    with pytest.raises(RwError) as exc:
        explore.check_command(command)
    assert exc.value.code == "invalid_input"


# --- network ------------------------------------------------------------------------------------

def test_ipam_label_name():
    assert network.ipam_label_name("f5-bnk_infra_ipamConfig_halberd-snat-pool_0_ipv4") == "halberd-snat-pool"
    assert network.ipam_label_name("default_my-infra_ipamConfig_listener-pool_ipv4") == "listener-pool"  # docs' older form
    assert network.ipam_label_name("x") is None


def _cnp(ns, name, cidrs, sets=()):
    return {"metadata": {"namespace": ns, "name": name},
            "spec": {"ingress": [{"fromCIDR": list(cidrs), "fromCIDRSet": [{"cidr": c} for c in sets]}]}}


def test_admission_finds_a_snat_range_the_policy_does_not_admit():
    cnps = [_cnp("tenant-halberd", "allow-bnk-snat", ["100.64.10.0/28"]), _cnp("inference", "allow", [], ["100.64.0.0/16"])]
    rows = network.admission(["100.64.11.0/28"], ["tenant-halberd", "inference", "nim-shared"], cnps)
    by_ns = {r["namespace"]: r for r in rows}
    assert by_ns["tenant-halberd"]["snat"][0]["admitted"] is False
    assert by_ns["inference"]["snat"][0] == {"snatCidr": "100.64.11.0/28", "admitted": True, "admittedBy": ["allow"]}
    assert by_ns["nim-shared"]["allAdmitted"] is None  # no CIDR policy there: not judged


def test_backend_namespaces_follow_parent_refs_and_backend_namespaces():
    routes = [{"metadata": {"namespace": "tenant-q", "name": "chat"},
               "spec": {"parentRefs": [{"name": "q-gw"}],
                        "rules": [{"backendRefs": [{"kind": "InferencePool", "name": "llama", "namespace": "inference"}, {"name": "local"}]}]}},
              {"metadata": {"namespace": "tenant-x", "name": "other"}, "spec": {"parentRefs": [{"name": "x-gw"}], "rules": []}}]
    assert network.backend_namespaces(routes, "tenant-q", "q-gw") == ["inference", "tenant-q"]


# --- AI -------------------------------------------------------------------------------------------

TOKENS = """token_counting=enabled,
user_id_source=api_key,
enforcement=enabled,
rate_limit_policy=per_user_per_model,
rate_limits=[
  {"model":"gpt-4*","tokens":10000,"window":3600},
  {"model":"*","tokens":500000,"window":86400}
],
rate_limit_action=drop,
hsl_publisher=f5-bnk-hsl-publisher-siem-pool-pool,
burst=3"""


def test_token_counting_annotation():
    gw = {"metadata": {"namespace": "nim", "name": "llm-gateway"},
          "spec": {"infrastructure": {"annotations": {"k8s.f5.com/ai-token-counting": TOKENS}}}}
    v = ai.token_counting_view(gw, {"f5-bnk-hsl-publisher-siem-pool-pool"})
    assert v["enabled"] and v["enforcement"] and v["policy"] == "per_user_per_model"
    assert v["limits"] == [{"model": "gpt-4*", "tokens": 10000, "in": None, "out": None, "window": 3600},
                           {"model": "*", "tokens": 500000, "in": None, "out": None, "window": 86400}]
    assert v["hslPublisherResolves"] is True and v["unknownKeys"] == ["burst"]


def test_nats_url_never_carries_credentials():
    assert ai.safe_url("nats://user:s3cret@nats.dynamo:4222") == "nats://nats.dynamo:4222"
    assert ai.has_userinfo("nats://tok@nats:4222") and not ai.has_userinfo("nats://nats:4222")


def test_hsl_pool_ids():
    h = {"metadata": {"namespace": "f5-bnk", "name": "hsl-publisher"}, "spec": {"syslog": [{"pool": "siem-pool"}]}}
    assert ai.hsl_pool_ids([h]) == {"f5-bnk-hsl-publisher-siem-pool-pool"}


# --- security -------------------------------------------------------------------------------------

def _sec(ns, name, created, target, ext):
    return {"metadata": {"namespace": ns, "name": name, "creationTimestamp": created},
            "spec": {"targetRefs": [target], "extensionRefs": [{"kind": ext, "name": "fw", "group": "k8s.f5net.com"}]}}


def test_oldest_policy_wins_and_ddos_needs_a_gatewayclass():
    gw = {"kind": "Gateway", "name": "gw"}
    old = _sec("t", "old", "2026-01-01T00:00:00Z", gw, "F5BigFwPolicy")
    new = _sec("t", "new", "2026-06-01T00:00:00Z", gw, "F5BigFwPolicy")
    ddos = _sec("t", "ddos", "2026-06-01T00:00:00Z", gw, "F5BigDdosGlobal")
    ext = {("F5BigFwPolicy", "t", "fw"): {"status": {"conditions": [{"type": "Programmed", "status": "True"}]}},
           ("F5BigDdosGlobal", "t", "fw"): {}}
    targets = {"Gateway/t/gw": {"metadata": {"namespace": "t", "name": "gw"}}}
    rows = {r["name"]: r for r in security.attachments([new, old, ddos], "SecPolicy", ext, set(), targets, {})}
    assert rows["new"]["overriddenBy"] == "t/old (F5BigFwPolicy)" and rows["old"]["overriddenBy"] is None
    assert "F5BigDdosGlobal attaches only through a GatewayClass target" in rows["ddos"]["problems"]


def test_firewall_lists_resolve_across_namespaces_separately():
    pol = {"metadata": {"namespace": "tenant-a", "name": "p"},
           "spec": {"rule": [{"name": "r", "action": "drop", "source": {"addressLists": ["shared", "gone"]}}]}}
    v = security.firewall_view(pol, {}, {("address", "shared"): {"f5-bnk"}})
    assert v["unresolvedLists"] == [{"rule": "r", "kind": "F5BigCneAddresslist", "name": "gone"}]
    assert v["listsInOtherNamespaces"] == [{"rule": "r", "kind": "F5BigCneAddresslist", "name": "shared", "namespaces": ["f5-bnk"]}]


# --- install --------------------------------------------------------------------------------------

def test_license_view_dates_and_no_jwt():
    lic = {"metadata": {"namespace": "f5-cne-core", "name": "lic"},
           "spec": {"jwt": "eyJsecret", "operationMode": "connected"},
           "status": {"licenseStatus": {"state": "Active", "expiryDate": "2026-12-30T00:00:00Z"},
                      "telemetryStatus": {"state": "Telemetry In Progress", "lastReport": "2026-11-01T00:00:00Z"}}}
    v = install.license_view(lic, NOW, warn_days=30, stale_days=35)
    assert v["expiringSoon"] is True and v["expired"] is False and v["daysToExpiry"] == 15.0
    assert v["telemetryOverdue"] is True and v["jwtPresent"] is True
    assert "eyJsecret" not in repr(v)


def test_cne_instance_components():
    obj = {"metadata": {"namespace": "f5-bnk", "name": "i", "generation": 4},
           "spec": {"product": {"type": "BNK"}, "intelligentLB": {"enabled": True}},
           "status": {"conditions": [
               {"type": "Available", "status": "True", "observedGeneration": 3},
               {"type": "DSSMAvailable", "status": "False", "reason": "Pending", "observedGeneration": 3},
               {"type": "EnvDiscovery-dpu1", "status": "False", "reason": "EnvDiscoveryFailed"}]}}
    v = install.cne_instance_view(obj)
    assert v["componentsNotAvailable"] == ["DSSM"] and v["envDiscovery"]["nodesFailed"] == ["dpu1"]
    assert v["features"] == {"intelligentLB": True} and v["staleGeneration"] is True


# --- Debug API ------------------------------------------------------------------------------------

def _tmm(name, cpu, conns, states, offload):
    return {"metadata": {"namespace": "f5-bnk", "name": name}, "spec": {"nodeName": f"{name}-node", "deviceID": "DP-0"},
            "status": {"cpuUtilization": cpu, "clientsideConnections": conns,
                       "bgp": {"neighbors": [{"address": f"10.0.0.{i}", "remoteAS": 65101, "state": s} for i, s in enumerate(states)]},
                       "dpuOffload": {"hwOffload": offload, "flowEntriesOffloaded": 0 if not offload else 100}}}


def test_debug_api_tmm_facts():
    views = [debugapi.tmm_view(_tmm("a", "60%", 700, ["Established", "Established"], True)),
             debugapi.tmm_view(_tmm("b", "4%", 0, ["Active", "Active"], True)),
             debugapi.tmm_view(_tmm("c", 92, 300, ["Established"], False)),
             debugapi.tmm_view({"metadata": {"namespace": "f5-bnk", "name": "d"}})]
    assert views[1]["bgpNotEstablished"] == ["10.0.0.0", "10.0.0.1"] and views[0]["cpuPercent"] == 60.0
    assert views[3]["cpuPercent"] is None and views[3]["hwOffload"] is None  # missing fields stay null
    f = debugapi.tmm_facts(views, cpu_high=85)
    assert (f["tmmsWithBgpDown"], f["tmmsWithoutHwOffload"], f["tmmsCpuHigh"]) == (["b"], ["c"], ["c"])
    assert f["tmmsWithoutClientConnections"] == ["b"] and f["cpuSpread"] == 88.0


def test_loglevel_verbose_and_qkview():
    ll = debugapi.loglevel_view({"metadata": {"namespace": "f5-bnk", "name": "f5-tmm-x"},
                                 "spec": {"containers": [{"name": "f5-tmm", "level": "debug"}, {"name": "debug", "level": "INFO"}]}})
    assert ll["verbose"] == ["f5-tmm"]
    qk = debugapi.qkview_view({"metadata": {"name": "id1", "annotations": {"ops.f5net.com/requested-by": "noc"}},
                               "spec": {"filename": "f"}, "status": {"phase": "Completed"}})
    assert (qk["id"], qk["requestedBy"], qk["phase"]) == ("id1", "noc", "Completed")
