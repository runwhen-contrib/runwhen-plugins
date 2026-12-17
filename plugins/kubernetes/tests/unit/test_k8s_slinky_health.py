"""k8s-slinky-health: scontrol parsing, reservations against pods, Slinky objects."""

from datetime import datetime, timezone

from k8s_slinky_health import slurm

RESV = """ReservationName=corvex-esm3 StartTime=2026-12-14T22:00:00 EndTime=2026-12-15T18:00:00 Duration=20:00:00
   Nodes=slurm-worker-b200-burst-0 NodeCnt=1 CoreCnt=96 Features=(null) PartitionName=(null) Flags=SPEC_NODES
   TRES=cpu=96,gres/gpu=4
   Users=lvarga Groups=(null) Accounts=corvex Licenses=(null) State=ACTIVE BurstBuffer=(null)
   MaxStartDelay=(null)

ReservationName=maint StartTime=2026-12-20T08:00:00 EndTime=2026-12-20T10:00:00 Duration=02:00:00
   Nodes=slurm-worker-b200-[0-1] NodeCnt=2 Flags=MAINT TRES=cpu=400 State=INACTIVE
"""
JOBS = """JobId=48731 JobName=esm3-sweep
   UserId=lvarga(20004) GroupId=corvex(20004) MCS_label=N/A
   JobState=RUNNING Reason=None Dependency=(null)
   RunTime=8:58:24 TimeLimit=7-00:00:00 TimeMin=N/A
   StartTime=2026-12-14T22:01:00 EndTime=2026-12-21T22:01:00 Deadline=N/A
   Partition=b200-burst AllocNode:Sid=slurm-login-nordlys:6052
   NodeList=slurm-worker-b200-burst-0
   AllocTRES=cpu=96,node=1,billing=96,gres/gpu=4
   Reservation=corvex-esm3

JobId=48740 JobName=queued
   UserId=praman(20007) JobState=PENDING Reason=Resources Partition=b200 ReqTRES=cpu=200,gres/gpu:b200=8 AllocTRES=(null)
"""
NOW = datetime(2026, 12, 15, 8, 0, tzinfo=timezone.utc)
PODS = {"slurm-worker-b200-burst-0": {"pod": "slurm-worker-b200-burst-0", "k8sNode": "osl1-r07-gpu03", "ready": True, "gpus": 4}}


def test_records_keep_values_with_spaces_and_equals_signs():
    recs = slurm.parse_records("NodeName=n0 OS=Linux 6.8.0 #89-Ubuntu SMP State=DOWN+DRAIN+NOT_RESPONDING Reason=Not responding [slurm@2026-12-14T10:00:00]\n   CfgTRES=cpu=8,gres/gpu=8\n\nNo reservations in the system\n")
    assert len(recs) == 1 and recs[0]["OS"] == "Linux 6.8.0 #89-Ubuntu SMP" and recs[0]["CfgTRES"] == "cpu=8,gres/gpu=8"
    assert recs[0]["Reason"] == "Not responding [slurm@2026-12-14T10:00:00]"
    assert slurm.parse_records("No reservations in the system\n") == []
    v = slurm.node_view(recs[0], {})
    assert v["baseState"] == "DOWN" and v["flags"] == ["DRAIN", "NOT_RESPONDING"] and v["notResponding"] and v["gpus"] == 8 and v["pod"] is None


def test_tres_gpus_and_durations():
    assert slurm.gpus("cpu=96,node=1,gres/gpu=4") == 4
    assert slurm.gpus("cpu=1,gres/gpu:b200=8") == 8 and slurm.gpus("cpu=1") is None and slurm.gpus("(null)") is None
    assert [slurm.duration_hours(x) for x in ("20:00:00", "1-04:30:00", "45:00", "UNLIMITED")] == [20.0, 28.5, 0.75, None]
    assert slurm.expand_nodes("slurm-worker-b200-[0-2],login-0") == ["slurm-worker-b200-0", "slurm-worker-b200-1", "slurm-worker-b200-2", "login-0"]


