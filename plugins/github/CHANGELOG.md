# Changelog

## Unreleased

- Post and update pull-request conversations from the subject key and connection when event-started conversations have empty state. Cached identities must agree with the key; writes remain fenced to the observed pull-request head.

## 1.0.0

- Conversation operations list their tasks explicitly; credential types come from each task, with no default or fallback binding.

- Breaking: conversation open, post and update require the harness operationStartedAt timestamp. GitHub reconciliation continues to use its provider markers.

- Add a pull-request conversation with reconciled sticky review comments and revision-fenced Check Runs.
- Agent templates use `say`; conversation write tasks are hidden from agent tools.
- Breaking: move github-comments post-comment, reply-review-comment, update-comment, working-status, create-check-run, update-check-run and check-status under conversations/pull-request. Existing task references must be replaced; the source PR conversation is handled by the harness.
- Breaking: PR event subject keys are now `owner/repo#number`, shared by conversation opens and replies. Event payloads also provide owner and repo.
- Permission increase: conversations require pull_requests:write and checks:write; review before enabling.

## 0.1.1

- Remove retired agent-template write declarations so the plugin validates with the current SDK.
- Task permissions and approval-policy behavior are unchanged.
