"""mlxlink (per-port PHY) and ibdiagnet (fabric sweep): parsers, flags, the private output directory's
life cycle, and the explore allow-list for them. Synthetic output in NVIDIA's documented formats."""

import pytest
from runwhen_capability import RwError

from conftest import FakeCtx
from linux_ssh import explore, ib, ssh

MLXLINK = """Operational Info
----------------
State                              : Active
Physical state                     : LinkUp
Speed                              : IB-NDR
Width                              : 4x
FEC                                : Standard_RS-FEC - (544,514)
Loopback Mode                      : No Loopback

Troubleshooting Info
--------------------
Status Opcode                      : 0
Group Opcode                       : N/A
Recommendation                     : High BER detected - clean or reseat the module

Physical Counters and BER Info
------------------------------
Time Since Last Clear [Min]        : 1440.0
Effective Physical Errors          : 10604
Effective Physical BER             : 4E-9
Raw Physical Errors Per Lane       : 853740,817019,85680661725,936360
Raw Physical BER                   : 6E-5
Link Down Counter                  : 3
Link Error Recovery Counter        : 3
Symbol Errors                      : 10604
Symbol BER                         : 4E-9

Module Info
-----------
Identifier                         : OSFP
Vendor Part Number                 : MMA4Z00-NS400
Temperature [C]                    : 50 [-5..75]
Bias Current [mA]                  : 7.120,7.220,7.270,7.280 [2..15]
Rx Power Current [dBm]             : 0.700,0.660,-6.562,0.570 [-9.9..4]
Tx Power Current [dBm]             : 1.250,1.220,1.290,1.220 [-6.4..4]

EYE Opening Info (PAM4)
-----------------------
Physical Grade                     : 5600,5600,2282,5595
Height Eye Opening [mV]            : 112,112,45,111
Phase Eye Opening [psec]           : 20,20,8,20
"""

THRESHOLDS = {**ib.THRESHOLD_DEFAULTS, **ib.PHY_THRESHOLD_DEFAULTS}

IBSTAT = """CA 'mlx5_3'
\tPort 1:
\t\tState: Active
\t\tPhysical state: LinkUp
\t\tRate: 400
\t\tBase lid: 21
\t\tLink layer: InfiniBand
CA 'mlx5_4'
\tPort 1:
\t\tState: Active
\t\tPhysical state: LinkUp
\t\tRate: 400
\t\tBase lid: 22
\t\tLink layer: InfiniBand
"""


def test_ber_and_lanes():
    assert ib.ber("4E-9") == 4e-9 and ib.ber("6E-5") == 6e-5 and ib.ber("1.5E-12") == 1.5e-12
    assert ib.ber("15E-255") == 0.0 and ib.ber("N/A") is None
    assert ib.lanes("0.700,0.660,-6.562,0.570 [-9.9..4]") == [0.7, 0.66, -6.562, 0.57]
    assert ib.lanes("853740,817019", int) == [853740, 817019] and ib.lanes("N/A") == []


def test_mlxlink_sections_and_flags():
    phy = ib.link_phy(ib.parse_sections(MLXLINK))
    assert phy["speed"] == "IB-NDR" and phy["fec"] == "Standard_RS-FEC - (544,514)" and phy["statusOpcode"] == 0
    assert phy["counters"]["effectivePhysicalBer"] == 4e-9 and phy["counters"]["rawPhysicalErrorsPerLane"][2] == 85680661725
    assert phy["module"]["temperatureC"] == 50.0 and phy["module"]["rxPowerDbm"][2] == -6.562
    assert phy["eye"]["physicalGrade"] == [5600, 5600, 2282, 5595]
    above, low = ib.phy_flags(phy, THRESHOLDS)
    assert above == ["effectivePhysicalBer", "rawPhysicalBer", "symbolErrors", "linkDownCounter", "linkErrorRecoveryCounter"]
    assert low == [2]
    healthy = ib.link_phy(ib.parse_sections(MLXLINK.replace("4E-9", "15E-255").replace("6E-5", "1E-10")
                                            .replace("10604", "0").replace(": 3", ": 0").replace("-6.562", "0.610")))
    assert ib.phy_flags(healthy, THRESHOLDS) == ([], [])


