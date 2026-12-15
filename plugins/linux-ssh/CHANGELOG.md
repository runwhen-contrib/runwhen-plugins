# Changelog

## 0.1.0

- New plugin for Linux hosts reached over SSH with the OpenSSH client, built for GPU servers and NVIDIA
  BlueField-3 DPUs. Read-only: no task changes a host.
- Connector `linux-ssh`: credential type `linux-ssh/ssh-login` (`SSH_HOSTS`, `SSH_USER`, `SSH_AUTH_METHOD`,
  `SSH_SECRET`, `SSH_KNOWN_HOSTS`, `SSH_SUDO`); auth methods `password` (key `password`) and `private-key`
  (key `privateKey`, unencrypted), both with the inputs `hosts` (`[name=]host[:port]`, one or more), `port`,
  `username`, `knownHosts` and `sudo`. Host keys are pinned with knownHosts or accepted unverified (the check
  reports each fingerprint). Permissions are programs, optionally as root (`{command: ovs-vsctl, root: true}`);
  `check` logs in to every host and probes `command -v` and `sudo -n -l`, granted / partial (per host) /
  denied.
- Discovery: `host` resources under the connection, named by their name in the connection, with the hostname,
  distribution, kernel, architecture, role (gpu-server, dpu, server) and GPU count, every 30 minutes.
- Read-only skills: `linux-ssh-gpu` (list-gpus, list-xid-events, check-dcgm-health, run-dcgm-diag),
  `linux-ssh-ovs` (get-ovs-config, list-ovs-interfaces, count-datapath-flows), `linux-ssh-infiniband`
  (list-ib-ports, get-ib-port-counters) and the explore task `linux-ssh-explore/run-command`.
- Required programs: id, uname, nvidia-smi, dcgmi, ibstat; as root: dmesg, journalctl, ovs-vsctl, ovs-appctl,
  perfquery.
- Needs a runtime with the OpenSSH client (`ssh`); `universal@1` 1.1.4 has none (see README, "Runtime").
