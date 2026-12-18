"""Pure parts of the kafka_base package (one copy per skill folder), with the real SDK's RwError.

Inputs are Kafka 3.7's CLI text as ConsumerGroupCommand, TopicCommand, GetOffsetShell and ConsoleConsumer print it
(the shapes rw-sut topology 217 serves).
"""

import filecmp
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from runwhen_capability import RwError

ROOT = Path(__file__).resolve().parents[2]
SKILLS = sorted(p for p in (ROOT / "skills").iterdir() if (p / "lib" / "kafka_base").is_dir())
sys.path.insert(0, str(ROOT / "skills" / "kafka-consumer-groups" / "lib"))

from kafka_base import explore, kube, parse  # noqa: E402


def _tree(path):
    return sorted(p.relative_to(path) for p in path.rglob("*") if p.is_file() and "__pycache__" not in p.parts)


def test_every_skill_carries_an_identical_copy_of_the_package():
    reference = ROOT / "skills" / "kafka-consumer-groups" / "lib" / "kafka_base"
    assert len(SKILLS) == 4
    for skill in SKILLS:
        copy = skill / "lib" / "kafka_base"
        assert _tree(copy) == _tree(reference), skill.name
        for rel in _tree(reference):
            assert filecmp.cmp(reference / rel, copy / rel, shallow=False), f"{skill.name}: {rel} drifted"


# --- kafka-consumer-groups.sh ------------------------------------------------------------------

OFFSETS = """
GROUP           TOPIC                       PARTITION  CURRENT-OFFSET  LOG-END-OFFSET  LAG             CONSUMER-ID                                                   HOST            CLIENT-ID
dms-offerlane   crosscore.deployment.events 8          360726          360726          0               consumer-dms-offerlane-1-4f3f6ee2-9c06-5a52-7562-1b7259232a00 /10.8.125.242   consumer-dms-offerlane-1
dms-offerlane   crosscore.deployment.events 6          0               0               0               consumer-dms-offerlane-1-4f3f6ee2-9c06-5a52-7562-1b7259232a00 /10.8.125.242   consumer-dms-offerlane-1

GROUP           TOPIC                       PARTITION  CURRENT-OFFSET  LOG-END-OFFSET  LAG             CONSUMER-ID     HOST            CLIENT-ID
dms-northgate   crosscore.deployment.events 8          360714          360726          12              -               -               -
dms-northgate   crosscore.deployment.events 6          -               0               -               -               -               -
"""

STATES = """
GROUP                                                   COORDINATOR (ID)          ASSIGNMENT-STRATEGY  STATE           #MEMBERS
dms-cobalt                                              kafka-5.kafka-headless.kafka.svc.cluster.local:9092 (5)                      Empty           0

GROUP                                                   COORDINATOR (ID)          ASSIGNMENT-STRATEGY  STATE           #MEMBERS
dms-fcsa                                                kafka-4.kafka-headless.kafka.svc.cluster.local:9092 (4) range                Stable          2
"""

MEMBERS = """
GROUP           CONSUMER-ID                                                   HOST            CLIENT-ID                #PARTITIONS     ASSIGNMENT
dms-northgate   consumer-dms-northgate-1-64861a03-bf97-d0a5-1127-ec679bf58ab0 /10.8.18.38     consumer-dms-northgate-1 6               crosscore.deployment.events(0,1,2,3,4,5)
"""


