"""Parsers, classification, the check's verdicts, discovery and the explore allow-list, on
synthetic output in each vendor's documented format."""

import filecmp
from pathlib import Path

import pytest
from runwhen_capability import RwError

from conftest import ROOT, FakeCtx
from linux_ssh import check, discovery, explore, gpu, ib, ovs, ssh


# ------------------------------------------------------------------------------------ copies


def test_every_lib_copy_matches_the_connectors():
    source = ROOT / "connectors/linux-ssh/lib"
    copies = [p for p in ROOT.glob("*/*/lib") if p != source]
    assert len(copies) == 5
    for copy in copies:
        cmp = filecmp.dircmp(source, copy, ignore=["__pycache__"])
        stack = [cmp]
        while stack:
            c = stack.pop()
            assert not (c.left_only or c.right_only or c.diff_files), f"{copy} differs: {c.left_only, c.right_only, c.diff_files}"
            stack.extend(c.subdirs.values())


def test_every_script_has_the_rw_compat_block():
    for script in ROOT.glob("*/*/scripts/*.py"):
        assert script.read_text().startswith("# rw-compat:"), script


# ------------------------------------------------------------------------------------ ssh


def test_argv_is_static_and_holds_no_connection_value():
    argv = ssh.argv("run", "osl1-r07-gpu01", True, 10, ssh.quote("nvidia-smi", "-L"))
    assert argv == ["sh", "-c", ssh.STUB, "linux-ssh", "run", "osl1-r07-gpu01", "root", "10", "nvidia-smi -L"]
    assert ssh.quote("journalctl", "--since", "1 hour ago") == "journalctl --since '1 hour ago'"


def test_target_of():
    assert ssh.target_of({"type": "linux-ssh/connection", "name": "c"}) == ""
    assert ssh.target_of({"type": "linux-ssh/host", "name": "osl1-r07-gpu01"}) == "osl1-r07-gpu01"
    with pytest.raises(RwError):
        ssh.target_of({"type": "kubernetes/node", "name": "x"})


def test_result_notes_and_failures():
    res = ssh.Result(255, "", "linux-ssh: config auth=password sudo=off hostkeys=unverified\n"
                     "u@h: Permission denied (publickey,password).\r\n"
                     "linux-ssh: host key not verified: ED25519 SHA256:abc\n")
    assert res.config == {"auth": "password", "sudo": "off", "hostkeys": "unverified"}
    assert res.host_key == {"verified": False, "fingerprints": ["ED25519 SHA256:abc"]}
    assert ssh.ssh_failure(res)[0] == "permission_denied"
    assert ssh.ssh_failure(ssh.Result(255, "", "ssh: connect to host h port 22: Connection refused"))[0] == "unreachable"
    assert ssh.ssh_failure(ssh.Result(255, "", "ibpanic: stat of IB device 'x' failed")) is None
    assert ssh.Result(254, "", "linux-ssh: not_found: no host named x").wrapper_error == ("not_found", "no host named x")


@pytest.mark.parametrize(
    "rc, stderr, code",
    [
        (127, "bash: line 1: ovs-vsctl: command not found", "dependency"),
        (1, "dmesg: read kernel buffer failed: Operation not permitted", "permission_denied"),
        (1, "sudo: a password is required", "permission_denied"),
        (255, "ibwarn: [1] mad_rpc_open_port: can't open UMAD port (mlx5_0:1)", "permission_denied"),
        (1, "ovs-vsctl: no bridge named br-int", "not_found"),
        (255, "ibpanic: [1] main: stat of IB device 'mlx5_9' failed: No such file or directory", "not_found"),
        (1, "Error: Unable to connect to host engine. Host engine connection invalid/disconnected.", "dependency"),
        (1, 'ovs-appctl: cannot read pidfile "/var/run/openvswitch/ovs-vswitchd.pid" (No such file or directory)', "dependency"),
        (2, "something else", "internal"),
    ],
)
def test_classify(rc, stderr, code):
    assert ssh.classify(rc, stderr) == code


