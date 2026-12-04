#!/usr/bin/env python3
"""Run frozen Raw Vault vs conventional-reference microbenchmarks.

Run from the repository root:
    python3 scripts/benchmark_cli.py --iterations 500 --warmups 20
"""
from __future__ import annotations

import argparse
from datetime import datetime
import gc
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import time
import tracemalloc
from typing import Callable

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from benchmark_domain import (  # noqa: E402
    _list,
    _tuple,
    incremental_conversation_workload,
    python_condition_workload,
    python_rule_workload,
    raw_condition_workload,
    raw_replay_workload,
    raw_rule_workload,
)
from commonsense import DEFAULT_RULES, load_rules  # noqa: E402
from conversation import ConversationEngine  # noqa: E402

WORKLOADS_PATH = ROOT / "benchmarks" / "workloads.json"
GOLDEN_PATH = ROOT / "benchmarks" / "state_replay_golden.json"
RULES_PATH = ROOT / "commonsense.vault"
CONVERSATION_PATH = ROOT / "conversation.vault"


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _percentile(values: list[int], percentile: float) -> int:
    ordered = sorted(values)
    rank = max(1, math.ceil(percentile * len(ordered)))
    return ordered[rank - 1]


def _energy_files() -> list[Path]:
    found = []
    for base in (Path("/sys/class/powercap"), Path("/sys/devices/virtual/powercap")):
        if not base.is_dir():
            continue
        for pattern in ("intel-rapl:*/energy_uj", "amd-rapl:*/energy_uj", "*rapl*/energy_uj"):
            found.extend(base.glob(pattern))
    unique = sorted(set(path for path in found if path.is_file()))
    return [path for path in unique if path.parent.name.count(":") <= 1]


def _energy_snapshot(files: list[Path]) -> list[tuple[int, int]] | None:
    if not files:
        return None
    try:
        snapshot = []
        for path in files:
            energy = int(path.read_text(encoding="ascii").strip())
            max_path = path.parent / "max_energy_range_uj"
            maximum = int(max_path.read_text(encoding="ascii").strip()) if max_path.exists() else 0
            snapshot.append((energy, maximum))
        return snapshot
    except (OSError, ValueError):
        return None


def _energy_delta_joules(before: list[tuple[int, int]] | None,
                          after: list[tuple[int, int]] | None) -> float | None:
    if before is None or after is None or len(before) != len(after):
        return None
    total_uj = 0
    for (start, maximum), (end, _) in zip(before, after):
        if end >= start:
            total_uj += end - start
        elif maximum:
            total_uj += maximum - start + end
        else:
            return None
    return total_uj / 1_000_000


def _peak_rss_bytes() -> int | None:
    try:
        import resource
        value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        # Linux reports KiB; macOS reports bytes.
        return int(value * 1024 if sys.platform.startswith("linux") else value)
    except (ImportError, OSError, ValueError):
        return None


def _memory_peak(function: Callable[[], object]) -> int:
    gc.collect()
    tracemalloc.start()
    baseline, _ = tracemalloc.get_traced_memory()
    tracemalloc.reset_peak()
    value = function()
    _, peak = tracemalloc.get_traced_memory()
    del value
    tracemalloc.stop()
    return max(0, peak - baseline)


