---
name: slack-messages
description: Deterministic private account-link delivery for platform admission only.
runwhen:
  appliesTo:
    types: [slack]
---

The platform dispatches `send-account-link` only to the verified initiating actor's private DM,
before a model turn. Never ask a model to invent or handle its private link. Source-thread replies
use `say`, delivered through `slack:conversation-thread`. Judgment-based posting elsewhere uses
`slack:notify-channel/notify` with approval.
