---
name: notify-channel
description: Notify another Slack channel when investigation judgment warrants it. Requires approval.
runwhen:
  appliesTo:
    types: [slack]
---

Use `notify` when your judgment calls for posting outside the source conversation. The destination
and message require approval. Use `say` to answer in the source thread. Supply a stable operationId
on retries; ambiguous outcomes must be reconciled before another write. Reports are split into
bounded thread messages without discarding text. If the reconciliation bound is reached, inspect
Slack before retrying.
