# Raw Vault local benchmark report

Run: `2026-11-30T03:51:46.982276+00:00`  
Host: `Linux-6.18.38+-aarch64-with-glibc2.39`; Python `3.12.3`; machine `aarch64`; visible CPUs `6`.

## Scope and method

These are controlled microbenchmarks of the repository's actual Raw Vault code paths against conventional Python references on frozen fixtures. Rule and condition references are specialized for this finite fixture semantics; the conversation reference keeps derived state incrementally while sharing Raw Vault's parser and dispatcher. The 20-turn conversation is fixed synthetic stress input, not production user traffic. Timing repetition does not add new data or correctness cases.

All implementations passed correctness checks before timing against frozen rule/condition expected results and a frozen conversation reply/state oracle. A measured correct result means one fixture result checked by that preflight; repeated timed calls reuse those deterministic inputs.

## Measurements

Latency is per complete workload batch (all fixtures/turns listed for that workload), with p50/p95 across individual calls. CPU cost is process CPU time per preflight-correct fixture result. Memory is incremental peak Python allocation per workload call from `tracemalloc`; it excludes native/shared allocations and is not a per-variant process RSS measurement. Process peak RSS is reported once for the whole benchmark process below.

| Workload | Implementation | p50 batch (µs) | p95 batch (µs) | CPU (µs/correct result) | Python peak (bytes/batch) | Energy (J/correct result) |
|---|---|---:|---:|---:|---:|---:|
| rule-heavy inference | Raw Vault rule interpreter | 2625.999 | 2859.380 | 222.757 | 33677 | not measured |
| rule-heavy inference | Specialized Python rule reference | 246.945 | 257.119 | 20.502 | 9878 | not measured |

**Observed comparison — rule-heavy inference:** The Python reference was 10.63× faster by median batch latency on this fixture.

| conversation state replay | Raw Vault replay-per-turn | 6267.410 | 6363.165 | 313.594 | 16799 | not measured |
| conversation state replay | Incremental Python state cache | 1271.071 | 1313.992 | 63.399 | 11989 | not measured |

**Observed comparison — conversation state replay:** The Python reference was 4.93× faster by median batch latency on this fixture.

| condition checking | Raw Vault generic condition interpreter | 50.117 | 54.146 | 8.331 | 3046 | not measured |
| condition checking | Specialized Python boolean reference | 24.505 | 25.001 | 4.081 | 2022 | not measured |

**Observed comparison — condition checking:** The Python reference was 2.05× faster by median batch latency on this fixture.


## Fresh-process setup versus warmed calls

Each implementation was also launched in three fresh Python subprocesses and asked to load its workload inputs and execute the full batch once. Fresh-process latency includes interpreter startup and imports; setup time is measured inside the child after imports; first-call time follows setup. The operating-system page cache was not controlled and is generally warm after the first repetition. Do not treat the three-sample p95 as a stable tail-latency estimate.

| Workload | Implementation | Fresh process p50 / p95 (ms) | Setup after imports p50 (ms) | First call p50 (ms) |
|---|---|---:|---:|---:|
| rule-heavy inference | Raw Vault rule interpreter | 107.167 / 109.291 | 0.811 | 3.064 |
| rule-heavy inference | Specialized Python rule reference | 105.624 / 105.879 | 0.160 | 0.465 |
| conversation state replay | Raw Vault replay-per-turn | 116.810 / 124.073 | 4.895 | 6.698 |
| conversation state replay | Incremental Python state cache | 113.200 / 117.098 | 4.979 | 1.668 |
| condition checking | Raw Vault generic condition interpreter | 104.542 / 110.308 | 0.170 | 0.250 |
| condition checking | Specialized Python boolean reference | 105.316 / 110.102 | 0.154 | 0.196 |

## Limits and interpretation

- Energy: **unavailable: no readable RAPL/powercap energy counter is exposed to this sandbox**. No energy values are inferred or estimated.
- Monetary cost per correct result (USD): **not measured**; this sandbox exposes no billing rate or charge data. CPU microseconds per correct result are the measured compute-cost proxy.
- Whole-process peak RSS after the run: `22765568` bytes
- These are single-host microbenchmarks, not production-scale workloads. No inference about data-center power, infrastructure displacement, or scaling follows from these results.
- Native Vault v4 in the available package is an interactive learned-device-binding system. It does not expose equivalent rule-inference, generic nested-condition, or conversation-state-replay semantics for these fixtures. It is therefore not included as a numerically comparable implementation; doing so would compare different work. Its relationship-learning claims require a separate frozen evaluator.
- No Native Vault relationship is promoted into Raw Vault by this benchmark.

## Reproduction

Command: `python3 scripts/benchmark_cli.py --iterations 500 --warmups 20`  
Frozen input SHA-256 values: `{"commonsense.vault": "3a6b77069e359938a24e51d27416d6fd22e2178ba3b99b2828715fa986e16731", "conversation.vault": "10f7f78151313becf7750ddc5524fe0f72684dcd486a56a602000dde05a7e225", "state_replay_golden.json": "c495b46247c4a21aabdaa9edad8710480d55047ba556be185d563eb9c691658b", "workloads.json": "e7e62d35015d65d5db81632d697afe2f3e4f851d0fe25d1ff6232cc83585f965"}`  
Implementation SHA-256 values: `{"scripts/arithmetic.py": "16737e79fdb19aa02340ce017bc86dd7bea1d1efe25d5606b5cf2a03de63f7e7", "scripts/benchmark_cli.py": "6fa95ff261238310c83e3aa96243a247b7fe7568c2cd0f9d8a8e7d42dc9da52f", "scripts/benchmark_domain.py": "43c5786ace87f5ceec863fc7d06bbbb6fd23f3bd1f53f07f39573cbdd43503db", "scripts/commonsense.py": "b3c0fc59179624a4058da3f47c0f28c2ab2f58bb295fcd2d771c4f9256211523", "scripts/conversation.py": "8071ad8c63861cd3e9273e2cff639a064743015972bcd29bea0b366cbf2d16da", "scripts/reasoning_links.py": "ef083341888ed591859890650f98b1e744c9ebe5ad8fe5bdc7b6a8a006c9d58d", "scripts/vault_execution.py": "08ef3fc2504491bfcecdcc4ad5af3b5c8ae840f06d0eed99576dcaa767f87f9f", "scripts/vault_language.py": "55c37bc6c1908b7ea8923f0f624995858282537a00541a50215103c2bba9a58a"}`  
Source revision: `535c5708d99e338137b77537280a7060ad55433a`; worktree dirty at run: `True`.

Raw per-call latency samples and full machine metadata are in the adjacent JSON results file.
