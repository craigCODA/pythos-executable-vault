import json
import subprocess
import sys
import time
import unittest
from contextlib import closing
from pathlib import Path
from uuid import uuid4

from pulse_runner import Queue, Runtime as VaultRuntime, RuntimeChanged, connect
from vault_execution import executable_links, parameterized_transitions
from vault_operations import Vault


class Runtime:
    version = "test-version"

    def execute(self, arguments):
        return executable_links(arguments, {"max_steps": 128}, self)

    def run(self, operation, arguments):
        if operation != 59:
            raise ValueError("The test program only uses operation 59.")
        return parameterized_transitions(arguments, {"target": "x", "expression": "x + step"}, self)


def counter(goal=5):
    return {"operation": 55, "input": {
        "state": {"x": 0}, "entry": "add", "max_steps": 2,
        "links": {"add": {
            "operation": 59,
            "input": {"state": {"$": "state"}, "values": {"step": 1}},
            "write": {"x": {"$": "result.value"}}, "next": "add",
        }},
        "c": {"path": "state.x", "value": goal},
    }}


class QueueTests(unittest.TestCase):
    def setUp(self):
        directory = Path(__file__).resolve().parent / f".pulse-test-{uuid4().hex}"
        directory.mkdir()
        self.addCleanup(directory.rmdir)
        self.path = directory / "pulse.sqlite"
        for suffix in ("", "-wal", "-shm"):
            self.addCleanup(Path(str(self.path) + suffix).unlink, missing_ok=True)
        self.runtime = Runtime()

    def test_reopen_finishes_with_the_saved_links_goal_and_event(self):
        with closing(connect(self.path)) as db:
            queue = Queue(db, self.runtime)
            queue.submit("count", counter(), event_id="first")
            self.assertEqual(queue.pulse()["state"]["x"], 2)
            self.assertEqual(queue.status("count")["events"][0]["status"], "active")
        with closing(connect(self.path)) as db:
            queue = Queue(db, Runtime())
            self.assertEqual(queue.pulse()["state"]["x"], 4)
            result = queue.pulse()
            self.assertEqual(result["state"]["x"], 5)
            self.assertEqual(result["status"], "reached")
            self.assertEqual(queue.status("count")["events"][0]["status"], "processed")
            self.assertIsNone(queue.pulse())

    def test_repeat_event_keeps_one_applied_change(self):
        doc = counter()
        doc["input"].pop("c")
        doc["input"]["state"]["last"] = ""
        instruction = doc["input"]["links"]["add"]
        instruction["when"] = {"path": "event.id", "op": "ne", "value": {"$": "state.last"}}
        instruction["write"]["last"] = {"$": "event.id"}
        event = {"kind": "message", "text": "count this", "mark": True}
        with closing(connect(self.path)) as db:
            queue = Queue(db, self.runtime)
            queue.submit("messages", doc, defer=True)
            queue.enqueue("messages", "message-1", event)
            self.assertEqual(queue.pulse()["status"], "waiting")
            reordered = {"mark": True, "text": "count this", "kind": "message"}
            self.assertEqual(queue.enqueue("messages", "message-1", reordered)["status"], "processed")
            self.assertIsNone(queue.pulse())
            self.assertEqual(queue.status("messages")["state"]["x"], 1)
            with self.assertRaisesRegex(ValueError, "different content"):
                queue.enqueue("messages", "message-1", event | {"mark": 1})

    def test_a_failure_before_receipt_commit_rolls_back_the_checkpoint(self):
        with closing(connect(self.path)) as db:
            queue = Queue(db, self.runtime)
            queue.submit("count", counter(), event_id="first")
        child = """
import os
import sys
from pulse_runner import Queue, connect
from test_pulse_runner import Runtime

db = connect(sys.argv[1])
db.create_function("interrupt", 0, lambda: os._exit(77))
db.execute("CREATE TEMP TRIGGER interrupt_receipt BEFORE UPDATE ON events BEGIN SELECT interrupt(); END")
Queue(db, Runtime()).pulse()
"""
        result = subprocess.run([sys.executable, "-E", "-S", "-B", "-c", child, str(self.path)],
                                cwd=Path(__file__).resolve().parent, timeout=15)
        self.assertEqual(result.returncode, 77)
        with closing(connect(self.path)) as db:
            queue = Queue(db, self.runtime)
            self.assertEqual(queue.status("count")["state"]["x"], 0)
            self.assertEqual(queue.status("count")["events"][0]["status"], "queued")
            self.assertEqual(queue.pulse()["state"]["x"], 2)

    def test_different_rule_version_cannot_advance_the_checkpoint(self):
        with closing(connect(self.path)) as db:
            queue = Queue(db, self.runtime)
            queue.submit("count", counter(), event_id="first")
            queue.pulse()
            other = Runtime()
            other.version = "another-version"
            incompatible = Queue(db, other)
            self.assertIsNone(incompatible.pulse())
            self.assertEqual(incompatible.incompatible(), ["count"])
            self.assertEqual(incompatible.status("count")["state"]["x"], 2)
            self.assertEqual(queue.pulse()["state"]["x"], 4)

    def test_source_cursor_and_system_event_commit_together(self):
        with closing(connect(self.path)) as db:
            queue = Queue(db, self.runtime)
            queue.submit("windows", counter(), defer=True)
            event = {"id": "windows:System:246", "kind": "system", "name": "resume"}
            db.execute("""
                CREATE TEMP TRIGGER reject_cursor BEFORE INSERT ON event_sources
                BEGIN SELECT RAISE(ABORT, 'injected cursor failure'); END
            """)
            with self.assertRaisesRegex(Exception, "injected cursor failure"):
                queue.intake("windows:System", None, 246, "windows", [event])
            self.assertIsNone(queue.checkpoint("windows:System"))
            self.assertEqual(queue.status("windows")["events"], [])
            db.execute("DROP TRIGGER reject_cursor")
            self.assertTrue(queue.intake("windows:System", None, 246, "windows", [event]))
            self.assertFalse(queue.intake("windows:System", None, 246, "windows", [event]))
            self.assertEqual(len(queue.status("windows")["events"]), 1)