# ------------------------------------------------------------------------------------ nvidia-smi

QUERY = """0, 00000000:1B:00.0, GPU-aaaa, NVIDIA B200, 1652, 595.91.07, P0, 52, 643.31, 1000.00, 66, 172802, 183359, 0, 0, 2, 5, 5, 16, 16
Unable to determine the device handle for GPU0000:43:00.0: Unknown Error
2, 00000000:52:00.0, GPU-cccc, NVIDIA B200, 1653, 595.91.07, P0, 91, [N/A], 1000.00, 70, 1, 183359, [N/A], 3, [N/A], 4, 5, 8, 16
"""

REMAP = """
==============NVSMI LOG==============

Attached GPUs                             : 3
GPU 00000000:1B:00.0
    ECC Errors
        Volatile
            DRAM Correctable              : 0
    Remapped Rows
        Correctable Error                 : 0
        Uncorrectable Error               : 0
        Pending                           : No
        Remapping Failure Occurred        : No
        Bank Remap Availability Histogram
            Max                           : 2560 bank(s)
    Temperature
        GPU Current Temp                  : 52 C
Unable to determine the device handle for gpu 0000:43:00.0: Unknown Error
GPU 00000000:52:00.0
    Remapped Rows
        Correctable Error                 : 1
        Uncorrectable Error               : 2
        Pending                           : Yes
        Remapping Failure Occurred        : No
"""


def test_parse_query_and_remap():
    gpus = gpu.parse_query(QUERY)
    assert [g["state"] for g in gpus] == ["ok", "lost", "ok"]
    assert gpus[1] == {"index": 1, "busId": "00000000:43:00.0", "state": "lost", "error": "Unknown Error"}
    assert gpus[2]["powerW"] is None and gpus[2]["eccUncorrectedVolatile"] == 3 and gpus[0]["pcieWidth"] == 16
    remap = gpu.parse_remapped_rows(REMAP)
    assert remap["00000000:1B:00.0"] == {"correctable": 0, "uncorrectable": 0, "pending": False, "failure": False}
    assert remap["00000000:52:00.0"]["pending"] is True and "00000000:43:00.0" not in remap


def test_list_gpus_flags():
    ctx = FakeCtx({gpu.query_command(gpu.QUERY_FIELDS): (15, QUERY, ""),
                   "nvidia-smi -q -d ROW_REMAPPER": (0, REMAP, "")})
    out = gpu.list_gpus(ctx, "h1", 85)
    assert out["summary"] == {"count": 3, "lost": 1, "driverVersion": "595.91.07", "temperatureAboveMax": 1,
                              "uncorrectedEcc": 2, "remapPending": 1, "remapFailure": 0, "pcieWidthBelowMax": 1,
                              "maxTemperatureC": 85}
    assert all(env["LINUX_SSH_EXEC"].endswith("sshexec.py") for _, env in ctx.calls)


def test_bus_ids():
    assert gpu.bus_id("0000:43:00") == "00000000:43:00.0"
    assert gpu.bus_key("00000000:9D:00.0") == "0000:9d:00"
    assert gpu.bus_id("nonsense") is None


# ------------------------------------------------------------------------------------ Xid

DMESG = """[   14.680000] NVRM: loading NVIDIA UNIX Open Kernel Module for x86_64  595.91.07
[11549632.000000] NVRM: GPU at PCI:0000:43:00: GPU-dd07
[11549632.002000] NVRM: GPU Board Serial Number: 1652
[11549632.003000] NVRM: Xid (PCI:0000:43:00): 79, pid='<unknown>', name=<unknown>, GPU has fallen off the bus.
[Mon Dec 14 09:00:00 2026] NVRM: Xid (PCI:0000:1b:00): 13, pid=4242, name=python3, Graphics SM Warp Exception
2026-12-14T09:30:00,250000+01:00 NVRM: Xid (PCI:0000:1b:00): 31, pid=4243, name=python3, MMU Fault
"""


