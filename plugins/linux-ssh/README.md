# Linux hosts over SSH

Connects RunWhen to Linux hosts over SSH with the OpenSSH client: agents read GPU health (nvidia-smi, DCGM,
kernel Xid events), Open vSwitch on NVIDIA BlueField DPUs (OVS-DOCA offload, bridges, MTUs, datapath flows) and
InfiniBand ports (state, rate, error counters), and can run allow-listed read-only commands. Nothing in this
plugin changes a host.

## Connect

1. Create a service account on every host (e.g. `svc-runwhen`) that can log in with a password or a key without
   a passphrase. It runs nvidia-smi, dcgmi, ibstat, uname, cat, mktemp and rm as itself, and dmesg, journalctl,
   ovs-vsctl, ovs-appctl, perfquery, mlxlink and ibdiagnet as root: log in as root, or give the account a NOPASSWD sudoers entry for those
   programs and turn on the connection's `sudo` input.
2. Store the secret under one key: `password` (method `password`) or `privateKey` (method `private-key`, the
   private key file) in a Kubernetes Secret, a Vault path or a file.
3. Create a connection with the inputs:
   - `hosts`: one or more `[name=]host[:port]` entries, separated by commas or spaces
     (`osl1-r07-gpu01=10.128.150.160, osl1-r07-gpu01-bf3=10.128.212.9`). `name` becomes the host's resource
     name; without it the entry as written is the name. One connection is one account on any number of hosts.
   - `port` (default 22), `username`.
   - `knownHosts` (optional, recommended): the hosts' keys as known_hosts lines (`ssh-keyscan -p 22 <host>`).
     With them a host whose key changed is refused. Without them every connection accepts the key the host
     presents, and the check reports each host's fingerprint (`hosts[].hostKey`) so you can pin it.
   - `sudo` (default false).
4. The check logs in to every host and reports each program rule granted, partial (some hosts; `scope` names
   them) or denied.

Not in 0.1.0: encrypted private keys, SSH certificates and agents, jump hosts, per-host accounts.

## What it adds

| Kind | Name | What |
|---|---|---|
| connector | `linux-ssh` | Account + password or private key for a list of hosts; `check` probes `id`, `command -v` and `sudo -n -l` on every host. Permission rules are programs: `{command: nvidia-smi}`, `{command: ovs-vsctl, root: true}` |
| discovery | `linux-ssh` | One `host` resource per host, named by its name in the connection: hostname, OS, kernel, architecture, role (`gpu-server`, `dpu`, `server`) and GPU count |
| skill | `linux-ssh-gpu` | `list-gpus` (nvidia-smi: identity, temperature, power, memory, ECC, PCIe link, remapped rows, lost GPUs), `list-xid-events` (NVRM Xid events mapped to GPUs, from dmesg or journalctl), `check-dcgm-health` (dcgmi discovery + health -c), `run-dcgm-diag` (dcgmi diag -r 1) |
| skill | `linux-ssh-ovs` | `get-ovs-config` (hw-offload, doca-init, bridges), `list-ovs-interfaces` (MTU, mtu_request, link state, drops), `count-datapath-flows` (offloaded vs software) |
| skill | `linux-ssh-infiniband` | `list-ib-ports` (ibstat), `get-ib-port-counters` (perfquery error counters against thresholds), `get-ib-port-phy` (mlxlink: BER, FEC, cable module, eye), `run-ibdiagnet` (opt-in fabric sweep; see below) |
| skill | `linux-ssh-explore` | `run-command`: one allow-listed read-only command (explore task) |

Skills apply to a discovered host, and to the connection itself when it has exactly one host.

`run-ibdiagnet` runs only when a workspace admin turns on the infiniband skill's `fabricSweep` setting: ibdiagnet
queries every switch and HCA of the fabric from the host, and writes its report files on the host, in a directory
the task creates with `mktemp -d /tmp/runwhen-ibdiagnet.XXXXXXXXXX` and removes with `rm -rf` when it is done.
It never runs `--pc` (which clears every port's counters).

## Runtime

Tasks run `ssh` (OpenSSH 8.4 or newer, for `SSH_ASKPASS_REQUIRE`). The `universal@1` runtime 1.1.4 does not
ship an SSH client, so until a runtime with `openssh-client` is released the tasks fail with `dependency`
("the OpenSSH client (ssh) is not installed in this runtime"). The change it needs is in
`runtimes/universal/Dockerfile`: add `openssh-client` to the `apt-get install` of git and tzdata, list `ssh` in
`runtime.yaml` `tools`, check `ssh -V` in `smoke.sh`, and release it as a minor version (a new tool).

## How a task reaches a host

Every task runs `sh -c 'exec python3 -I "$LINUX_SSH_EXEC" "$@"' linux-ssh <op> <host name> <user|root> <connect
seconds> <remote command>`: the path of `lib/linux_ssh/sshexec.py` is in the call's environment, and the argv
holds no address, port, user, key or password. sshexec reads those from the credential's environment, writes a
password askpass helper or the key to a private temporary directory, runs `ssh -F /dev/null` with
`StrictHostKeyChecking=yes` (knownHosts) or `accept-new` into a throwaway file, and passes ssh's output and
exit status back. Remote commands are fixed in code (or, for `run-command`, checked against an allow-list) and
every word is quoted for the remote shell.

## Develop

```
python -m pytest plugins/linux-ssh/tests/unit -q
rwtask validate plugins/linux-ssh
rwtask test connector-linux-ssh --plugin-dir plugins/linux-ssh     # also discovery-linux-ssh, linux-ssh-gpu, linux-ssh-ovs, linux-ssh-infiniband, linux-ssh-explore
```

`rwtask test` records and replays only the CLI tools it shims (kubectl, curl, psql, ...), and ssh is not one of
them, so sshexec.py speaks the SDK's fixture protocol itself (see its docstring): a fixture's `calls` are
sshexec's own invocations, `argv: [linux-ssh, run, <host name>, user|root, <seconds>, <remote command>]`, with
what the host printed. Replay needs no SSH client and no credential.

Fixtures named `sut-*` were recorded against rw-sut topology 215 (nordlys-ai-factory: HGX B200 GPU servers and
BlueField-3 DPUs over SSH), each in the scenario its header names; the others are hand-written from the vendors'
documentation, which each file's header says.

## Not yet verified against a live system

- The runtime: no released runtime has `ssh` yet (see Runtime); every live run so far used a workstation's
  OpenSSH 10.
- Key authentication, sudo (`sudo -n -l` verdicts and `sudo -n --` in front of root commands), `dmesg` refused
  by `dmesg_restrict`, and perfquery refused without root: hand-written fixtures only (the test system logs in
  as root and does not model sudo).
- Real BlueField output: `uname -m` (aarch64), `/etc/os-release`, `ovs-vsctl list Interface` with every OVS-DOCA
  column, flow counts above a few hundred, `ovs-appctl dpctl/show` on OVS-DOCA.
- nvidia-smi fields the test system leaves `[N/A]` (PCIe link generation and width, corrected and aggregate ECC),
  `dmesg --time-format=iso` timestamps, `journalctl -k`, DCGM 4's table layouts, and `dcgmi health -c` with no
  health watches set.
- Pinned host keys against a real host, IPv6 hosts, and hosts that need a jump host.
- mlxlink and ibdiagnet against real hardware (MFT and ibdiagnet versions differ in wording and sections), and
  `run-ibdiagnet` end to end: the test system does not run mktemp or rm, so its fixtures record the ibdiagnet
  call and hand-write the calls around it.
