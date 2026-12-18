"""The explore task's allow-list: Kafka admin commands that only read.

Allowed (the bootstrap server is the task's own; a command may not name another):
  kafka-topics.sh          --list | --describe, with read-only filters
  kafka-consumer-groups.sh --list | --describe | --reset-offsets --dry-run (prints the plan, changes nothing)
  kafka-get-offsets.sh     any
  kafka-console-consumer.sh --topic T --partition P [--offset O | --from-beginning] --max-messages N (N <= 500;
                           --timeout-ms is added when missing), never --group (that joins a group and commits)
  kafka-configs.sh         --describe
  kafka-log-dirs.sh        --describe
  kafka-metadata-quorum.sh describe --status | --replication
  kafka-broker-api-versions.sh
"""

import shlex

from kafka_base.errors import RwError

SHELL_CHARS = set(";|&`$<>(){}\\\n")
DEFAULT_TIMEOUT_MS = "15000"
MAX_MESSAGES = 500
READ_FLAGS = {
    "kafka-topics.sh": {"--list", "--describe", "--topic", "--topic-id", "--exclude-internal",
                        "--under-replicated-partitions", "--unavailable-partitions", "--under-min-isr-partitions",
                        "--at-min-isr-partitions", "--topics-with-overrides", "--if-exists"},
    "kafka-consumer-groups.sh": {"--list", "--describe", "--group", "--all-groups", "--members", "--verbose",
                                 "--offsets", "--state", "--timeout", "--reset-offsets", "--dry-run", "--topic",
                                 "--all-topics", "--to-earliest", "--to-latest", "--to-current", "--to-offset",
                                 "--shift-by", "--to-datetime", "--by-duration"},
    "kafka-get-offsets.sh": {"--topic", "--partitions", "--topic-partitions", "--time", "--exclude-internal-topics"},
    "kafka-console-consumer.sh": {"--topic", "--partition", "--offset", "--from-beginning", "--max-messages",
                                  "--timeout-ms", "--property", "--isolation-level"},
    "kafka-configs.sh": {"--describe", "--entity-type", "--entity-name", "--all", "--topics", "--brokers",
                         "--broker", "--broker-defaults", "--broker-loggers", "--groups", "--group"},
    "kafka-log-dirs.sh": {"--describe", "--broker-list", "--topic-list"},
    "kafka-metadata-quorum.sh": {"describe", "--status", "--replication"},
    "kafka-broker-api-versions.sh": set(),
}
FLAGS_WITHOUT_VALUE = {"--list", "--describe", "--exclude-internal", "--under-replicated-partitions",
                       "--unavailable-partitions", "--under-min-isr-partitions", "--at-min-isr-partitions",
                       "--topics-with-overrides", "--if-exists", "--all-groups", "--members", "--verbose", "--offsets",
                       "--reset-offsets", "--dry-run", "--all-topics", "--to-earliest", "--to-latest", "--to-current",
                       "--exclude-internal-topics", "--from-beginning", "--all", "--broker-defaults",
                       "--broker-loggers", "describe", "--status", "--replication", "--state"}


def check_command(command):
    """(tool, args) for an allowed command line (without --bootstrap-server); refuses anything else."""
    if not command or not command.strip():
        raise RwError("invalid_input", "command is empty")
    if any(c in SHELL_CHARS for c in command):
        raise RwError("invalid_input", "shell syntax is not allowed: give one Kafka command")
    try:
        words = shlex.split(command)
    except ValueError as e:
        raise RwError("invalid_input", f"cannot split the command: {e}") from None
    tool = words[0].rsplit("/", 1)[-1]
    if tool not in READ_FLAGS:
        raise RwError("invalid_input", f"{tool} is not allowed; allowed: {', '.join(sorted(READ_FLAGS))}")
    allowed = READ_FLAGS[tool]
    args = []
    i = 1
    while i < len(words):
        w = words[i]
        name = w.split("=", 1)[0]
        if name in ("--bootstrap-server", "--bootstrap-controller") or (
                name == "--broker-list" and tool != "kafka-log-dirs.sh"):
            i += 1 if "=" in w else 2
            continue
        if w.startswith("-") or tool == "kafka-metadata-quorum.sh":
            if name not in allowed:
                raise RwError("invalid_input", f"{tool} {name} is not allowed (read-only commands only)")
            args.append(w)
            if name not in FLAGS_WITHOUT_VALUE and "=" not in w:
                if name == "--state" or i + 1 >= len(words):
                    pass
                else:
                    i += 1
                    args.append(words[i])
        else:
            if tool == "kafka-consumer-groups.sh" and args and args[-1] == "--state":
                args.append(w)        # --list --state Empty
            else:
                raise RwError("invalid_input", f"unexpected argument {w!r}")
        i += 1
    if tool == "kafka-topics.sh" and not ({"--list", "--describe"} & set(args)):
        raise RwError("invalid_input", "kafka-topics.sh: only --list and --describe are allowed")
    if tool == "kafka-consumer-groups.sh":
        if not ({"--list", "--describe", "--reset-offsets"} & set(args)):
            raise RwError("invalid_input", "kafka-consumer-groups.sh: only --list, --describe and "
                                           "--reset-offsets --dry-run are allowed")
        if "--reset-offsets" in args and "--dry-run" not in args:
            raise RwError("invalid_input", "kafka-consumer-groups.sh --reset-offsets needs --dry-run here (no --execute)")
    if tool in ("kafka-configs.sh", "kafka-log-dirs.sh") and "--describe" not in args:
        raise RwError("invalid_input", f"{tool}: only --describe is allowed")
    if tool == "kafka-console-consumer.sh":
        if "--partition" not in args or "--topic" not in args:
            raise RwError("invalid_input", "kafka-console-consumer.sh needs --topic and --partition (no group)")
        if "--max-messages" not in args:
            raise RwError("invalid_input", f"kafka-console-consumer.sh needs --max-messages (at most {MAX_MESSAGES})")
        n = args[args.index("--max-messages") + 1]
        if not n.isdigit() or not 1 <= int(n) <= MAX_MESSAGES:
            raise RwError("invalid_input", f"--max-messages must be 1 to {MAX_MESSAGES}")
        if "--timeout-ms" not in args:
            args += ["--timeout-ms", DEFAULT_TIMEOUT_MS]
    return tool, args
