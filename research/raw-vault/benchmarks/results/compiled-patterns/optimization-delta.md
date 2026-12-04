# Compiled-pattern optimization: before/after delta

Run date: 2026-11-30. Both benchmark runs used the same frozen workload and evaluator input SHA-256 values, the same 500 timed samples and 20 warm-ups, and passed all frozen correctness gates. The optimized run is saved beside this file. The comparison run is `../benchmark-results.json`.

| Workload / implementation | Before p50 (µs/batch) | After p50 (µs/batch) | Change | Before CPU (µs/correct fixture) | After CPU | Change |
|---|---:|---:|---:|---:|---:|---:|
| Rule inference — Raw Vault | 2,626.0 | 2,620.1 | −0.22% | 222.76 | 217.29 | −2.45% |
| Rule inference — Python reference | 246.9 | 248.3 | +0.55% | 20.50 | 20.85 | +1.68% |
| Conversation replay — Raw Vault | 6,267.4 | 4,506.9 | −28.09% | 313.59 | 224.71 | −28.34% |
| Conversation state — incremental Python reference | 1,271.1 | 998.9 | −21.42% | 63.40 | 50.20 | −20.81% |
| Condition checking — Raw Vault | 50.1 | 51.4 | +2.57% | 8.33 | 8.54 | +2.55% |
| Condition checking — Python reference | 24.5 | 25.6 | +4.27% | 4.08 | 4.23 | +3.75% |

The code change precompiles conversation grammar regular expressions, still routes classification through the existing Raw Vault speech-act operator, refreshes the cache when the mutable grammar changes, and precompiles a fixed conversation label matcher. All 54 tests passed; all benchmark fixtures matched the unchanged frozen oracle. The code change did not optimize common-sense rule-default preparation or generic condition interpretation.

## Interpretation

The replay speedup is useful but does not make Raw Vault faster than the conventional alternative. After optimization, incremental Python remains about 4.51× faster by p50 on the same synthetic transcript. Raw Vault rule inference remains about 10.55× slower than the specialized Python reference; condition checking remains about 2.01× slower. These finite-fixture measurements do not support an infrastructure-impact claim.

This before/after is a two-run microbenchmark on one sandbox host, not an interleaved A/B experiment. Results can be affected by host scheduling and thermal/runtime state. The small rule/condition differences should be treated as noise, not performance regressions or gains. The replay decrease is large but needs repetition on representative user-provided traces before generalizing. Energy and USD cost per result remain unmeasured because the host exposes neither a readable energy counter nor billing-rate telemetry.
