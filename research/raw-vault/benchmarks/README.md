# Local head-to-head benchmark

This suite measures three implemented Raw Vault paths against competent conventional Python alternatives on the same frozen inputs:

- **Rule-heavy inference:** the general `commonsense.evaluate_situation` rule interpreter versus a direct Python forward-chainer specialized for the declared 11-rule catalog and frozen cases.
- **Conversation state replay:** Raw Vault's replay of the prior transcript on each response versus an in-memory update-on-write state cache. Both paths share Raw Vault's parser and response dispatcher, and must return exactly the frozen replies and state.
- **Condition checking:** the generic nested `vault_execution.holds` evaluator versus a direct Python predicate specialized for the same nested condition and six scopes.

The Python alternatives are intentionally optimized for the frozen workloads; they are not general-purpose replacements. This is a useful baseline for the narrow claim “does the general Raw Vault path beat ordinary code on this task?”, not a general contest between programming languages or systems.

## Correctness before speed

`workloads.json` contains the fixed rule scenarios, condition scopes, expected statuses/facts/booleans, and a fixed 20-turn synthetic transcript. `state_replay_golden.json` freezes all 20 reply strings and the final derived state. The runner refuses to time any implementation that fails these oracles. The fixtures cover every currently declared common-sense default at least once, including a two-hop inference, explicit blockers, exact numeric capacity checks, and a unit mismatch. Repeated benchmark iterations reuse these fixtures and do not increase the correctness sample count.

The conversation transcript is controlled synthetic stress input, not real user traffic. It is chosen to exercise topic resets, statement accumulation, lenses, questions, and replay up to the current 40-turn history bound. It should not be read as a claim about real user dialogue distributions.

## Run it

From the repository root:

```bash
python3 scripts/benchmark_cli.py --iterations 500 --warmups 20
python3 -m unittest discover -s scripts -p 'test_*.py'
```

The command writes `benchmarks/results/benchmark-results.json` (including every per-call latency sample and environment details) and `benchmarks/results/benchmark-report.md`. The JSON records hashes of both frozen inputs and the exact measured implementation code, source revision/worktree state, correctness preflight, setup/cold-start samples, warm p50/p95 latency, CPU time per correct fixture result, Python allocation peak, and whole-process RSS high-water mark.

Cold-start measurements launch three fresh Python subprocesses per variant and include interpreter startup/imports, fixture/definition setup, and one first workload call. The child separately records setup after imports and first-call time. OS page-cache state is uncontrolled; only three subprocess samples are collected, so treat their p95 as descriptive. Steady-state latency is measured after warm-up and reports p50/p95 across individual complete-workload calls. CPU seconds per correct result are a compute-resource proxy, not dollars.

`tracemalloc` reports Python-tracked incremental peak allocation for one complete workload batch. It excludes native/shared allocations. Process peak RSS is reported once for the benchmark process, not attributed to each variant. These are separate metrics and should not be conflated.

## Limits that matter

This sandbox exposes no readable RAPL/powercap energy counter, so energy and joules per correct result are null/not measured. Do not substitute a CPU-time estimate. The sandbox also exposes no monetary billing rate, so USD per correct result is not measured. Re-run on telemetry-capable hardware to answer those questions. If energy readings are available, the runner only uses readable `energy_uj` counters under `/sys/class/powercap` or `/sys/devices/virtual/powercap`; the reported RAPL value is host/package telemetry and may include unrelated activity.

The available Native Vault v4 package is an interactive learned-device-binding system for a small family of arithmetic controllers. It does not implement equivalent general rule inference, nested condition checking, or conversation-state replay for these fixtures. Putting its numbers in the same table would compare different work. Keep Native Vault relationship acquisition under its own frozen evaluator; do not promote relationships into Raw Vault merely because the learning demo completed. No Raw-versus-Native head-to-head or infrastructure-impact claim is made here.

This benchmark is a single-host controlled microbenchmark. Even a win applies only to the measured code path, fixtures, runtime, and machine. It does not establish production-scale advantage, data-center energy savings, or infrastructure displacement. A loss is evidence against claiming a win on the tested workload; it is not evidence that every other workload loses.