def test_group_offsets_and_states():
    rows = parse.group_offsets(OFFSETS)
    assert len(rows) == 4
    assert rows[0] == {"group": "dms-offerlane", "topic": "crosscore.deployment.events", "partition": 8,
                       "currentOffset": 360726, "logEndOffset": 360726, "lag": 0,
                       "consumerId": "consumer-dms-offerlane-1-4f3f6ee2-9c06-5a52-7562-1b7259232a00",
                       "host": "10.8.125.242", "clientId": "consumer-dms-offerlane-1"}
    assert rows[2]["consumerId"] is None and rows[2]["lag"] == 12
    assert rows[3]["currentOffset"] is None and rows[3]["lag"] is None
    states = parse.group_states(STATES)
    assert states["dms-cobalt"] == {"coordinator": "kafka-5.kafka-headless.kafka.svc.cluster.local:9092",
                                    "coordinatorId": 5, "assignmentStrategy": None, "state": "Empty", "members": 0}
    assert states["dms-fcsa"]["assignmentStrategy"] == "range" and states["dms-fcsa"]["members"] == 2


def test_group_notices_and_errors():
    stderr = "\nConsumer group 'dms-cobalt' has no active members.\n\nWarning: Consumer group 'x' is rebalancing.\n"
    stdout = "\nError: Consumer group 'gone' does not exist.\n"
    assert parse.group_notices(stdout, stderr) == {"dms-cobalt": "no-active-members", "x": "rebalancing",
                                                   "gone": "does-not-exist"}
    assert parse.errors(stdout) == ["Consumer group 'gone' does not exist."]
    assert parse.group_list_states("GROUP           STATE\ndms-micro       Empty\n") == {"dms-micro": "Empty"}


def test_group_members():
    (m,) = parse.group_members(MEMBERS)
    assert m["host"] == "10.8.18.38" and m["partitions"] == 6
    assert m["assignment"] == {"crosscore.deployment.events": [0, 1, 2, 3, 4, 5]}


# --- kafka-topics.sh, kafka-get-offsets.sh, kafka-console-consumer.sh ---------------------------

def test_topics_describe():
    text = ("Topic: t\tTopicId: nBz2264ItvEtP4m9OoE6iw\tPartitionCount: 2\tReplicationFactor: 3\t"
            "Configs: min.insync.replicas=2,retention.ms=1209600000\n"
            "\tTopic: t\tPartition: 0\tLeader: 2\tReplicas: 2,0,1\tIsr: 2,1,0\n"
            "\tTopic: t\tPartition: 1\tLeader: none\tReplicas: 3,1,2\tIsr: \n")
    topics, parts = parse.topics_describe(text)
    assert topics == {"t": {"topicId": "nBz2264ItvEtP4m9OoE6iw", "partitionCount": 2, "replicationFactor": 3,
                            "configs": {"min.insync.replicas": "2", "retention.ms": "1209600000"}}}
    assert parts[0] == {"topic": "t", "partition": 0, "leader": 2, "replicas": [2, 0, 1], "isr": [2, 1, 0]}
    assert parts[1]["leader"] is None and parts[1]["isr"] == []
    assert parse.topics_describe("Topic: e\tTopicId: x\tPartitionCount: 1\tReplicationFactor: 1\tConfigs: \n")[0][
        "e"]["configs"] == {}


def test_offsets_and_records():
    assert parse.offsets("t:0:5\nt:10:7\nu:0:1\n", "t") == {("t", 0): 5, ("t", 10): 7}
    out = ('CreateTime:1797597007573\tPartition:3\tOffset:738420\tfcsa\t{"eventType":"CONFIG_CHECKPOINT"}\n'
           "CreateTime:1797597090089\tPartition:3\tOffset:738421\tnull\tplain text\n")
    recs = parse.console_records(out)
    assert recs[0] == {"timestamp": 1797597007573, "partition": 3, "offset": 738420, "key": "fcsa",
                       "value": '{"eventType":"CONFIG_CHECKPOINT"}'}
    assert recs[1]["key"] is None
    assert parse.processed("Processed a total of 5 messages\n") == 5


# --- explore allow-list ------------------------------------------------------------------------