def test_a_reservation_that_outlives_its_window_with_its_job_and_pod():
    jobs = sorted((slurm.job_view(r, NOW) for r in slurm.parse_records(JOBS)), key=slurm.job_sort_key)
    assert jobs[0]["state"] == "PENDING" and jobs[0]["gpus"] == 8 and jobs[0]["reason"] == "Resources"
    running = jobs[1]
    assert running["user"] == "lvarga" and running["reservation"] == "corvex-esm3" and running["gpus"] == 4 and running["runHours"] == 8.97
    views = [slurm.reservation_view(r, NOW, jobs, PODS, 12) for r in slurm.parse_records(RESV)]
    esm3, maint = views
    assert esm3["durationHours"] == 20.0 and esm3["durationAtOrAboveThreshold"] is True
    assert esm3["startedHoursAgo"] == 10.0 and esm3["endsInHours"] == 10.0 and esm3["gpus"] == 4
    assert esm3["runningJobs"] == [{"id": 48731, "name": "esm3-sweep", "user": "lvarga", "gpus": 4, "endTime": "2026-12-21T22:01:00"}]
    assert esm3["pods"] == [{"pod": "slurm-worker-b200-burst-0", "k8sNode": "osl1-r07-gpu03", "ready": True, "gpus": 4, "slurmNode": "slurm-worker-b200-burst-0"}]
    assert maint["state"] == "INACTIVE" and maint["startedHoursAgo"] is None and maint["flags"] == ["MAINT"]
    assert [p["slurmNode"] for p in maint["pods"]] == ["slurm-worker-b200-0", "slurm-worker-b200-1"] and maint["pods"][0]["pod"] is None


def test_slinky_workloads_roles_and_nodesets():
    def workload(name, container, owner=None):
        meta = {"name": name}
        if owner:
            meta["ownerReferences"] = [{"uid": owner}]
        return {"metadata": meta, "spec": {"template": {"spec": {"containers": [{"name": container}]}}}}
    nodesets = [{"metadata": {"name": "b200", "uid": "n1"}}, {"metadata": {"name": "b200-burst", "uid": "n2"}}]
    assert slurm.role_of(workload("slurm-controller", "slurmctld")) == "controller"
    assert slurm.role_of(workload("x", "nginx")) is None
    assert slurm.nodeset_for(workload("slurm-worker-b200", "slurmd"), nodesets) == "b200"
    assert slurm.nodeset_for(workload("slurm-worker-b200-burst", "slurmd"), nodesets) == "b200-burst"
    assert slurm.nodeset_for(workload("pods-of", "slurmd", owner="n1"), nodesets) == "b200"
    assert slurm.nodeset_for(workload("slurm-worker-h100", "slurmd"), nodesets) is None
    cr = {"metadata": {"name": "b200"}, "spec": {"controllerRef": {"name": "slurm"}, "replicas": 1},
          "status": {"readyReplicas": 1, "slurmDown": 0, "conditions": [{"type": "Ready", "status": "True"}], "selector": {"a": 1}}}
    v = slurm.cr_view(cr)
    assert v["controller"] == "slurm" and v["ready"] is True and v["status"] == {"readyReplicas": 1, "slurmDown": 0}


def test_the_slurmctld_statefulset_target_reads_its_own_namespace():
    from types import SimpleNamespace

    import pytest
    from k8s_slinky_health.errors import RwError
    from k8s_slinky_health.fetch import namespace_target

    def ctx(path, namespace=None):
        return SimpleNamespace(resource=SimpleNamespace(type=None, path=path, name=path.rsplit("/", 1)[-1], namespace=namespace))

    assert namespace_target(ctx("kubernetes/connections/c/namespaces/slurm/statefulsets/slurm-controller")) == "slurm"
    assert namespace_target(ctx("kubernetes/connections/c/namespaces/hpc/statefulsets/slurm", "hpc")) == "hpc"
    assert namespace_target(ctx("kubernetes/connections/c/namespaces/slurm")) == "slurm"
    with pytest.raises(RwError) as exc:
        namespace_target(ctx("kubernetes/connections/c/namespaces/slurm/deployments/slurm-restapi"))
    assert exc.value.code == "invalid_input"
