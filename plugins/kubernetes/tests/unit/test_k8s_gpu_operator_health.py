"""k8s-gpu-operator-health: ClusterPolicy and operands, GPU nodes, DCGM exposition, nvidia-smi."""

from k8s_gpu_operator_health import gpu

LOST = """0, 00000000:1B:00.0, GPU-aaa, NVIDIA B200, 50, 136.06, 0, 0, 183359, 0
Unable to determine the device handle for GPU0000:43:00.0: Unknown Error
2, 00000000:52:00.0, GPU-bbb, NVIDIA B200, 56, [N/A], 97, 152000, 183359, 0
"""


def test_nvidia_smi_rows_and_lost_gpus():
    gpus, unreachable, other = gpu.parse_smi(LOST + "NVIDIA-SMI has failed because it couldn't communicate with the NVIDIA driver.\n")
    assert [g["index"] for g in gpus] == [0, 2]
    assert gpus[1] == {"index": 2, "pciBusId": "00000000:52:00.0", "uuid": "GPU-bbb", "name": "NVIDIA B200", "temperatureC": 56,
                       "powerW": None, "utilizationPercent": 97, "memoryUsedMiB": 152000, "memoryTotalMiB": 183359, "eccUncorrectedVolatile": 0}
    assert gpus[0]["powerW"] == 136.06
    assert unreachable == [{"pciBusId": "0000:43:00.0", "error": "Unknown Error",
                            "message": "Unable to determine the device handle for GPU0000:43:00.0: Unknown Error"}]
    assert other and other[0].startswith("NVIDIA-SMI has failed")


EXPOSITION = """# HELP DCGM_FI_DEV_GPU_TEMP GPU temperature (in C).
# TYPE DCGM_FI_DEV_GPU_TEMP gauge
DCGM_FI_DEV_GPU_TEMP{gpu="0",UUID="GPU-aaa",pci_bus_id="00000000:1B:00.0",device="nvidia0",modelName="NVIDIA B200",Hostname="n1",DCGM_FI_DRIVER_VERSION="595.91.07",container="main",namespace="inference",pod="w-0"} 88
DCGM_FI_DEV_GPU_TEMP{gpu="2",UUID="GPU-bbb",pci_bus_id="00000000:52:00.0",modelName="NVIDIA B200",Hostname="n1"} 51
DCGM_FI_DEV_XID_ERRORS{gpu="1",UUID="GPU-ccc",pci_bus_id="00000000:43:00.0",modelName="NVIDIA B200",Hostname="n1"} 79
DCGM_FI_DEV_POWER_USAGE{gpu="0",UUID="GPU-aaa"} 412.5
DCGM_FI_DEV_ECC_DBE_VOL_TOTAL{gpu="2",UUID="GPU-bbb"} 3
DCGM_FI_DEV_XID_ERRORS{gpu="0",UUID="GPU-aaa"} 0
DCGM_FI_UNKNOWN{gpu="0"} 1
go_goroutines 12
"""


def test_dcgm_rows_flags_and_missing_gpus():
    rows = gpu.flag_rows(gpu.gpu_rows(gpu.parse_exposition(EXPOSITION), "n1"), 85)
    by = {r["gpu"]: r for r in rows}
    assert sorted(by) == [0, 1, 2]
    assert by[0]["temperatureC"] == 88 and by[0]["atOrAboveTemperature"] is True and by[0]["powerW"] == 412.5
    assert by[0]["pod"] == "inference/w-0" and by[0]["xidNonZero"] is False and by[0]["driverVersion"] == "595.91.07"
    assert by[1]["xid"] == 79 and by[1]["xidNonZero"] is True and by[1]["temperatureC"] is None and by[1]["atOrAboveTemperature"] is None
    assert by[2]["uncorrectableErrors"] is True and by[0]["uncorrectableErrors"] is None
    assert gpu.missing_indices(4, rows) == [3] and gpu.missing_indices(None, rows) is None


def node(name, cap, alloc, labels=None, taints=None):
    return {"metadata": {"name": name, "labels": labels or {}}, "spec": {"taints": taints or []},
            "status": {"capacity": {"nvidia.com/gpu": cap}, "allocatable": {"nvidia.com/gpu": alloc},
                       "conditions": [{"type": "Ready", "status": "True"}]}}