def test_parse_xids_all_time_formats():
    events = gpu.parse_xids(DMESG)
    assert [e["xid"] for e in events] == [79, 13, 31]
    assert events[0]["uptimeSeconds"] == 11549632.003 and events[0]["time"] is None
    assert events[0]["gpuUuid"] == "GPU-dd07" and events[0]["gpuSerial"] == "1652" and events[0]["pid"] is None
    assert events[1]["time"] == "2026-12-14T09:00:00Z" and events[1]["process"] == "python3"
    assert events[2]["time"] == "2026-12-14T08:30:00Z"
    assert events[0]["name"] == "GPU has fallen off the bus"


def test_list_xid_events_maps_gpus():
    smi = "0, 00000000:1B:00.0, GPU-aaaa, 1652\nUnable to determine the device handle for GPU0000:43:00.0: Unknown Error\n"
    ctx = FakeCtx({gpu.xid_command("dmesg", 0): (0, DMESG, ""), gpu.query_command(gpu.MAP_FIELDS): (15, smi, "")})
    out = gpu.list_xid_events(ctx, "h1", "dmesg", "", 2)
    assert out["events"]["total"] == 3 and out["events"]["omitted"] == 1
    assert [e["xid"] for e in out["events"]["items"]] == [31, 13]
    assert out["byXid"] == {"79": 1, "13": 1, "31": 1}
    lost = next(g for g in out["byGpu"] if g["busId"] == "00000000:43:00.0")
    assert lost["gpuIndex"] == 1 and lost["xids"] == [79]
    with pytest.raises(RwError):
        gpu.list_xid_events(ctx, "h1", "syslog", "", 2)


# ------------------------------------------------------------------------------------ DCGM

DISCOVERY = """2 GPUs found.
+--------+----------------------------------------------------------------------+
| GPU ID | Device Information                                                   |
+--------+----------------------------------------------------------------------+
| 0      | Name: NVIDIA H100 80GB HBM3                                          |
|        | PCI Bus ID: 00000000:18:00.0                                         |
|        | Device UUID: GPU-1111                                                |
+--------+----------------------------------------------------------------------+
| 1      | Name: NVIDIA H100 80GB HBM3                                          |
|        | PCI Bus ID: 00000000:2A:00.0                                         |
|        | Device UUID: GPU-2222                                                |
+--------+----------------------------------------------------------------------+
4 NvSwitches found.
+-----------+
| Switch ID |
+-----------+
| 11        |
+-----------+
"""

HEALTH = """Health Monitor Report
+------------------+---------------------------------------------------------+
| Overall Health:  Warning                                                   |
+==================+=========================================================+
| GPU ID: 0        | Warning                                                 |
|                  | PCIe system: Warning - Detected more than 8 PCIe        |
|                  | replays per minute for GPU 0: 13                        |
|                  | Memory system: Warning - 1 pending row remap            |
+------------------+---------------------------------------------------------+
"""

DIAG = """Successfully ran diagnostic for group.
+---------------------------+------------------------------------------------+
| Diagnostic                | Result                                         |
+===========================+================================================+
|-----  Metadata  ----------+------------------------------------------------|
| DCGM Version              | 3.3.5                                          |
|-----  Deployment  --------+------------------------------------------------|
| Denylist                  | Pass                                           |
| Persistence Mode          | Fail - GPU: 1                                  |
|                           | GPU1: Fail                                     |
| Warning                   | GPU 1 Persistence mode for GPU 1 is disabled.  |
+---------------------------+------------------------------------------------+
"""


def test_dcgm_parsers():
    assert [g["busId"] for g in gpu.parse_discovery(DISCOVERY)] == ["00000000:18:00.0", "00000000:2A:00.0"]
    health = gpu.parse_health(HEALTH)
    assert health["overall"] == "Warning"
    [entity] = health["entities"]
    assert [i["system"] for i in entity["incidents"]] == ["PCIe", "Memory"]
    assert entity["incidents"][0]["message"].startswith("Detected more than 8 PCIe replays")
    diag = gpu.parse_diag(DIAG)
    assert diag["metadata"] == {"DCGM Version": "3.3.5"}
    persistence = next(t for t in diag["tests"] if t["name"] == "Persistence Mode")
    assert persistence["result"] == "Fail" and persistence["gpus"] == {"1": "Fail"} and persistence["warnings"]
    assert diag["failed"] == ["Persistence Mode"]


