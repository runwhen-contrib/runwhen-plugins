---
name: slack-messages
description: Post threaded Slack replies, update the bot's own reply and add reactions using message objects in the run ledger.
runwhen:
  appliesTo:
    types: [slack]
---

Reply in the incoming message's channel and root thread timestamp. Keep replies concise. Use the
returned `slack/message` object ID for updates and reactions. Post a working status only after the
platform admits the actor and the standing write policy permits it; update that same object with
the final reply. Writes require normal RunWhen approval unless an admin explicitly permits them.

An ambiguous post may already exist in Slack. Do not blindly retry: reconcile the stable operation
UUID or ask a person to inspect the thread. The account-link task is for deterministic platform
admission only; never ask a model to create an identity link or handle its bearer URL.
