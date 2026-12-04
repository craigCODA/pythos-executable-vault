# Capability noun map

| Noun | Route | UI | Contract | Adapter | Domain | Definitions | Alias (if any) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Conversation | N/A (local CLI) | `scripts/conversation_cli.py` | `Turn`, `Memory`, and `Reply` in `scripts/conversation.py` | `scripts/conversation_store.py` (SQLite); no network adapter | `scripts/conversation.py`, reusing `vault_language`, `arithmetic`, and `vault_execution` | `conversation.vault` | `native_conversation.py` is the earlier binding-evidence prototype, not the interactive UI |
| Benchmark | N/A (local CLI) | N/A | `raw-vault-benchmark-results/1` JSON and Markdown report | `scripts/benchmark_cli.py` (timing, process, optional energy telemetry) | `scripts/benchmark_domain.py` (workloads and Python references) | `benchmarks/workloads.json`, `benchmarks/state_replay_golden.json` | |

The project is a Python CLI, not a web service. Route and browser UI hops are N/A. The SQL schema is owned by the Conversation store adapter; domain types do not perform I/O. Local chat data is ignored by Git. The system is deterministic and has no language-model, service, or network dependency. The benchmark is also offline; energy is reported only when host counters are exposed.