class VersionTests(unittest.TestCase):
    def test_cached_version_detects_new_source_and_guards_file_backed_inputs(self):
        root = Path(__file__).resolve().parent / f".pulse-version-{uuid4().hex}"
        for folder in (root, root / "raw", root / "scripts"):
            folder.mkdir()
            self.addCleanup(folder.rmdir)
        identity = {"format": "vault-identity/1", "values": "raw/values.bin", "database": "raw/language.sqlite"}
        files = {"identity.vault": json.dumps(identity), "raw/values.bin": "values",
                 "raw/language.sqlite": "rules", "external.vault": "{}"}
        for relative, content in files.items():
            path = root / relative
            self.addCleanup(path.unlink, missing_ok=True)
            path.write_text(content, encoding="utf-8")
        runtime = VaultRuntime(root)
        version = runtime.version
        vault = Vault(None, root, pinned_assets=runtime.assets)
        self.assertEqual(vault.read_asset("raw/values.bin"), b"values")
        with self.assertRaisesRegex(ValueError, "outside the saved Vault version"):
            vault.read_asset("external.vault")

        added = root / "scripts/added.py"
        self.addCleanup(added.unlink, missing_ok=True)
        added.write_text("# New runtime source\n", encoding="utf-8")
        with self.assertRaises(RuntimeChanged):
            _ = runtime.version
        self.assertNotEqual(VaultRuntime(root).version, version)


class RestartTests(unittest.TestCase):
    def test_kill_and_restart_the_actual_runner(self):
        root = Path(__file__).resolve().parents[1]
        directory = root / "scripts" / f".pulse-restart-{uuid4().hex}"
        directory.mkdir()
        self.addCleanup(directory.rmdir)
        store = directory / "pulse.sqlite"
        program = directory / "program.vault"
        repeated = directory / "event.vault"
        for path in (store, Path(str(store) + "-wal"), Path(str(store) + "-shm"), program, repeated):
            self.addCleanup(path.unlink, missing_ok=True)
        program.write_bytes((root / "pulse-example.vault").read_bytes())
        cli = [sys.executable, "-E", "-S", "-B", str(root / "scripts/pulse_runner.py"), "--store", str(store)]
        subprocess.run(cli + ["submit", "count", str(program), "--event-id", "first"],
                       cwd=directory, check=True, capture_output=True, timeout=20)
        program.unlink()
        with subprocess.Popen(cli + ["run", "--pace", "--interval", "1"],
                              cwd=directory, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as worker:
            try:
                deadline = time.monotonic() + 25
                snapshot = None
                while time.monotonic() < deadline and worker.poll() is None:
                    with closing(connect(store)) as db:
                        snapshot = Queue(db, None).status("count")
                    if snapshot["pulses"] == 2:
                        break
                    time.sleep(0.04)
                self.assertIsNotNone(snapshot)
                self.assertEqual((snapshot["pulses"], snapshot["state"]["x"]), (2, 4))
                self.assertEqual(snapshot["events"][0]["status"], "active")
            finally:
                if worker.poll() is None:
                    worker.kill()
                worker.communicate(timeout=5)

        done = subprocess.run(cli + ["run"], cwd=directory, check=True, capture_output=True,
                              text=True, timeout=20)
        pulses = [json.loads(line) for line in done.stdout.splitlines()]
        self.assertEqual([pulse["state"]["x"] for pulse in pulses], [6, 8, 10, 11])
        self.assertEqual(pulses[-1]["status"], "reached")
        repeated.write_text('{"kind":"task","step":1,"id":"first"}', encoding="utf-8")
        receipt = subprocess.check_output(cli + ["enqueue", "count", str(repeated)], cwd=directory, timeout=15)
        self.assertEqual(json.loads(receipt)["status"], "processed")
        with closing(connect(store)) as db:
            final = Queue(db, None).status("count")
            self.assertEqual((final["state"]["x"], final["pulses"], len(final["events"])), (11, 6, 1))


if __name__ == "__main__":
    unittest.main()
