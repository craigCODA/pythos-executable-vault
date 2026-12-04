"""A small conversational binding demo built on Raw Vault's compiled evidence rules."""
import json
import sqlite3
from pathlib import Path
from vault_operations import Vault

ROOT = Path(__file__).resolve().parents[1]
DATABASE = ROOT / "raw" / "language.sqlite"


class EvidenceConversation:
    """Test binding proposals and retain only claims supported by observations."""

    def __init__(self, vault):
        self.vault = vault
        self.evidence = []
        self.confirmed = {}

    def test_binding(self, subject, proposed_operation, observed_value, expected_value):
        question = f"{subject} performs {proposed_operation}"
        evidence = self.evidence + [{
            "question": question,
            "kind": "observed",
            "value": observed_value,
        }]
        resolution = self.vault.run(36, {"question": question, "evidence": evidence})
        if observed_value == expected_value and resolution["status"] == "resolved":
            self.evidence = evidence
            self.confirmed[subject] = proposed_operation
            return {
                "status": "confirmed",
                "subject": subject,
                "operation": proposed_operation,
                "observed": observed_value,
                "expected": expected_value,
                "retained": True,
            }
        return {
            "status": "not-confirmed",
            "subject": subject,
            "operation": proposed_operation,
            "observed": observed_value,
            "expected": expected_value,
            "retained": False,
        }

    def answer(self, subject):
        operation = self.confirmed.get(subject)
        if operation is None:
            return {"status": "unknown", "subject": subject}
        return {"status": "confirmed", "subject": subject, "operation": operation}


def main():
    if DATABASE.read_bytes()[:80].startswith(b"version https://git-lfs.github.com/spec/v1"):
        raise SystemExit("raw/language.sqlite is a Git LFS pointer. Install Git LFS and fetch the repository assets first.")
    with sqlite3.connect(DATABASE) as db:
        conversation = EvidenceConversation(Vault(db, ROOT))
        transcript = [
            conversation.test_binding("beta", "subtract", -1, -1),
            conversation.test_binding("alpha", "multiply", 5, 6),
            conversation.answer("beta"),
            conversation.answer("alpha"),
        ]
    print(json.dumps(transcript, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