def test_get_ib_port_phy_partial_when_one_port_fails():
    ctx = FakeCtx({
        "ibstat": (0, IBSTAT, ""),
        ib.mlxlink_command("mlx5_3", 1, True): (0, MLXLINK, ""),
        ib.mlxlink_command("mlx5_4", 1, True): (1, "", '-E- Failed to open device: "mlx5_4", No such file or directory\n'),
    })
    out = ib.get_ib_port_phy(ctx, "h1", "", True, THRESHOLDS)
    assert out["aboveMax"] == ["mlx5_3/1"] and out["lowRxPower"] == ["mlx5_3/1"]
    assert out["ports"][1]["counters"] is None and ctx.errors[0][0] == "not_found" and ctx.errors[0][2] == "mlx5_4/1"
    assert all(argv[6] == "root" for argv, _ in ctx.calls[1:])
    assert out["thresholds"]["maxEffectiveBer"] == 1e-12


def test_mlxlink_command_is_read_only():
    assert ib.mlxlink_command("mlx5_3", 1, False) == "mlxlink -d mlx5_3 -p 1 -c -m"
    assert ib.mlxlink_command("mlx5_3", 1, True).endswith(" -e")


IBDIAGNET = """
Load Plugins from:
/usr/share/ibdiagnet2.1.1/plugins/

-I- Using port 1 as the local port.
---------------------------------------------
Discovery
-I- Discovering ... 35 nodes (2 Switches & 33 CA-s) discovered.
-I- Fabric Discover finished successfully

---------------------------------------------
Subnet Manager
-I- SM Info retrieving finished successfully
-I- Subnet Manager Check finished successfully (master SM: lid=0x0001 ufm mlx5_0/U1/P1, priority 15)

---------------------------------------------
Port Counters
-E- Ports counters value Check finished with errors
-E- lid=0x0015 dev=4129 gpu02 mlx5_3/U1/P1
        Performance Monitor counter     : Value
        symbol_error_counter            : 10605 (threshold=10)
-E- lid=0x0008 dev=54002 ibl01/P8
        Performance Monitor counter     : Value
        link_downed_counter             : 3 (threshold=0)

-E- Ports counters Difference Check (during run) finished with errors
-E- lid=0x0015 dev=4129 gpu02 mlx5_3/U1/P1
        Performance Monitor counter     : Diff
        symbol_error_counter            : 4 (threshold=0)

-W- BER Check finished with warnings
-W- gpu02 mlx5_3/U1/P1 - BER exceeds the threshold in port = 0x49e5e16f8f47e96e (Effective BER = 4E-9, Raw BER = 6E-5, threshold = 1E-12)

---------------------------------------------
Speed / Width checks
-I- Link Speed Check (Compare to supported link speed) finished successfully

---------------------------------------------
Summary
-I- Stage                     Warnings   Errors     Comment
-I- Discovery                 0          0
-I- Subnet Manager            0          0
-I- Port Counters             1          3
-I- Speed / Width checks      0          0
-I- Cable Diagnostic (Plugin) 0          0          Plugin not loaded

-I- You can find detailed errors/warnings in: /tmp/x/ibdiagnet2.log

-I- Subnet Manager            : /tmp/x/ibdiagnet2.sm
-I- Ports Counters            : /tmp/x/ibdiagnet2.pm
"""


def test_parse_ibdiagnet():
    r = ib.parse_ibdiagnet(IBDIAGNET)
    assert r["localPort"] == {"port": 1, "guid": None, "node": None}
    assert r["nodes"] == {"total": 35, "switches": 2, "cas": 33}
    assert r["masterSm"] == {"lid": 1, "node": "ufm mlx5_0/U1/P1", "priority": 15}
    assert [(s["name"], s["warnings"], s["errors"]) for s in r["stages"]] == [
        ("Discovery", 0, 0), ("Subnet Manager", 0, 0), ("Port Counters", 1, 3), ("Speed / Width checks", 0, 0),
        ("Cable Diagnostic (Plugin)", 0, 0)]
    assert r["stages"][-1]["comment"] == "Plugin not loaded" and r["logFile"] == "/tmp/x/ibdiagnet2.log"
    issues = r["issues"]
    assert len(issues) == 4 and all(i["stage"] == "Port Counters" for i in issues)
    assert issues[0] | {"message": None} == {"stage": "Port Counters", "severity": "error", "node": "gpu02 mlx5_3/U1/P1",
                                             "lid": 21, "check": "Value", "counter": "symbol_error_counter",
                                             "value": 10605, "threshold": 10, "effectiveBer": None, "rawBer": None,
                                             "message": None}
    assert issues[1]["node"] == "ibl01/P8" and issues[2]["check"] == "Diff"
    assert issues[3]["severity"] == "warning" and issues[3]["effectiveBer"] == 4e-9 and issues[3]["rawBer"] == 6e-5


TMP = "/tmp/runwhen-ibdiagnet.AbCdEf1234"


