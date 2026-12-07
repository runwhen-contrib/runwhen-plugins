# Changelog

## 0.1.1

- Use the agent package `writes_without_approval` policy. Only tasks listed here may skip approval when the connection policy is also `auto`; every other write asks for approval. Requires the December 2026 agent-version backend contract.
