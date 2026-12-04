import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCENE = {
    "pickup": "ride-7", "speaker": "dispatch", "recipient": "household",
    "observed": [
        ["scheduled_time", "ride-7", "4:30"],
        ["message_time", "note@2", "ride-7", "dispatch", "household", "4:15"],
    ],
}


class DeliveredTimeTests(unittest.TestCase):
    def ask(self, scene):
        with TemporaryDirectory() as temp:
            context = Path(temp) / "scene.json"
            context.write_text(json.dumps(scene), encoding="utf-8")
            result = subprocess.run(
                [sys.executable, "-X", "utf8", "-B", str(ROOT / "scripts/conversation_cli.py"),
                 "--context", str(context), "--db", str(Path(temp) / "journal.sqlite")],
                input="What time did we tell them?\n/quit\n", capture_output=True,
                encoding="utf-8",
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.split("Vault> ", 1)[1].splitlines()[0]

    def test_draft_has_no_communicated_time(self):
        self.assertIn("unknown", self.ask(SCENE).lower())

    def test_receipt_binds_the_message_revision_and_recipient(self):
        def with_receipt(revision, recipient):
            return SCENE | {"observed": [*SCENE["observed"], ["delivery_receipt", "r8", revision, recipient]]}

        self.assertIn("4:15", self.ask(with_receipt("note@2", "household")))
        for revision, recipient in [("note@1", "household"), ("note@2", "driver")]:
            with self.subTest(revision=revision, recipient=recipient):
                self.assertIn("unknown", self.ask(with_receipt(revision, recipient)).lower())

    def test_different_pickup_and_sender_cannot_supply_the_answer(self):
        scene = SCENE | {"observed": [
            *SCENE["observed"],
            ["message_time", "a@1", "ride-8", "dispatch", "household", "7:10"],
            ["message_time", "b@1", "ride-7", "driver", "household", "6:15"],
            ["delivery_receipt", "r1", "a@1", "household"],
            ["delivery_receipt", "r2", "b@1", "household"],
        ]}
        self.assertIn("unknown", self.ask(scene).lower())

    def test_reports_each_distinct_delivered_value(self):
        scene = SCENE | {"observed": [
            *SCENE["observed"],
            ["delivery_receipt", "r1", "note@2", "household"],
            ["message_time", "update@1", "ride-7", "dispatch", "household", "5:05"],
            ["delivery_receipt", "r2", "update@1", "household"],
        ]}
        answer = self.ask(scene)
        for time in ("4:15", "5:05"):
            self.assertIn(time, answer)
        self.assertNotIn("4:30", answer)