def sweep_ctx(diag=(0, IBDIAGNET, ""), mktemp=(0, TMP + "\n", ""), rm=(0, "", "")):
    return FakeCtx({
        ssh.quote("mktemp", "-d", ib.TMP_TEMPLATE): mktemp,
        ib.ibdiagnet_command(TMP, ib.THRESHOLD_DEFAULTS, False): diag,
        ssh.quote("rm", "-rf", "--", TMP): rm,
    })


def test_run_ibdiagnet_life_cycle():
    ctx = sweep_ctx()
    out = ib.run_ibdiagnet(ctx, "h1", True, False, dict(ib.THRESHOLD_DEFAULTS), 600, 2)
    assert out["removed"] is True and out["outputDir"] == TMP and out["totals"] == {"warnings": 1, "errors": 3}
    assert out["issues"]["total"] == 4 and out["issues"]["omitted"] == 2
    commands = [argv[-1] for argv, _ in ctx.calls]
    assert commands[0].startswith("mktemp -d") and commands[1].startswith(f"ibdiagnet -o {TMP} -P symbol_error_counter=10")
    assert "--pc" not in commands[1] and commands[2] == f"rm -rf -- {TMP}"
    assert [argv[6] for argv, _ in ctx.calls] == ["user", "root", "user"]


def test_run_ibdiagnet_refusals_and_cleanup():
    with pytest.raises(RwError, match="fabricSweep"):
        ib.run_ibdiagnet(sweep_ctx(), "h1", False, False, dict(ib.THRESHOLD_DEFAULTS), 600, 10)
    with pytest.raises(RwError, match="not a /tmp/runwhen-ibdiagnet"):
        ib.run_ibdiagnet(sweep_ctx(mktemp=(0, "/etc\n", "")), "h1", True, False, dict(ib.THRESHOLD_DEFAULTS), 600, 10)
    ctx = sweep_ctx(rm=(1, "", "rm: cannot remove 'x': Permission denied"))
    out = ib.run_ibdiagnet(ctx, "h1", True, False, dict(ib.THRESHOLD_DEFAULTS), 600, 10)
    assert out["removed"] is False and ctx.errors[0][0] == "permission_denied" and ctx.errors[0][2] == "cleanup"
    ctx = sweep_ctx(diag=(1, "", "-E- Failed to find an active local port\n"))
    with pytest.raises(RwError) as exc:
        ib.run_ibdiagnet(ctx, "h1", True, False, dict(ib.THRESHOLD_DEFAULTS), 600, 10)
    assert exc.value.code == "unreachable" and ctx.calls[-1][0][-1].startswith("rm -rf")


def test_run_ibdiagnet_removes_the_directory_when_ssh_fails():
    def answer(argv):
        command = argv[-1]
        if command.startswith("mktemp"):
            return 0, TMP + "\n", ""
        if command.startswith("ibdiagnet"):
            return 255, "", "ssh: connect to host h port 22: Connection refused"
        return 0, "", ""

    ctx = FakeCtx(answer)
    with pytest.raises(RwError):
        ib.run_ibdiagnet(ctx, "h1", True, False, dict(ib.THRESHOLD_DEFAULTS), 600, 10)
    assert ctx.calls[-1][0][-1] == f"rm -rf -- {TMP}"


@pytest.mark.parametrize("command", ["mlxlink -d mlx5_3 -p 1 -c -m -e", "mlxlink -d mlx5_0 --show_ber_monitor",
                                     "mlxlink -d mlx5_0 -p 1 --rx_fec_histogram --show_histogram"])
def test_explore_allows_mlxlink_reads(command):
    assert explore.parse_command(command)[0] == "mlxlink"


@pytest.mark.parametrize("command", ["mlxlink -d mlx5_3 --pc", "mlxlink -d mlx5_3 -a DN", "mlxlink -d mlx5_3 --speeds NDR",
                                     "mlxlink -d mlx5_3 --fec RS", "mlxlink -d mlx5_3 --rx_fec_histogram --clear_histogram",
                                     "ibdiagnet", "ibdiagnet --pc"])
def test_explore_refuses_mlxlink_writes_and_ibdiagnet(command):
    with pytest.raises(RwError):
        explore.parse_command(command)


def test_classify_new_messages():
    assert ssh.classify(1, "-E- Invalid port number: 2") == "not_found"
    assert ssh.classify(1, "-E- Failed to find an active local port") == "unreachable"
    assert ssh.classify(1, '-E- Failed to open device: "mlx5_0", Permission denied') == "permission_denied"