def test_dcgm_health_without_a_report_fails():
    ctx = FakeCtx({"dcgmi discovery -l": (0, DISCOVERY, ""), "dcgmi health -c": (0, "Error: no watches\n", "")})
    with pytest.raises(RwError, match="health watches"):
        gpu.check_dcgm_health(ctx, "h1")


# ------------------------------------------------------------------------------------ OVS

SHOW = """1f0c0de4-0000-4000-8000-000000000001
    Manager "ptcp:6640"
    Bridge sf-internal
        fail_mode: secure
        datapath_type: netdev
        Port pf1vf0
            Interface pf1vf0
                type: dpdk
                error: "could not open network device pf1vf0 (No such device)"
        Port "sf-internal"
            Interface "sf-internal"
                type: internal
    Bridge br-ex
        Port eth0
            tag: 10
            Interface eth0
    ovs_version: "3.2.1005"
"""

INTERFACES = """_uuid               : 11111111-0000-4000-8000-000000000001
error               : "could not open network device pf1vf0 (No such device)"
link_state          : down
mtu                 : []
mtu_request         : []
name                : pf1vf0
statistics          : {rx_dropped=0, tx_dropped=17, rx_packets=5}
type                : dpdk

_uuid               : 11111111-0000-4000-8000-000000000002
admin_state         : up
error               : []
link_state          : up
mtu                 : 9000
mtu_request         : 9000
name                : sf-internal
options             : {dpdk-devargs="0000:03:00.1,dv_flow_en=2", n_rxq="2"}
statistics          : {}
type                : internal
"""


def test_ovsdb_values():
    assert ovs.value('{doca-init="true", hw-offload="true"}') == {"doca-init": "true", "hw-offload": "true"}
    assert ovs.value("{}") == {} and ovs.value("[]") == [] and ovs.value("9000") == 9000
    assert ovs.value('{a="x,y", b=[1, 2]}') == {"a": "x,y", "b": "[1, 2]"}
    assert ovs.atom('"a\\"b"') == 'a"b'


def test_ovs_show_and_interfaces():
    show = ovs.parse_show(SHOW)
    assert show["ovsVersion"] == "3.2.1005" and [b["name"] for b in show["bridges"]] == ["sf-internal", "br-ex"]
    internal = show["bridges"][0]
    assert internal["datapathType"] == "netdev" and internal["failMode"] == "secure"
    assert internal["ports"][0]["interfaces"][0]["error"].startswith("could not open")
    assert show["bridges"][1]["ports"][0]["tag"] == 10 and show["bridges"][1]["ports"][0]["interfaces"][0]["type"] is None
    ctx = FakeCtx({"ovs-vsctl show": (0, SHOW, ""), "ovs-vsctl list Interface": (0, INTERFACES, "")})
    out = ovs.list_ovs_interfaces(ctx, "h1", 9000)
    by = {i["name"]: i for i in out["interfaces"]}
    assert by["pf1vf0"]["mtu"] is None and by["pf1vf0"]["mtuBelowExpected"] is None and by["pf1vf0"]["txDropped"] == 17
    assert by["sf-internal"]["mtu"] == 9000 and by["sf-internal"]["bridge"] == "sf-internal"
    assert all(root for (argv, _) in ctx.calls for root in [argv[6] == "root"])


