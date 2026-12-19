# Changelog

## 0.2.0

- Breaking: credential references come from a Kubernetes Secret or the RunWhen store (`accepts: [k8s-secret,
  runwhen-store]`); Vault and file references are no longer accepted. papi binds each plugin field to its own
  reference, so a tag cut before this change fails the SDK that per-field references need.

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
  (list-ib-ports, get-ib-port-counters, get-ib-port-phy, run-ibdiagnet) and the explore task
  `linux-ssh-explore/run-command`.
- `get-ib-port-phy` reads each InfiniBand port's PHY with `mlxlink -c -m [-e]`: effective and raw BER, FEC, symbol
  errors, link down and error recovery counters, the cable module's per-lane RX power, and the eye; settings
  `maxEffectiveBer`, `maxRawBer`, `minRxPowerDbm`.
- `run-ibdiagnet` (opt-in: setting `fabricSweep`, off by default) sweeps the fabric with ibdiagnet, its report
  written to a private `mktemp -d` directory on the host that is removed afterwards; never `--pc`. Settings
  `ibdiagnetTimeout` and `maxItems`; the counter thresholds are passed as `-P`.
- Required programs: id, uname, nvidia-smi, dcgmi, ibstat, mktemp, rm; as root: dmesg, journalctl, ovs-vsctl,
  ovs-appctl, perfquery, mlxlink, ibdiagnet.
- Needs a runtime with the OpenSSH client (`ssh`); `universal@1` 1.1.4 has none (see README, "Runtime").
