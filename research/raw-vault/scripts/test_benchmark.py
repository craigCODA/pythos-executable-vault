import json
from pathlib import Path
import unittest

from benchmark_cli import _energy_delta_joules, _percentile
from benchmark_domain import (
    _tuple,
    incremental_conversation_workload,
    python_condition_workload,
    python_rule_workload,
    raw_condition_workload,
    raw_replay_workload,
    raw_rule_workload,
)
from commonsense import DEFAULT_RULES, load_rules
from conversation import ConversationEngine


ROOT = Path(__file__).resolve().parents[1]


class BenchmarkWorkloadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workloads = json.loads((ROOT / "benchmarks" / "workloads.json").read_text(encoding="utf-8"))
        cls.golden = json.loads((ROOT / "benchmarks" / "state_replay_golden.json").read_text(encoding="utf-8"))
        cls.rules = load_rules(DEFAULT_RULES)
        cls.conversation = ConversationEngine(json.loads((ROOT / "conversation.vault").read_text(encoding="utf-8")))

    def test_both_rule_implementations_match_every_frozen_expected_outcome(self):
        cases = self.workloads["rule_scenarios"]
        for label, results in (
            ("Raw Vault", raw_rule_workload(self.rules, cases)),
            ("Python reference", python_rule_workload(cases)),
        ):
            with self.subTest(implementation=label):
                self.assertEqual(len(results), len(cases))
                for case, result in zip(cases, results):
                    expected_facts = {_tuple(fact) for fact in case["expected_facts"]}
                    actual_facts = {_tuple(fact) for fact in result["expected_facts"]}
                    self.assertEqual(result["status"], case["status"], case["id"])
                    self.assertEqual(actual_facts, expected_facts, case["id"])

    def test_both_condition_implementations_match_frozen_expected_outcomes(self):
        cases = self.workloads["condition_cases"]
        expected = tuple(case["expected"] for case in cases)
        self.assertEqual(raw_condition_workload(self.workloads["condition"], cases), expected)
        self.assertEqual(python_condition_workload(cases), expected)

    def test_replay_and_incremental_cache_match_frozen_reply_and_state_oracle(self):
        expected = (tuple(self.golden["replies"]), _tuple(self.golden["state"]))
        prompts = self.workloads["conversation_prompts"]
        self.assertEqual(raw_replay_workload(self.conversation, prompts), expected)
        self.assertEqual(incremental_conversation_workload(self.conversation, prompts), expected)


class BenchmarkMetricTests(unittest.TestCase):
    def test_percentiles_use_nearest_rank(self):
        self.assertEqual(_percentile([10, 20, 30, 40], 0.50), 20)
        self.assertEqual(_percentile([10, 20, 30, 40], 0.95), 40)

    def test_energy_delta_handles_counter_wrap(self):
        self.assertAlmostEqual(_energy_delta_joules([(900, 1000)], [(100, 1000)]), 0.0002)

    def test_energy_delta_is_unavailable_without_counter_data(self):
        self.assertIsNone(_energy_delta_joules(None, None))


if __name__ == "__main__":
    unittest.main()