def test_ovs_config_and_flows():
    ctx = FakeCtx({"ovs-vsctl show": (0, SHOW, ""), "ovs-vsctl get Open_vSwitch . other_config": (0, "{}\n", ""),
                   "ovs-appctl dpctl/show": (0, "netdev@ovs-netdev:\n  lookups: hit:9 missed:2 lost:1\n  flows: 14135\n", ""),
                   "ovs-appctl dpctl/dump-flows type=offloaded | wc -l": (0, "0\n", ""),
                   "ovs-appctl dpctl/dump-flows type=non-offloaded | wc -l": (0, "14100\n", "")})
    config = ovs.get_ovs_config(ctx, "h1")
    assert config["hwOffload"] is False and config["docaInit"] is False
    assert config["bridges"][0]["interfaceErrors"][0]["interface"] == "pf1vf0"
    flows = ovs.count_datapath_flows(ctx, "h1")
    assert flows == {"datapaths": [{"datapath": "netdev@ovs-netdev", "hit": 9, "missed": 2, "lost": 1, "flows": 14135}],
                     "offloaded": 0, "nonOffloaded": 14100, "offloadedShare": 0.0}


def test_flow_count_with_a_failed_dump_is_an_error():
    ctx = FakeCtx({"ovs-appctl dpctl/show": (0, "netdev@ovs-netdev:\n  flows: 3\n", ""),
                   "ovs-appctl dpctl/dump-flows type=offloaded | wc -l": (0, "0\n", "ovs-appctl: cannot connect to ovs-vswitchd")})
    with pytest.raises(RwError) as exc:
        ovs.count_datapath_flows(ctx, "h1")
    assert exc.value.code == "dependency"


# ------------------------------------------------------------------------------------ InfiniBand

IBSTAT = """CA 'mlx5_3'
\tCA type: MT4129
\tNumber of ports: 1
\tFirmware version: 28.47.1088
\tNode GUID: 0x0ae6ae50e87883c8
\tPort 1:
\t\tState: Down
\t\tPhysical state: Polling
\t\tRate: 10
\t\tBase lid: 21
\t\tSM lid: 1
\t\tPort GUID: 0x49e5e16f8f47e96e
\t\tLink layer: InfiniBand
CA 'mlx5_8'
\tCA type: MT41692
\tPort 1:
\t\tState: Active
\t\tPhysical state: LinkUp
\t\tRate: 200
\t\tLink layer: Ethernet
"""

PERF = """# Port counters: Lid 21 port 1 (CapMask: 0x5A00)
PortSelect:......................1
CounterSelect:...................0x0000
SymbolErrorCounter:..............65535
LinkErrorRecoveryCounter:........3
LinkDownedCounter:...............3
PortRcvErrors:...................0
VL15Dropped:.....................12
PortXmitData:....................4294967295
"""


def test_ib_parsers_and_flags():
    ports = ib.parse_ibstat(IBSTAT)
    assert [(p["ca"], p["linkLayer"]) for p in ports] == [("mlx5_3", "InfiniBand"), ("mlx5_8", "Ethernet")]
    counters, lid = ib.parse_perfquery(PERF)
    assert lid == 21 and counters["SymbolErrorCounter"] == 65535 and "CounterSelect" not in counters
    above, saturated = ib.counter_flags(counters, ib.THRESHOLD_DEFAULTS)
    assert above == ["SymbolErrorCounter", "LinkErrorRecoveryCounter", "LinkDownedCounter"]
    assert saturated == ["SymbolErrorCounter"]
    ctx = FakeCtx({"ibstat": (0, IBSTAT, ""), "perfquery -C mlx5_3 -P 1": (0, PERF, "")})
    out = ib.list_ib_ports(ctx, "h1", "", 400)
    assert out["notActive"] == ["mlx5_3/1"] and out["infinibandPorts"] == 1
    counters_out = ib.get_ib_port_counters(ctx, "h1", "", dict(ib.THRESHOLD_DEFAULTS))
    assert counters_out["aboveMax"] == ["mlx5_3/1"] and len(counters_out["ports"]) == 1
    assert counters_out["thresholds"]["maxSymbolErrors"] == 10


# ------------------------------------------------------------------------------------ discovery