def _measure(function: Callable[[], object], outcomes_per_call: int,
             iterations: int, warmups: int, energy_files: list[Path]) -> dict:
    for _ in range(warmups):
        function()
    gc.collect()

    latency_samples_ns = []
    for _ in range(iterations):
        start = time.perf_counter_ns()
        function()
        latency_samples_ns.append(time.perf_counter_ns() - start)

    cpu_start = time.process_time_ns()
    for _ in range(iterations):
        function()
    cpu_ns = time.process_time_ns() - cpu_start

    energy_calls = max(iterations, 500)
    energy_before = _energy_snapshot(energy_files)
    for _ in range(energy_calls):
        function()
    energy_after = _energy_snapshot(energy_files)
    energy_j = _energy_delta_joules(energy_before, energy_after)

    memory_peak = _memory_peak(function)
    correct_outputs = iterations * outcomes_per_call
    return {
        "iterations": iterations,
        "outcomes_per_call": outcomes_per_call,
        "latency_samples_ns": latency_samples_ns,
        "latency_p50_us": statistics.median(latency_samples_ns) / 1000,
        "latency_p95_us": _percentile(latency_samples_ns, 0.95) / 1000,
        "latency_mean_us": statistics.fmean(latency_samples_ns) / 1000,
        "throughput_correct_results_per_second_at_p50": (
            outcomes_per_call * 1_000_000_000 / statistics.median(latency_samples_ns)
        ),
        "cpu_seconds_measured": cpu_ns / 1_000_000_000,
        "cpu_microseconds_per_correct_result": cpu_ns / correct_outputs / 1000,
        "cpu_correct_results_measured": correct_outputs,
        "energy_calls": energy_calls,
        "energy_joules_measured": energy_j,
        "energy_joules_per_correct_result": (
            energy_j / (energy_calls * outcomes_per_call) if energy_j is not None else None
        ),
        "python_peak_incremental_bytes_per_call": memory_peak,
    }


def _git_state() -> dict:
    try:
        commit = subprocess.run(
            ["git", "-C", str(ROOT), "rev-parse", "HEAD"],
            check=True, capture_output=True, text=True,
        ).stdout.strip()
        status = subprocess.run(
            ["git", "-C", str(ROOT), "status", "--short"],
            check=True, capture_output=True, text=True,
        ).stdout.strip()
        return {"commit": commit, "worktree_dirty": bool(status), "status_short": status}
    except (OSError, subprocess.CalledProcessError):
        return {"commit": None, "worktree_dirty": None, "status_short": None}


def _cold_probe(workload_id: str, implementation_id: str) -> dict:
    """One fresh-process setup and first workload call; disk-cache state is uncontrolled."""
    setup_start = time.perf_counter_ns()
    workloads = _read_json(WORKLOADS_PATH)
    if workload_id == "rules":
        scenarios = workloads["rule_scenarios"]
        if implementation_id == "raw":
            rules = load_rules(DEFAULT_RULES)
            function = lambda: raw_rule_workload(rules, scenarios)
        elif implementation_id == "python":
            function = lambda: python_rule_workload(scenarios)
        else:
            raise ValueError("unknown rule implementation")
    elif workload_id == "conditions":
        cases = workloads["condition_cases"]
        if implementation_id == "raw":
            function = lambda: raw_condition_workload(workloads["condition"], cases)
        elif implementation_id == "python":
            function = lambda: python_condition_workload(cases)
        else:
            raise ValueError("unknown condition implementation")
    elif workload_id == "state":
        prompts = workloads["conversation_prompts"]
        engine = ConversationEngine(_read_json(CONVERSATION_PATH))
        if implementation_id == "raw":
            function = lambda: raw_replay_workload(engine, prompts)
        elif implementation_id == "incremental":
            function = lambda: incremental_conversation_workload(engine, prompts)
        else:
            raise ValueError("unknown state implementation")
    else:
        raise ValueError("unknown cold-probe workload")
    setup_ns = time.perf_counter_ns() - setup_start
    call_start = time.perf_counter_ns()
    result = function()
    call_ns = time.perf_counter_ns() - call_start
    digest = hashlib.sha256(repr(result).encode("utf-8")).hexdigest()
    return {"setup_ns_after_imports": setup_ns, "first_call_ns": call_ns, "output_sha256": digest}