def pod(ns, name, node_name, gpus, phase="Running", sched=None):
    return {"metadata": {"name": name, "namespace": ns}, "spec": {"nodeName": node_name, "containers": [{"name": "c", "resources": {"limits": {"nvidia.com/gpu": str(gpus)}}}]},
            "status": {"phase": phase, "conditions": [sched] if sched else []}}


def test_a_node_that_lost_a_gpu_and_the_pod_that_cannot_land():
    labels = {"nvidia.com/gpu.present": "true", "nvidia.com/gpu.count": "8", "nvidia.com/gpu.product": "NVIDIA-B200",
              "nvidia.com/cuda.driver.major": "595", "nvidia.com/cuda.driver.minor": "91", "nvidia.com/cuda.driver.rev": "07"}
    n = node("gpu03", "8", "7", labels, [{"key": "nordlys.ai/pool", "value": "batch", "effect": "NoSchedule"}])
    pods = [pod("inference", "decode-1", "gpu03", 4), pod("nim", "embed", "gpu03", 1), pod("nim", "chat", "gpu03", 3),
            pod("inference", "decode-2", None, 4, "Pending", {"type": "PodScheduled", "status": "False", "reason": "Unschedulable",
                                                             "message": "0/13 nodes are available: 1 Insufficient nvidia.com/gpu."})]
    v = gpu.gpu_node_view(n, pods)
    assert v["gpuCapacity"] == 8 and v["gpuAllocatable"] == 7 and v["allocatableBelowCapacity"] is True
    assert v["gpusRequested"] == 8 and v["gpusFree"] == -1 and v["driverVersion"] == "595.91.07"
    assert v["taints"] == ["nordlys.ai/pool=batch:NoSchedule"] and v["labelGpuCount"] == 8
    assert v["gpuPods"][0] == {"pod": "inference/decode-1", "gpus": 4}
    pending = gpu.pending_gpu_pods(pods)
    assert pending == [{"namespace": "inference", "name": "decode-2", "gpus": 4, "reason": "Unschedulable",
                        "message": "0/13 nodes are available: 1 Insufficient nvidia.com/gpu.", "insufficientGpu": True}]
    assert gpu.is_gpu_node(n) and not gpu.is_gpu_node(node("cp01", None, None))


def test_cluster_policy_and_operand_names():
    cp = {"metadata": {"name": "cluster-policy"}, "spec": {"driver": {"enabled": True, "version": "595.91.07"}, "dcgm": {"enabled": False}},
          "status": {"state": "notReady", "namespace": "gpu-operator", "conditions": [{"type": "Ready", "status": "False", "reason": "OperandNotReady"}]}}
    v = gpu.cluster_policy_view(cp)
    assert v["state"] == "notReady" and v["ready"] is False and v["readyCondition"]["reason"] == "OperandNotReady"
    assert v["components"] == [{"name": "driver", "enabled": True, "version": "595.91.07"}, {"name": "dcgm", "enabled": False, "version": None}]
    assert gpu.cluster_policy_view(None) is None
    assert [gpu.component_of(n) for n in ("nvidia-dcgm-exporter", "nvidia-dcgm", "nvidia-gpu-driver-ubuntu24.04-7c9f",
                                          "gpu-operator-node-feature-discovery-worker", "something-else")] == ["dcgmExporter", "dcgm", "driver", "nfd", None]


def test_a_gpu_node_target_asks_about_that_node_unless_all_nodes_widens_it():
    from types import SimpleNamespace

    import pytest
    from k8s_gpu_operator_health.errors import RwError
    from k8s_gpu_operator_health.fetch import gpu_target

    def ctx(path):
        return SimpleNamespace(resource=SimpleNamespace(type=None, path=path, name=path.rsplit("/", 1)[-1]))

    node = ctx("kubernetes/connections/c/nodes/gpu03")
    assert gpu_target(node) == "gpu03"
    assert gpu_target(node, True) is None
    assert gpu_target(ctx("kubernetes/connections/c")) is None
    with pytest.raises(RwError) as exc:
        gpu_target(node, "true")
    assert exc.value.code == "invalid_input"