def test_discovery_helpers():
    assert discovery.parse_os_release('NAME="Ubuntu"\nVERSION_ID="24.04"\nID=ubuntu\nPRETTY_NAME="Ubuntu 24.04.3 LTS"\n') == {
        "id": "ubuntu", "versionId": "24.04", "prettyName": "Ubuntu 24.04.3 LTS"}
    assert discovery.parse_os_release("") is None
    assert discovery.parse_uname("h 6.8.0-88-generic x86_64\n") == ("h", "6.8.0-88-generic", "x86_64")
    assert discovery.parse_gpu_list("GPU 0: NVIDIA B200 (UUID: GPU-1)\nUnable to determine the device handle for GPU0000:43:00.0: x\n") == (2, "NVIDIA B200")
    assert discovery.role_of("5.15.0-1065-bluefield", 0) == "dpu"
    assert discovery.role_of("6.8.0", 8) == "gpu-server" and discovery.role_of("6.8.0", 0) == "server"


def test_discover_skips_a_host_that_fails():
    def answer(argv):
        if argv[4] == "hosts":
            return 0, "a\nb\n", ""
        if argv[5] == "b":
            return 255, "", "ssh: connect to host 10.0.0.2 port 22: No route to host"
        return {"uname -n -r -m": (0, "a 6.8.0 x86_64\n", ""), "cat /etc/os-release": (1, "", "cat: No such file"),
                "nvidia-smi -L": (127, "", "nvidia-smi: command not found")}[argv[-1]]

    ctx = FakeCtx(answer, resource={"type": "linux-ssh/connection", "path": "linux-ssh/connections/c", "name": "c"})
    outputs, sync = discovery.discover(ctx)
    assert outputs["summary"]["counts"] == {"host": 1} and sync["commit"]["partitions"][0]["status"] == "failed"
    [item] = sync["batches"][0]["items"]
    assert item["identity"] == {"platform": "linux-ssh", "chain": [{"type": "host", "name": "a"}]}
    assert item["document"]["missing"] == ["os-release"] and item["labels"] == {"role": "server"}
    assert ctx.errors[0][0] == "unreachable"


# ------------------------------------------------------------------------------------ check


def test_check_parsers():
    assert check.parse_rule({"command": "ovs-vsctl", "root": True}) == (("ovs-vsctl", True), None)
    assert check.parse_rule({"command": "/usr/bin/x"})[0] is None
    assert check.parse_rule({"scope": "x"})[0] is None
    assert check.parse_id("uid=1001(svc) gid=1001(svc)") == (1001, "svc")
    script = check.marker_script([("a", "command -v a"), ("b", "command -v b")])
    assert script == "echo @@a; command -v a; echo @@b; command -v b"
    assert check.parse_markers("@@a\n/usr/bin/a\n@@b\n") == {"a": ["/usr/bin/a"], "b": []}


def test_check_all_hosts_refuse_is_permission_denied():
    def answer(argv):
        if argv[4] == "hosts":
            return 0, "a\nb\n", ""
        return 255, "", "u@h: Permission denied (publickey).\r\n"

    with pytest.raises(RwError) as exc:
        check.check(FakeCtx(answer), [{"command": "nvidia-smi"}])
    assert exc.value.code == "permission_denied"


def test_check_sudo_verdicts():
    def answer(argv):
        if argv[4] == "hosts":
            return 0, "a\n", ""
        command = argv[-1]
        if command == "id":
            return 0, "uid=1001(svc) gid=1001(svc)\n", "linux-ssh: config auth=password sudo=on hostkeys=pinned\n"
        if command.startswith("echo @@nvidia-smi; command -v"):
            return 0, "@@nvidia-smi\n/usr/bin/nvidia-smi\n@@ovs-vsctl\n@@dmesg\n/usr/bin/dmesg\n", ""
        if command.startswith("echo @@dmesg; sudo -n -l"):
            return 1, "@@dmesg\n", "Sorry, user svc may not run sudo on a.\n"
        raise AssertionError(command)

    ctx = FakeCtx(answer)
    out = check.check(ctx, [{"command": "nvidia-smi"}, {"command": "ovs-vsctl", "root": True}, {"command": "dmesg", "root": True}])
    verdicts = [(r["rule"]["command"], r["verdict"]) for r in out["access"]["rules"]]
    assert verdicts == [("nvidia-smi", "granted"), ("ovs-vsctl", "denied"), ("dmesg", "denied")]
    assert out["hosts"][0]["sudo"] is True and out["hosts"][0]["hostKey"]["verified"] is True


