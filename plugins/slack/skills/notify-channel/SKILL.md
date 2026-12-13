---
name: notify-channel
description: Notify another Slack channel when investigation judgment warrants it. Requires approval.
runwhen:
  appliesTo:
    types: [slack]
---

Use `notify` when your judgment calls for posting outside the source conversation. The destination
and message require approval. Use `say` to answer in the source thread. Notify makes one post call,
with no thread, chunking or history reads, and refuses text over 40000 characters. It is not
idempotent. If the outcome is unclear, the message may have been posted; check the channel before
requesting a new approval. Do not automatically retry.
