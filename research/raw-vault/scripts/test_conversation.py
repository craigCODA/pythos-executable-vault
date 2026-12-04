import json
from contextlib import closing
import sqlite3
import tempfile
import unittest
from pathlib import Path

from conversation import ConversationEngine, Memory, Reply, Turn, select_memories
from conversation_store import ConversationStore
from conversation_cli import _apply_actions
from vault_language import speech_act

ROOT = Path(__file__).resolve().parents[1]
DEFINITION = json.loads((ROOT / "conversation.vault").read_text(encoding="utf-8"))


class ConversationRuleTests(unittest.TestCase):
    def setUp(self):
        self.engine = ConversationEngine(DEFINITION)

    def test_greeting_and_identity_are_deterministic_and_disclose_limits(self):
        greeting = self.engine.respond("Hello!", [], [])
        identity = self.engine.respond("Who are you?", [], [])
        self.assertIn("Hello", greeting.text)
        self.assertIn("no language model", identity.text)

    def test_local_knowledge_is_answered_and_unknown_facts_stay_unknown(self):
        known = self.engine.respond("What is evidence?", [], [])
        unknown = self.engine.respond("What is the capital of Atlantis?", [], [])
        self.assertIn("stated source and basis", known.text)
        self.assertIn("don't have a grounded definition", unknown.text)

    def test_safe_exact_arithmetic_reuses_raw_vault_parser(self):
        result = self.engine.respond("Calculate 19 * 23.", [], [])
        self.assertEqual(result.text, "19 * 23 = 437")
        fraction = self.engine.respond("What is 1 / 3 + 1 / 6?", [], [])
        self.assertEqual(fraction.text, "1 / 3 + 1 / 6 = 1/2")
        explained = self.engine.respond("Can you explain 1 / 3 + 1 / 6?", [], [])
        self.assertEqual(explained.text, "1 / 3 + 1 / 6 = 1/2")
        unsafe = self.engine.respond("Calculate __import__('os').system('id').", [], [])
        self.assertIn("I can't turn", unsafe.text)

    def test_word_operators_and_bounded_powers_are_exact(self):
        self.assertEqual(self.engine.respond("What is 2 plus 3?", [], []).text, "2 plus 3 = 5")
        self.assertEqual(self.engine.respond("Calculate 3 ^ 4", [], []).text, "3 ^ 4 = 81")
        self.assertIn("Division by zero", self.engine.respond("Calculate 1 / 0", [], []).text)
        self.assertIn("bounded exact-arithmetic", self.engine.respond("Calculate 2 ^ 100", [], []).text)

    def test_saved_formula_requests_missing_inputs_and_rejects_conflicting_values(self):
        formula = Memory(7, "a pallet score is urgency times 3 plus age in days", "now")
        missing = self.engine.respond("Calculate pallet score", [], [formula])
        self.assertIn("I need values for: urgency, age in days", missing.text)
        result = self.engine.respond("Calculate pallet score with urgency 4 and age 2", [], [formula])
        self.assertIn("pallet score = 14", result.text)
        squared = Memory(8, "a score is urgency to the power of 2 plus age", "now")
        squared_result = self.engine.respond("Calculate score with urgency 4 and age 2", [], [squared])
        self.assertIn("score = 18", squared_result.text)
        ambiguous = self.engine.respond("Calculate pallet score with urgency 4 and urgency 7 and age 2", [], [formula])
        self.assertIn("conflicting values", ambiguous.text)

    def test_ordinary_statement_is_safe_and_topic_can_advance_through_lenses(self):
        statement = self.engine.respond("I had a difficult day.", [], [])
        self.assertIn("What feels central", statement.text)
        history = [
            Turn("user", "Let's talk about trust"),
            Turn("assistant", "Let's take up trust. What is the question?"),
            Turn("user", "I need a fair way to decide."),
            Turn("assistant", "I hear you. What matters most?"),
            Turn("user", "Tell me more"),
            Turn("assistant", "Evidence view on trust. What do we know?"),
            Turn("user", "Tell me more"),
        ]
        next_lens = self.engine.respond("Tell me more", history, [])
        self.assertIn("Assumptions view on trust", next_lens.text)
        self.assertIn("fair way to decide", next_lens.text)
        risk_lens = self.engine.respond("risks", history[:2], [])
        self.assertIn("Trade-offs view on trust", risk_lens.text)

    def test_missing_lens_catalog_uses_a_safe_fallback(self):
        definition = dict(DEFINITION)
        definition["lenses"] = {}
        definition["lens_order"] = []
        engine = ConversationEngine(definition)
        reply = engine.respond("Something changed.", [], [])
        self.assertIn("evidence, assumptions, trade-offs", reply.text)

    def test_oversized_messages_are_rejected_before_interpretation(self):
        reply = self.engine.respond("x" * 8193, [], [])
        self.assertIn("8,192 characters maximum", reply.text)

    def test_history_recall_marks_statements_as_unsaved_and_unverified(self):
        history = [Turn("user", "The pump failed after the alarm sounded."), Turn("assistant", "Understood.")]
        recall = self.engine.respond("What did I say about the pump?", history, [])
        self.assertIn("unsaved, user-provided, not independently verified", recall.text)
        self.assertIn("pump failed", recall.text)
        in_turn = self.engine.respond("The pump failed after the alarm. Why?", [], [])
        self.assertIn("The pump failed after the alarm", in_turn.text)
        self.assertIn("can't derive a verified reason", in_turn.text)

    def test_explicit_memory_request_creates_a_proposal_but_not_an_implicit_write(self):
        request = self.engine.respond("Remember that I prefer direct answers.", [], [])
        self.assertEqual(request.memory_to_save, "I prefer direct answers")
        ordinary = self.engine.respond("I prefer direct answers.", [], [])
        self.assertIsNone(ordinary.memory_to_save)

    def test_profile_is_reflected_without_becoming_a_saved_note(self):
        result = self.engine.respond("My name is Craig.", [], [])
        self.assertIn("My name is Craig", result.text)
        self.assertIsNone(result.memory_to_save)

    def test_self_checkin_does_not_fake_inner_experience(self):
        result = self.engine.respond("How are you?", [], [])
        self.assertIn("don't have feelings", result.text)

    def test_recall_and_forget_are_attributed_and_non_destructive_when_ambiguous(self):
        memories = [
            Memory(1, "I prefer direct answers", "now"),
            Memory(2, "I prefer direct answers", "later"),
            Memory(3, "Code discussions", "later"),
        ]
        recall = self.engine.respond("What do you remember about direct answers?", [], memories)
        self.assertIn("user-provided notes", recall.text)
        ambiguous = self.engine.respond("Forget direct answers", [], memories)
        self.assertFalse(ambiguous.memory_ids_to_forget)
        self.assertIn("no notes were deleted", ambiguous.text)
        forget_one = self.engine.respond("Forget code discussions", [], memories)
        self.assertEqual(forget_one.memory_ids_to_forget, (3,))

    def test_unknown_question_prompts_for_evidence_instead_of_inventing(self):
        result = self.engine.respond("Why did the server fail?", [], [])
        self.assertIn("don't have enough context", result.text)
        self.assertIn("evidence", result.text)

    def test_follow_up_uses_prior_user_turn_as_conversation_context(self):
        result = self.engine.respond("Tell me more", [Turn("user", "Let's talk about trust")], [])
        self.assertIn("Evidence view on trust", result.text)

    def test_memory_ranking_prefers_relevant_notes_then_recent_context(self):
        memories = [
            Memory(1, "Craig prefers concise answers", "2026-01-01"),
            Memory(2, "Project uses SQLite persistence", "2026-01-02"),
        ]
        selected = select_memories(memories, "SQLite persistence")
        self.assertEqual([item.id for item in selected], [2, 1])

    def test_speech_act_operator_accepts_routes_without_subject_capture(self):
        self.assertEqual(speech_act({"utterance": "Hello"}, {"patterns": DEFINITION["patterns"]}, None)["act"], "greeting")

    def test_compiled_patterns_match_and_refresh_after_grammar_edits(self):
        definition = json.loads(json.dumps(DEFINITION))
        definition["patterns"] = [{"route": "custom", "pattern": "^alpha$"}]
        engine = ConversationEngine(definition)
        self.assertEqual(engine.interpret("Alpha!"), ("custom", "Alpha!"))
        definition["patterns"][0]["pattern"] = "^beta$"
        self.assertEqual(engine.interpret("Alpha"), (None, ""))
        self.assertEqual(engine.interpret("Beta"), ("custom", "Beta"))

    def test_glossary_stem_collisions_are_rejected(self):
        definition = dict(DEFINITION)
        definition["knowledge"] = dict(DEFINITION["knowledge"])
        definition["knowledge"].update({"identity": "first fact", "identities": "second fact"})
        with self.assertRaisesRegex(ValueError, "collide after stemming"):
            ConversationEngine(definition)


class ConversationStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "state" / "chat.sqlite3"
        self.store = ConversationStore(self.path)
        self.addCleanup(self.store.close)

    def test_turns_and_user_requested_memories_persist_and_clear_separately(self):
        note_id = self.store.add_memory("User prefers explicit uncertainty")
        self.store.add_turn("user", "Hello")
        self.store.add_turn("assistant", "Hi")
        self.assertEqual(len(self.store.history()), 2)
        self.assertEqual(self.store.memories()[0].basis, "user_requested")
        self.assertEqual(self.store.memories()[0].id, note_id)
        self.assertEqual(self.store.clear_history(), 2)
        self.assertEqual(self.store.history(), [])
        self.assertEqual(len(self.store.memories()), 1)
        self.assertEqual(self.store.forget_all(), 1)
        self.assertEqual(self.store.memories(), [])

    def test_cli_keeps_formula_guidance_when_committing_an_explicit_note(self):
        answer = _apply_actions(Reply("I will save this note.", memory_to_save="a score is urgency times 3", after_save="I can use it as a formula."), self.store)
        self.assertIn("Saved note [1]", answer)
        self.assertIn("I can use it as a formula", answer)
        self.assertEqual(self.store.memories()[0].content, "a score is urgency times 3")

    def test_rejects_empty_memories_and_invalid_turn_roles(self):
        with self.assertRaises(ValueError):
            self.store.add_memory("  ")
        with self.assertRaises(ValueError):
            self.store.add_turn("system", "not allowed")

    def test_store_enforces_turn_and_note_size_limits(self):
        with self.assertRaisesRegex(ValueError, "8192 characters"):
            self.store.add_turn("user", "x" * 8193)
        with self.assertRaisesRegex(ValueError, "4096 characters"):
            self.store.add_memory("x" * 4097)

    def test_migrates_older_memory_table(self):
        old_path = Path(self.temp.name) / "older.sqlite3"
        with closing(sqlite3.connect(old_path)) as db, db:
            db.execute("CREATE TABLE memories (id INTEGER PRIMARY KEY, content TEXT NOT NULL, created_at TEXT NOT NULL)")
            db.execute("INSERT INTO memories(content, created_at) VALUES ('old note', 'then')")
        with ConversationStore(old_path) as migrated:
            self.assertEqual(migrated.memories()[0].basis, "user_requested")


if __name__ == "__main__":
    unittest.main()
