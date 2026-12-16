# 2.0.0

- Breaking: declare connector subject fields and explicit conversation v2 targets. Agent templates configure conversations explicitly.

# Changelog

## 1.1.0 (Unreleased)

- Pull-request messages use each message's revision, outcome and author. Keep one sticky report per author and one `RunWhen review` Check Run per author and revision; older reviews settle their own checks without overwriting the current report.
- A message without a revision updates only the sticky report. Closed PRs accept final results; locked PRs deliver through the Check Run. Static-check details are removed first when bounding an oversized report.
- Add harness-only `publish-review` and `reply-threads` tasks. Hidden markers reconcile retries; finding comment IDs are returned for the ledger and replies require RunWhen-owned finding threads.
- Event-started conversations post and update from their key and connection with empty state. Cached identities must agree with the key; saved revisions are not authoritative.
- Requires a universal runtime carrying the message outcome, revision and author SDK contract. Release waits for that SDK and runtime.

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
