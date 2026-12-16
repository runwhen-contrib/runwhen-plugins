---
name: nvidia-ufm-links
description: >-
  List the InfiniBand fabric's links (cables) from NVIDIA UFM: each link's two ports, the systems and
  ports at each end, the width it trained to and UFM's severity, optionally with the cable's part number,
  serial number and length, for the whole fabric or one switch or host, or only degraded links. Use for
  "what is this server cabled to", "which cables are degraded", or to find the other end of a bad port.
runwhen:
  appliesTo:
    types: [nvidia-ufm]
  tags: [nvidia-ufm, infiniband, link, cable, topology]
---

## When to use

- `list-links` with `system` (a GUID or name) answers "what is this switch or host cabled to": one link
  per cable, from an HCA port to a leaf port or from leaf to spine.
- `problemsOnly: true` keeps the links UFM rates above Info or that have no width (down).
- `includeCable: true` adds the cable or transceiver of each link, for a replacement ticket.

## What each task tells you

- `sourcePort` and `destinationPort` are UFM port names (`<node GUID>_<port number>`), usable with
  `nvidia-ufm:nvidia-ufm-ports/get-port`. `sourceNodeDescription` and `destinationNodeDescription` name the
  ends in words (`osl1-r07-gpu02 mlx5_3`, `osl1-r07-ibl01`); `sourceDname`/`destinationDname` are the port
  labels (`HCA-4/1`, `8`, `1/3/1`).
- `width` is what the link trained to (4x, or IB_4x on some versions); empty means the link is down.
  `severity` is UFM's worst severity for the link's ports.
- `bySeverity` and `byWidth` count the links; `total` and `omitted` say whether the list was cut.

## How to read the result

- A link at Warning or Critical with a normal width is usually a high BER on one of its ports; a link with
  no width is down right now (a flap in progress or a dead cable).
- A server's links should all end on the leaves its rails are planned for; one missing link is a rail
  that is down.

## What to try next

- `nvidia-ufm:nvidia-ufm-ports/get-port` on both ends of a degraded link for counters and BER.
- `nvidia-ufm:nvidia-ufm-events/list-alarms` for the alarms on the link's ports.
