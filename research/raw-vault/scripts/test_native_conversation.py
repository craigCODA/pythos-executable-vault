import sqlite3
import tempfile
import unittest
from pathlib import Path
from native_conversation import EvidenceConversation
from vault_operations import Vault, install
from vocabulary_links import build_index


class EvidenceConversationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / "language.sqlite"
        build_index(self.path, iter((word, word, "word") for word in ("fact", "unknown")))
        declaration = {
            "id": 36,
            "name": "unresolved-facts",
            "title": "Unresolved facts",
            "operator": "unresolved",
            "module": "vault_language",
            "parameters": {
                "accepted_evidence": ["posted", "observed"],
                "resolved": "resolved",
                "unknown": "unknown",
            },
            "anchors": ["fact", "unknown"],
            "cases": [{
                "name": "rumor-only",
                "input": {"question": "q", "evidence": [{"question": "q", "kind": "rumor", "value": 1}]},
                "expect": {"status": "unknown", "value": None, "revisit": "q"},
            }],
        }
        install(self.path, self.root, [declaration])
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        self.conversation = EvidenceConversation(Vault(self.db, self.root))

    def test_matching_observation_confirms_and_can_be_recalled(self):
        result = self.conversation.test_binding("beta", "subtract", -1, -1)
        self.assertEqual(result["status"], "confirmed")
        self.assertTrue(result["retained"])
        self.assertEqual(self.conversation.answer("beta"), {
            "status": "confirmed", "subject": "beta", "operation": "subtract",
        })

    def test_mismatching_proposal_is_not_retained(self):
        result = self.conversation.test_binding("alpha", "multiply", 5, 6)
        self.assertEqual(result["status"], "not-confirmed")
        self.assertFalse(result["retained"])
        self.assertEqual(self.conversation.answer("alpha"), {
            "status": "unknown", "subject": "alpha",
        })
        self.assertEqual(self.conversation.evidence, [])


if __name__ == "__main__":
    unittest.main()