def _measure_cold_process(workload_id: str, implementation_id: str,
                          repetitions: int = 3) -> dict:
    process_samples = []
    setup_samples = []
    first_call_samples = []
    output_hashes = set()
    for _ in range(repetitions):
        command = [sys.executable, str(Path(__file__).resolve()), "--cold-probe", workload_id, implementation_id]
        start = time.perf_counter_ns()
        child = subprocess.run(command, cwd=ROOT, check=True, capture_output=True, text=True)
        process_samples.append(time.perf_counter_ns() - start)
        measurement = json.loads(child.stdout)
        setup_samples.append(measurement["setup_ns_after_imports"])
        first_call_samples.append(measurement["first_call_ns"])
        output_hashes.add(measurement["output_sha256"])
    if len(output_hashes) != 1:
        raise AssertionError(f"Fresh-process output was not deterministic: {workload_id}/{implementation_id}")
    return {
        "repetitions": repetitions,
        "fresh_process_latency_samples_ns": process_samples,
        "fresh_process_p50_ms": statistics.median(process_samples) / 1_000_000,
        "fresh_process_p95_ms": _percentile(process_samples, 0.95) / 1_000_000,
        "setup_after_imports_p50_ms": statistics.median(setup_samples) / 1_000_000,
        "first_call_after_setup_p50_ms": statistics.median(first_call_samples) / 1_000_000,
        "first_call_output_sha256": next(iter(output_hashes)),
        "note": "Fresh Python process; includes interpreter/import/startup. OS page-cache state is uncontrolled and usually warm after the first repetition.",
    }


def _prepare() -> tuple[dict, dict, dict, dict, dict]:
    workloads = _read_json(WORKLOADS_PATH)
    golden = _read_json(GOLDEN_PATH)
    rules = load_rules(DEFAULT_RULES)
    conversation = ConversationEngine(_read_json(CONVERSATION_PATH))

    rule_cases = workloads["rule_scenarios"]
    condition_cases = workloads["condition_cases"]
    prompts = workloads["conversation_prompts"]

    raw_rules = raw_rule_workload(rules, rule_cases)
    py_rules = python_rule_workload(rule_cases)
    expected_rules = [
        {
            "id": case["id"],
            "status": case["status"],
            "expected_facts": {_tuple(fact) for fact in case["expected_facts"]},
        }
        for case in rule_cases
    ]
    for case, raw, baseline, expected in zip(rule_cases, raw_rules, py_rules, expected_rules):
        expected_result = {"status": expected["status"], "expected_facts": expected["expected_facts"]}
        for label, result in (("Raw Vault", raw), ("Python reference", baseline)):
            normalized = {
                "status": result["status"],
                "expected_facts": {_tuple(fact) for fact in result["expected_facts"]},
            }
            if normalized != expected_result:
                raise AssertionError(f"Rule oracle failure for {case['id']} ({label}): {result} != {expected_result}")

    raw_conditions = raw_condition_workload(workloads["condition"], condition_cases)
    py_conditions = python_condition_workload(condition_cases)
    expected_conditions = tuple(case["expected"] for case in condition_cases)
    if raw_conditions != expected_conditions:
        raise AssertionError(f"Raw Vault condition oracle failure: {raw_conditions} != {expected_conditions}")
    if py_conditions != expected_conditions:
        raise AssertionError(f"Python condition oracle failure: {py_conditions} != {expected_conditions}")

    raw_state = raw_replay_workload(conversation, prompts)
    incremental_state = incremental_conversation_workload(conversation, prompts)
    expected_state = (tuple(golden["replies"]), _tuple(golden["state"]))
    if raw_state != expected_state:
        raise AssertionError("Raw Vault replay output differs from the frozen reply/state oracle.")
    if incremental_state != expected_state:
        raise AssertionError("Incremental reference differs from the frozen reply/state oracle.")

    cases = {
        "rule-heavy inference": {
            "outcomes_per_call": len(rule_cases),
            "correct_fixture_results": len(rule_cases),
            "implementations": [
                ("Raw Vault rule interpreter", lambda: raw_rule_workload(rules, rule_cases)),
                ("Specialized Python rule reference", lambda: python_rule_workload(rule_cases)),
            ],
        },
        "conversation state replay": {
            "outcomes_per_call": len(prompts),
            "correct_fixture_results": len(prompts),
            "implementations": [
                ("Raw Vault replay-per-turn", lambda: raw_replay_workload(conversation, prompts)),
                ("Incremental Python state cache", lambda: incremental_conversation_workload(conversation, prompts)),
            ],
        },
        "condition checking": {
            "outcomes_per_call": len(condition_cases),
            "correct_fixture_results": len(condition_cases),
            "implementations": [
                ("Raw Vault generic condition interpreter", lambda: raw_condition_workload(workloads["condition"], condition_cases)),
                ("Specialized Python boolean reference", lambda: python_condition_workload(condition_cases)),
            ],
        },
    }
    preflight = {
        "rule_scenarios_checked": len(rule_cases),
        "condition_cases_checked": len(condition_cases),
        "conversation_turns_checked": len(prompts),
        "all_implementations_match_frozen_oracles": True,
    }
    return workloads, golden, cases, preflight, {"rules": rules, "conversation": conversation}