# ------------------------------------------------------------------------------------ explore

ALLOWED = [
    "nvidia-smi -L", "nvidia-smi -q -i 1", "nvidia-smi --query-gpu=index,uuid --format=csv", "nvidia-smi topo -m",
    "dcgmi health -c", "dcgmi diag -r 1", "dcgmi discovery -l", "ovs-vsctl show", "ovs-vsctl --format=json list Interface",
    "ovs-vsctl get Open_vSwitch . other_config", "ovs-appctl dpctl/dump-flows -m type=offloaded",
    "ovs-ofctl dump-flows sf-internal", "ip -br link", "ip -d link show pf1vf0", "ss -tlnp", "ethtool -S p0",
    "journalctl -k --since '1 hour ago'", "journalctl -u nvidia-fabricmanager -n 50", "dmesg -T", "cat /proc/meminfo",
    "tail -n 100 /var/log/syslog", "ls -la /sys/class/infiniband", "ps -eo pid,user,args", "ps aux", "uname -a",
    "date +%s", "sysctl net.ipv4.ip_forward", "systemctl status openvswitch-switch", "perfquery -x -C mlx5_3 -P 1",
    "ibstat mlx5_3", "lspci -nn", "df -h /", "free -m", "hostname -f", "cat /etc/os-release",
]
REFUSED = [
    "dmesg | grep Xid", "cat /etc/shadow", "cat /proc/1/environ", "cat /root/.ssh/id_rsa", "cat /etc/passwd",
    "ovs-vsctl set interface p0 mtu_request=9000", "ovs-vsctl -- set x", "ovs-appctl vlog/set dbg",
    "dcgmi diag -r 3", "dcgmi health -s a", "nvidia-smi -r", "nvidia-smi -pl 500", "nvidia-smi -l 1",
    "journalctl -f", "tail -f /var/log/syslog", "dmesg -c", "perfquery -R", "ip link set p0 mtu 9000",
    "sysctl -w net.ipv4.ip_forward=1", "sysctl net.ipv4.ip_forward=1", "systemctl restart ovs-vswitchd", "rm -rf /",
    "sudo dmesg", "env", "sh -c id", "ps e", "ps auxe", "cat /proc/*/status", "echo $HOME", "/usr/bin/id",
    "hostname evil", "date 010100002030", "ethtool -s p0 speed 100", "ss -K", "cat ../etc/shadow",
    "ls /home/user/.ssh", "dmidecode -t 1; id",
]


@pytest.mark.parametrize("command", ALLOWED)
def test_explore_allows(command):
    assert explore.parse_command(command)[0] == command.split()[0]


@pytest.mark.parametrize("command", REFUSED)
def test_explore_refuses(command):
    with pytest.raises(RwError) as exc:
        explore.parse_command(command)
    assert exc.value.code == "invalid_input"


def test_explore_finalize_and_run():
    assert explore.finalize(["journalctl", "-k"], 500) == ["journalctl", "-k", "--no-pager", "-n", "500"]
    ctx = FakeCtx({"cat /proc/loadavg": (0, "0.1 0.2 0.3 1/2 3\n", ""), "ibstat": (127, "", "ibstat: command not found")})
    out = explore.run_command(ctx, "h1", "cat /proc/loadavg", False, 10, 1000)
    assert out == {"command": "cat /proc/loadavg", "root": False, "exitCode": 0, "lines": 1, "truncated": False,
                   "stdout": "0.1 0.2 0.3 1/2 3", "stderr": ""}
    out = explore.run_command(ctx, "h1", "ibstat", True, 10, 1000)
    assert out["exitCode"] == 127 and ctx.errors[-1][0] == "dependency"
    assert ctx.calls[-1][0][6] == "root"
    text, lines, cut = explore.cut("a\nb\nc\n", 2, 100)
    assert (text, lines, cut) == ("a\nb", 3, True)