@pytest.mark.parametrize("command", [
    "kafka-topics.sh --delete --topic t",
    "kafka-topics.sh --create --topic t --partitions 3",
    "kafka-topics.sh --alter --topic t --partitions 6",
    "kafka-consumer-groups.sh --reset-offsets --group g --all-topics --to-latest --execute",
    "kafka-consumer-groups.sh --delete --group g",
    "kafka-console-consumer.sh --topic t --group g --max-messages 5",
    "kafka-console-consumer.sh --topic t --max-messages 5",
    "kafka-configs.sh --alter --entity-type topics --entity-name t --add-config retention.ms=1",
    "kafka-console-producer.sh --topic t",
    "kafka-topics.sh --list; rm -rf /",
    "kafka-topics.sh --list | head",
])
def test_explore_refuses_writes_and_shell(command):
    with pytest.raises(RwError) as e:
        explore.check_command(command)
    assert e.value.code == "invalid_input"


def test_explore_allows_reads():
    assert explore.check_command("kafka-topics.sh --bootstrap-server x:9 --describe --topic t") == \
        ("kafka-topics.sh", ["--describe", "--topic", "t"])
    tool, args = explore.check_command("kafka-console-consumer.sh --topic t --partition 0 --offset 5 --max-messages 3")
    assert args[-2:] == ["--timeout-ms", explore.DEFAULT_TIMEOUT_MS]
    assert explore.check_command("kafka-consumer-groups.sh --list --state Empty")[1] == ["--list", "--state", "Empty"]
    assert explore.check_command("/opt/kafka/bin/kafka-metadata-quorum.sh describe --status")[1] == \
        ["describe", "--status"]


# --- kubectl ------------------------------------------------------------------------------------

class Ctx:
    def __init__(self, results):
        self.results = list(results)
        self.argvs = []

    def run(self, argv, check=False):
        self.argvs.append(argv)
        rc, out, err = self.results.pop(0)
        return SimpleNamespace(returncode=rc, stdout=out, stderr=err)


def test_exec_falls_back_to_opt_kafka_bin():
    ctx = Ctx([(1, "", 'error: Internal error occurred: exec: "kafka-topics.sh": executable file not found in $PATH'),
               (0, "t\n", "")])
    out, _ = kube.exec_tool(ctx, "kafka", "kafka-0", "kafka", "kafka-topics.sh", ["--list"])
    assert out == "t\n" and ctx.argvs[1][-2:] == ["/opt/kafka/bin/kafka-topics.sh", "--list"]


def test_exec_errors_are_classified():
    ctx = Ctx([(1, "", 'Error from server (Forbidden): pods "kafka-0" is forbidden: cannot create resource "pods/exec"')])
    with pytest.raises(RwError) as e:
        kube.exec_tool(ctx, "kafka", "kafka-0", "kafka", "kafka-topics.sh", ["--list"])
    assert e.value.code == "permission_denied"
    missing = [(1, "", "exec: executable file not found in $PATH")] * len(kube.BIN_DIRS)
    with pytest.raises(RwError) as e:
        kube.exec_tool(Ctx(missing), "kafka", "kafka-0", "kafka", "kafka-topics.sh", ["--list"])
    assert e.value.code == "dependency"


def test_broker_pod_choice():
    pods = kube.parse_pods("kafka-1\tRunning\tTrue\tn1\tkafka\nkafka-0\tPending\t\t\tkafka\n")
    assert [p["name"] for p in pods] == ["kafka-0", "kafka-1"] and pods[1]["ready"]
    ctx = Ctx([(0, '{"app":"kafka"}', ""), (0, "kafka-1\tRunning\tTrue\tn1\tkafka metrics\nkafka-0\tPending\t\t\tkafka\n", "")])
    ctx.resource = SimpleNamespace(type="kubernetes/statefulset", namespace="kafka", name="kafka", path="")
    pod, container, _ = kube.broker_pod(ctx, *kube.target(ctx))
    assert pod["name"] == "kafka-1" and container == "kafka"
    assert ctx.argvs[1][:7] == ["kubectl", "-n", "kafka", "get", "pods", "-l", "app=kafka"]