def _write_report(results: dict) -> str:
    lines = [
        "# Raw Vault local benchmark report",
        "",
        f"Run: `{results['run']['started_at']}`  ",
        f"Host: `{results['environment']['platform']}`; Python `{results['environment']['python']}`; "
        f"machine `{results['environment']['machine']}`; visible CPUs `{results['environment']['cpu_count']}`.",
        "",
        "## Scope and method",
        "",
        "These are controlled microbenchmarks of the repository's actual Raw Vault code paths against conventional Python references on frozen fixtures. Rule and condition references are specialized for this finite fixture semantics; the conversation reference keeps derived state incrementally while sharing Raw Vault's parser and dispatcher. The 20-turn conversation is fixed synthetic stress input, not production user traffic. Timing repetition does not add new data or correctness cases.",
        "",
        "All implementations passed correctness checks before timing against frozen rule/condition expected results and a frozen conversation reply/state oracle. A measured correct result means one fixture result checked by that preflight; repeated timed calls reuse those deterministic inputs.",
        "",
        "## Measurements",
        "",
        "Latency is per complete workload batch (all fixtures/turns listed for that workload), with p50/p95 across individual calls. CPU cost is process CPU time per preflight-correct fixture result. Memory is incremental peak Python allocation per workload call from `tracemalloc`; it excludes native/shared allocations and is not a per-variant process RSS measurement. Process peak RSS is reported once for the whole benchmark process below.",
        "",
        "| Workload | Implementation | p50 batch (µs) | p95 batch (µs) | CPU (µs/correct result) | Python peak (bytes/batch) | Energy (J/correct result) |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    for workload, row in results["workloads"].items():
        for impl, metrics in row["implementations"].items():
            energy = metrics["energy_joules_per_correct_result"]
            energy_text = "not measured" if energy is None else f"{energy:.9g}"
            lines.append(
                f"| {workload} | {impl} | {metrics['latency_p50_us']:.3f} | "
                f"{metrics['latency_p95_us']:.3f} | {metrics['cpu_microseconds_per_correct_result']:.3f} | "
                f"{metrics['python_peak_incremental_bytes_per_call']} | {energy_text} |"
            )
        raw = next(value for key, value in row["implementations"].items() if key.startswith("Raw Vault"))
        reference = next(value for key, value in row["implementations"].items() if not key.startswith("Raw Vault"))
        ratio = reference["latency_p50_us"] / raw["latency_p50_us"] if raw["latency_p50_us"] else None
        if ratio is None:
            outcome = "not classifiable"
        elif ratio > 1.05:
            outcome = f"Raw Vault was {ratio:.2f}× faster by median batch latency on this fixture."
        elif ratio < 0.95:
            outcome = f"The Python reference was {1 / ratio:.2f}× faster by median batch latency on this fixture."
        else:
            outcome = "Median batch latency was within 5%; no clear winner on this run."
        lines.extend(["", f"**Observed comparison — {workload}:** {outcome}", ""])

    lines.extend([
        "",
        "## Fresh-process setup versus warmed calls",
        "",
        "Each implementation was also launched in three fresh Python subprocesses and asked to load its workload inputs and execute the full batch once. Fresh-process latency includes interpreter startup and imports; setup time is measured inside the child after imports; first-call time follows setup. The operating-system page cache was not controlled and is generally warm after the first repetition. Do not treat the three-sample p95 as a stable tail-latency estimate.",
        "",
        "| Workload | Implementation | Fresh process p50 / p95 (ms) | Setup after imports p50 (ms) | First call p50 (ms) |",
        "|---|---|---:|---:|---:|",
    ])
    for workload, row in results["workloads"].items():
        for implementation, metrics in row["implementations"].items():
            cold = metrics["cold_start"]
            lines.append(
                f"| {workload} | {implementation} | {cold['fresh_process_p50_ms']:.3f} / "
                f"{cold['fresh_process_p95_ms']:.3f} | {cold['setup_after_imports_p50_ms']:.3f} | "
                f"{cold['first_call_after_setup_p50_ms']:.3f} |"
            )

    rss = results["environment"].get("process_peak_rss_bytes_after_run")
    lines.extend([
        "",
        "## Limits and interpretation",
        "",
        f"- Energy: **{results['energy']['status']}**. No energy values are inferred or estimated.",
        f"- Monetary cost per correct result (USD): **not measured**; this sandbox exposes no billing rate or charge data. CPU microseconds per correct result are the measured compute-cost proxy.",
        f"- Whole-process peak RSS after the run: `{rss}` bytes" if rss is not None else "- Whole-process peak RSS: unavailable on this platform.",
        "- These are single-host microbenchmarks, not production-scale workloads. No inference about data-center power, infrastructure displacement, or scaling follows from these results.",
        "- Native Vault v4 in the available package is an interactive learned-device-binding system. It does not expose equivalent rule-inference, generic nested-condition, or conversation-state-replay semantics for these fixtures. It is therefore not included as a numerically comparable implementation; doing so would compare different work. Its relationship-learning claims require a separate frozen evaluator.",
        "- No Native Vault relationship is promoted into Raw Vault by this benchmark.",
        "",
        "## Reproduction",
        "",
        f"Command: `{results['run']['command']}`  ",
        f"Frozen input SHA-256 values: `{json.dumps(results['inputs_sha256'], sort_keys=True)}`  ",
        f"Implementation SHA-256 values: `{json.dumps(results['implementation_sha256'], sort_keys=True)}`  ",
        f"Source revision: `{results['source']['commit']}`; worktree dirty at run: `{results['source']['worktree_dirty']}`.",
        "",
        "Raw per-call latency samples and full machine metadata are in the adjacent JSON results file.",
        "",
    ])
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark Raw Vault workloads against frozen conventional Python references.")
    parser.add_argument("--iterations", type=int, default=500, help="timed samples and CPU-measurement calls per implementation (default: 500)")
    parser.add_argument("--warmups", type=int, default=20, help="untimed warm-up calls per implementation (default: 20)")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "benchmarks" / "results")
    parser.add_argument("--cold-probe", nargs=2, metavar=("WORKLOAD", "IMPLEMENTATION"), help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.cold_probe:
        try:
            print(json.dumps(_cold_probe(*args.cold_probe), separators=(",", ":")))
            return 0
        except (OSError, ValueError, KeyError) as error:
            parser.exit(2, f"cold probe failed: {error}\n")
    if args.iterations < 10 or args.warmups < 0:
        parser.error("--iterations must be at least 10 and --warmups cannot be negative")

    workloads, _golden, cases, preflight, _objects = _prepare()
    energy_files = _energy_files()
    energy_status = (
        f"available via {', '.join(str(path) for path in energy_files)}"
        if energy_files else
        "unavailable: no readable RAPL/powercap energy counter is exposed to this sandbox"
    )
    run_stamp = datetime.now().astimezone().isoformat()
    results = {
        "format": "raw-vault-benchmark-results/1",
        "run": {
            "started_at": run_stamp,
            "command": f"python3 scripts/benchmark_cli.py --iterations {args.iterations} --warmups {args.warmups}",
            "iterations_per_implementation": args.iterations,
            "warmups_per_implementation": args.warmups,
        },
        "environment": {
            "platform": platform.platform(),
            "system": platform.system(),
            "release": platform.release(),
            "machine": platform.machine(),
            "processor": platform.processor() or None,
            "python": platform.python_version(),
            "python_implementation": platform.python_implementation(),
            "cpu_count": os.cpu_count(),
            "process_peak_rss_bytes_before_run": _peak_rss_bytes(),
        },
        "source": _git_state(),
        "inputs_sha256": {
            path.name: _hash(path) for path in (WORKLOADS_PATH, GOLDEN_PATH, RULES_PATH, CONVERSATION_PATH)
        },
        "implementation_sha256": {
            str(path.relative_to(ROOT)): _hash(path)
            for path in (
                SCRIPTS / "arithmetic.py",
                SCRIPTS / "commonsense.py",
                SCRIPTS / "reasoning_links.py",
                SCRIPTS / "vault_execution.py",
                SCRIPTS / "vault_language.py",
                SCRIPTS / "conversation.py",
                SCRIPTS / "benchmark_domain.py",
                SCRIPTS / "benchmark_cli.py",
            )
        },
        "preflight": preflight,
        "energy": {"status": energy_status, "counter_files": [str(path) for path in energy_files]},
        "money": {"usd_per_correct_result": None, "status": "unavailable: no sandbox billing rate or monetary charge telemetry"},
        "workloads": {},
    }

    for workload_name, workload in cases.items():
        workload_result = {
            "correct_fixture_results": workload["correct_fixture_results"],
            "outcomes_per_call": workload["outcomes_per_call"],
            "implementations": {},
        }
        for implementation_name, function in workload["implementations"]:
            workload_result["implementations"][implementation_name] = _measure(
                function,
                workload["outcomes_per_call"],
                args.iterations,
                args.warmups,
                energy_files,
            )
        results["workloads"][workload_name] = workload_result

    cold_specs = [
        ("rule-heavy inference", "Raw Vault rule interpreter", "rules", "raw"),
        ("rule-heavy inference", "Specialized Python rule reference", "rules", "python"),
        ("conversation state replay", "Raw Vault replay-per-turn", "state", "raw"),
        ("conversation state replay", "Incremental Python state cache", "state", "incremental"),
        ("condition checking", "Raw Vault generic condition interpreter", "conditions", "raw"),
        ("condition checking", "Specialized Python boolean reference", "conditions", "python"),
    ]
    for workload_name, implementation_name, workload_id, implementation_id in cold_specs:
        results["workloads"][workload_name]["implementations"][implementation_name]["cold_start"] = (
            _measure_cold_process(workload_id, implementation_id)
        )

    results["environment"]["process_peak_rss_bytes_after_run"] = _peak_rss_bytes()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    json_path = args.output_dir / "benchmark-results.json"
    report_path = args.output_dir / "benchmark-report.md"
    json_path.write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    report_path.write_text(_write_report(results), encoding="utf-8")
    print(f"Correctness preflight: {preflight}")
    print(f"Energy: {energy_status}")
    print(f"Results: {json_path}")
    print(f"Report: {report_path}")
    for name, row in results["workloads"].items():
        print(f"{name}:")
        for implementation, metrics in row["implementations"].items():
            print(
                f"  {implementation}: p50={metrics['latency_p50_us']:.3f} us/batch, "
                f"p95={metrics['latency_p95_us']:.3f} us/batch, "
                f"CPU={metrics['cpu_microseconds_per_correct_result']:.3f} us/correct result"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
