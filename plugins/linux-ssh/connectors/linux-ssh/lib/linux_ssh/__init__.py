"""linux-ssh: Linux hosts over SSH (GPU servers, BlueField DPUs).

This package is copied verbatim into every folder of the plugin that has scripts
(connectors/linux-ssh, discovery/linux-ssh, skills/linux-ssh-*); the connector's copy is the one
to edit (the plugin's unit tests fail when a copy drifts). Modules:

    sshexec    the standalone program that runs ssh from the materialized credential
    ssh        the static argv for it, running one remote command, error classification
    util       durations, numbers, text bounds, settings
    check      the connector's permission check
    discovery  the host inventory as an rw.discovery.v1 sync
    gpu        nvidia-smi, DCGM and kernel Xid events
    ovs        Open vSwitch (OVS-DOCA) configuration, interfaces and datapath flows
    ib         InfiniBand ports (ibstat) and their counters (perfquery)
    explore    the allow-listed read-only command runner
"""
