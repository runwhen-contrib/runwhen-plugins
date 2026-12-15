---
name: linux-ssh-explore
description: >-
  Run one allow-listed, read-only command on a Linux host over SSH and read its output: host
  facts, /proc, /sys and /var/log files, dmesg and journalctl, systemctl status, ps, ip, ss,
  ethtool, nvidia-smi and dcgmi queries, InfiniBand diagnostics and Open vSwitch show/list/dump
  commands. Use when no other linux-ssh skill fits the question, or to explore a host before a
  specific skill exists. Never writes, follows, resets counters or reads secrets.
runwhen:
  appliesTo:
    types: [linux-ssh/host, linux-ssh]
  tags: [explore, cli, linux, linux-ssh]
---

## When to use

- The question needs a command the other skills do not run: `ip -d link show pf1vf0`,
  `ethtool -S p0`, `systemctl status openvswitch-switch`, `journalctl -u nvidia-fabricmanager --since -2h`,
  `cat /proc/meminfo`, `nvidia-smi -q -i 1`, `ovs-ofctl dump-flows sf-internal`, `ps -eo pid,user,args`.
- Exploring what a host holds before writing a specific skill.

Run it on a host resource, or on the connection when it has exactly one host.

## What it tells you

- `stdout` (cut to `maxOutputLines` / `maxOutputBytes`; `truncated` says so), the end of
  `stderr`, the `exitCode`, and `command` as it was sent. A non-zero exit is also reported as a
  task error with the command's message (`dependency` when the program is not installed,
  `permission_denied` when it needs root or sudo refused it).
- `asRoot: true` runs it as root: with `sudo -n` when the connection's sudo input is on (the
  sudoers entry must allow that program), as is when the account is root. dmesg, journalctl,
  ovs-vsctl, ovs-appctl and perfquery usually need it.

## What is allowed

One program from the allow-list, with its read-only flags: uname, hostname, uptime, id, whoami,
date, nproc, free, df, lsblk, lscpu, lspci, lsmod, lsb_release, bfver, dmidecode, ss, sysctl
(names, never `name=value`), cat, head, tail (no -f), wc, stat, ls, dmesg (no -c/-C/-w),
journalctl (no -f; `--no-pager` and a line cap are added), systemctl (status, is-active,
is-enabled, is-failed, list-units, list-unit-files, list-timers, list-sockets,
list-dependencies), timedatectl, chronyc, ip (show/list forms of link, addr, route, neigh, rule),
ethtool (queries), ps (never BSD `e`), nvidia-smi (queries, topo -m, nvlink status; no -l, -r,
-pm, -pl, -e, -c, mig), dcgmi (discovery, health -c, diag -r 1, group/fieldgroup -l, nvlink,
topo), ibstat, ibstatus, ibv_devinfo, ibv_devices, ibdev2netdev, iblinkinfo, perfquery (no
reset), mlxlink (show flags only: -c, -m, -e, --show_*; never --pc, -a, --speeds, --fec), ovs-vsctl (show, list-br, list-ports, list-ifaces, get, list, find, ...), ovs-ofctl
(show and dump-* commands), ovs-appctl (dpctl/dpif/coverage/memory/upcall/bond/lacp/fdb ...
show commands, ofproto/trace), ovs-dpctl (show, dump-dps, dump-flows).

Refused: a second command, pipes, redirection, `$`, backquotes, globbing, `--`, sudo/su/env/
printenv and shells, any write or follow flag, files outside /proc, /sys, /var/log and a few /etc
files (os-release, hosts, resolv.conf, mlnx-release, sysctl.d, modprobe.d, mellanox/), and any
path that can hold a secret (shadow, sudoers, SSH keys, *.pem, *.key, /proc/<pid>/environ or
cmdline, /root, /home). ibdiagnet is refused too: it writes report files and sweeps the whole fabric
(`linux-ssh:linux-ssh-infiniband/run-ibdiagnet` does that, when allowed). A refused command fails
with `invalid_input` saying why.

## What to try next

- Prefer `linux-ssh:linux-ssh-gpu`, `linux-ssh:linux-ssh-ovs` and `linux-ssh:linux-ssh-infiniband`
  when they fit: their outputs are parsed and typed.
