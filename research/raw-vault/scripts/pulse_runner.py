import argparse
import hashlib
import json
import logging
import math
import sqlite3
import sys
import time
from contextlib import closing, contextmanager
from logging.handlers import RotatingFileHandler
from pathlib import Path
from uuid import uuid4

from vault_identity import asset_path, read_program
from vault_operations import Vault, packed
from vocabulary_links import ROOT


STORE = ROOT / "runtime" / "pulse.sqlite"
APPLICATION_ID = 0x52565031
EVENT_KINDS = {"task", "message", "system"}
LOG = logging.getLogger("raw-vault-pulse")

SCHEMA = """
    BEGIN IMMEDIATE;
    CREATE TABLE IF NOT EXISTS jobs (
        id TEXT PRIMARY KEY,
        program TEXT NOT NULL,
        version TEXT NOT NULL,
        state TEXT NOT NULL,
        cursor TEXT,
        status TEXT NOT NULL CHECK (status IN ('waiting', 'paused', 'finished', 'error')),
        pulses INTEGER NOT NULL DEFAULT 0,
        result TEXT,
        error TEXT
    );
    CREATE TABLE IF NOT EXISTS events (
        sequence INTEGER PRIMARY KEY AUTOINCREMENT,
        job TEXT NOT NULL REFERENCES jobs(id),
        id TEXT NOT NULL,
        body TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('queued', 'active', 'processed', 'skipped')),
        pulses INTEGER NOT NULL DEFAULT 0,
        result TEXT,
        UNIQUE (job, id)
    );
    CREATE UNIQUE INDEX IF NOT EXISTS active_per_job ON events(job) WHERE status = 'active';
    CREATE INDEX IF NOT EXISTS ready_events ON events(status, pulses, sequence);
    CREATE TABLE IF NOT EXISTS visited (
        event INTEGER NOT NULL REFERENCES events(sequence),
        position BLOB NOT NULL,
        PRIMARY KEY (event, position)
    ) WITHOUT ROWID;
    CREATE TABLE IF NOT EXISTS event_sources (
        name TEXT PRIMARY KEY,
        checkpoint TEXT NOT NULL
    );
    PRAGMA application_id = 0x52565031;
    COMMIT;
"""


@contextmanager
def transaction(db, write=True):
    db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
    try:
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise


def connect(path):
    path = Path(path).resolve()
    if path.is_relative_to(ROOT / "raw"):
        raise ValueError("Put the pulse store outside the raw data folder.")
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, isolation_level=None, timeout=30)
    try:
        db.row_factory = sqlite3.Row
        application, contains_tables = db.execute("""
            SELECT application_id, EXISTS(SELECT 1 FROM sqlite_schema WHERE type = 'table')
            FROM pragma_application_id
        """).fetchone()
        if application != APPLICATION_ID:
            if application or contains_tables:
                raise ValueError("This database is not a Raw Vault pulse store.")
            db.execute("PRAGMA journal_mode = WAL")
            db.executescript(SCHEMA)
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("PRAGMA synchronous = FULL")
        return db
    except BaseException:
        db.close()
        raise


class RuntimeChanged(RuntimeError):
    pass


class Runtime:
    def __init__(self, root=ROOT):
        self.root = Path(root).resolve()
        self._version = None

    @staticmethod
    def stamp(paths):
        return [(stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_ino)
                for path in paths for stat in (path.stat(),)]

    def runtime_sources(self):
        scripts = sorted(path for path in (self.root / "scripts").glob("*.py")
                         if not path.name.startswith("test_"))
        system = self.root / "pulse-system.vault"
        if system.is_file():
            scripts.append(system)
        return scripts

    @property
    def version(self):
        if self._version is not None:
            self.check_files()
            return self._version

        identity = self.root / "identity.vault"
        identity_stamp = self.stamp([identity])
        document, values, self.database = read_program(identity)
        self.sources = self.runtime_sources()
        self.assets = {
            identity, values, self.database, asset_path(self.root, "raw/values.bin"),
            *(asset_path(self.root, relative) for relative in document.get("assets", {}).values()),
        }
        self.files = sorted(self.assets | set(self.sources))
        self.stamps = self.stamp(self.files)
        self.check_files()
        environment = packed([sys.version, sqlite3.sqlite_version])
        digest = hashlib.sha256(environment.encode("utf-8"))
        for path in self.files:
            digest.update(path.relative_to(self.root).as_posix().encode("utf-8") + b"\0")
            with path.open("rb") as stream:
                digest.update(hashlib.file_digest(stream, "sha256").digest())
        self.check_files()
        if self.stamp([identity]) != identity_stamp:
            raise RuntimeChanged("The identity file changed while loading the Vault version.")
        self._version = digest.hexdigest()
        return self._version

    def check_files(self):
        journal = self.database.with_name(self.database.name + "-wal")
        try:
            if journal.stat().st_size:
                raise RuntimeChanged("Close the raw database writer before running a pulse.")
        except FileNotFoundError:
            pass
        try:
            matches = self.runtime_sources() == self.sources and self.stamp(self.files) == self.stamps
        except FileNotFoundError:
            matches = False
        if not matches:
            raise RuntimeChanged("Vault files changed during execution. Restart the runner to check its version.")

    def execute(self, arguments):
        self.check_files()
        uri = self.database.as_uri() + "?mode=ro"
        try:
            with closing(sqlite3.connect(uri, uri=True)) as db:
                db.execute("BEGIN")
                return Vault(db, self.root, pinned_assets=self.assets).run(55, arguments)
        finally:
            self.check_files()


def program_input(document, max_steps):
    if document["operation"] not in (55, "executable-links"):
        raise ValueError("A queued program must use the executable-links operation.")
    program = dict(document["input"])
    links = program["links"]
    cursor = program.get("cursor", program.get("entry"))
    if not isinstance(program.get("state", {}), dict) or not isinstance(links, dict):
        raise ValueError("A program needs a state object and instruction links.")
    addresses = [cursor, *(instruction.get("next") for instruction in links.values())]
    if any(address is not None and address not in links for address in addresses):
        raise ValueError("A program points to an undefined instruction address.")
    if max_steps is not None:
        program["max_steps"] = max_steps
    if "max_steps" in program and (type(program["max_steps"]) is not int or program["max_steps"] < 1):
        raise ValueError("max_steps must be a positive integer.")
    return program, cursor


def event_body(event_id, event):
    if not isinstance(event_id, str) or not event_id.strip():
        raise ValueError("An event needs a nonempty ID.")
    if event.get("kind") not in EVENT_KINDS:
        raise ValueError("An event kind must be task, message, or system.")
    if event.get("id", event_id) != event_id:
        raise ValueError("The supplied event ID conflicts with the event body.")
    return event | {"id": event_id}


class Queue:
    def __init__(self, db, runtime):
        self.db = db
        self.runtime = runtime

    def _enqueue(self, job, event_id, body):
        existing = self.db.execute(
            "SELECT body, status, result FROM events WHERE job = ? AND id = ?", (job, event_id),
        ).fetchone()
        if existing is not None:
            if packed(json.loads(existing["body"]), sort_keys=True) != packed(body, sort_keys=True):
                raise ValueError(f"Event {event_id!r} already exists with different content.")
            return {"job": job, "event": event_id, "status": existing["status"],
                    "result": json.loads(existing["result"]) if existing["result"] else None}
        state = self.db.execute("SELECT status FROM jobs WHERE id = ?", (job,)).fetchone()
        if state is None or state["status"] == "finished":
            raise ValueError(f"Job {job!r} does not exist or has finished.")
        self.db.execute("INSERT INTO events (job, id, body, status) VALUES (?, ?, ?, 'queued')",
                        (job, event_id, packed(body)))
        return {"job": job, "event": event_id, "status": "queued"}

    def enqueue(self, job, event_id, body):
        body = event_body(event_id, body)
        with transaction(self.db):
            return self._enqueue(job, event_id, body)

    def submit(self, job, document, event_id=None, max_steps=None, defer=False):
        if not isinstance(job, str) or not job.strip():
            raise ValueError("A job needs a nonempty ID.")
        program, cursor = program_input(document, max_steps)
        definition = packed(program)
        initial_event = {"kind": "task"} | program.get("event", {})
        event_id = event_id or initial_event.get("id", "start")
        version = self.runtime.version
        with transaction(self.db):
            existing = self.db.execute("SELECT program FROM jobs WHERE id = ?", (job,)).fetchone()
            if existing is None:
                self.db.execute("""
                    INSERT INTO jobs (id, program, version, state, cursor, status)
                    VALUES (?, ?, ?, ?, ?, 'waiting')
                """, (job, definition, version, packed(program.get("state", {})), cursor))
            elif existing["program"] != definition:
                raise ValueError(f"Job {job!r} already exists with a different program.")
            if defer:
                return {"job": job, "status": "registered"}
            return self._enqueue(job, event_id, event_body(event_id, initial_event))

    def checkpoint(self, name):
        row = self.db.execute("SELECT checkpoint FROM event_sources WHERE name = ?", (name,)).fetchone()
        return json.loads(row["checkpoint"]) if row else None

    def intake(self, name, previous, checkpoint, job, events):
        with transaction(self.db):
            if self.checkpoint(name) != previous:
                return False
            for event in events:
                self._enqueue(job, event["id"], event_body(event["id"], event))
            self.db.execute("""
                INSERT INTO event_sources VALUES (?, ?)
                ON CONFLICT(name) DO UPDATE SET checkpoint = excluded.checkpoint
            """, (name, packed(checkpoint)))
        return True

    def incompatible(self):
        return [row[0] for row in self.db.execute("""
            SELECT DISTINCT j.id FROM jobs j JOIN events e ON e.job = j.id
            WHERE j.version <> ? AND j.status IN ('waiting', 'paused')
              AND e.status IN ('queued', 'active') ORDER BY j.id
        """, (self.runtime.version,))]

    def status(self, job):
        if job is None:
            return [dict(row) for row in self.db.execute(
                "SELECT id, status, cursor, pulses, error FROM jobs ORDER BY id",
            )]
        with transaction(self.db, write=False):
            row = self.db.execute("SELECT * FROM jobs WHERE id = ?", (job,)).fetchone()
            if row is None:
                raise ValueError(f"Unknown job {job!r}.")
            result = dict(row)
            for field in ("program", "state", "result"):
                result[field] = json.loads(result[field]) if result[field] is not None else None
            result["events"] = [
                dict(event) | {"body": json.loads(event["body"]),
                               "result": json.loads(event["result"]) if event["result"] else None}
                for event in self.db.execute(
                    "SELECT id, status, body, pulses, result FROM events WHERE job = ? ORDER BY sequence", (job,),
                )
            ]
            return result

    def retry(self, job):
        with transaction(self.db):
            changed = self.db.execute("""
                UPDATE jobs SET status = 'paused', error = NULL WHERE id = ? AND status = 'error'
            """, (job,)).rowcount
            if not changed:
                raise ValueError(f"Job {job!r} is not waiting for an error retry.")
        return {"job": job, "status": "paused"}

    def pulse(self):
        version = self.runtime.version
        with transaction(self.db):
            row = self.db.execute("""
                SELECT j.id AS job, j.program, j.state, j.cursor, e.sequence, e.id AS event, e.body
                FROM jobs j JOIN events e ON e.job = j.id
                WHERE j.version = ? AND j.status IN ('waiting', 'paused')
                  AND (e.status = 'active' OR (e.status = 'queued' AND NOT EXISTS (
                      SELECT 1 FROM events a WHERE a.job = j.id AND a.status = 'active'
                  )))
                ORDER BY e.pulses, e.sequence LIMIT 1
            """, (version,)).fetchone()
            if row is None:
                return None
            state = json.loads(row["state"])
            cursor = row["cursor"]
            arguments = json.loads(row["program"]) | {"state": state, "cursor": cursor,
                                                      "event": json.loads(row["body"])}
            receipt = {"job": row["job"], "event": row["event"]}
            try:
                result = self.runtime.execute(arguments)
            except (OSError, ValueError, KeyError, TypeError, IndexError, ZeroDivisionError, sqlite3.Error) as error:
                message = f"{type(error).__name__}: {error}"
                self.db.execute("UPDATE jobs SET status = 'error', error = ? WHERE id = ?", (message, row["job"]))
                return receipt | {"status": "error", "error": message, "state": state, "cursor": cursor}

            position = hashlib.sha256(packed([cursor, state], sort_keys=True).encode("utf-8")).digest()
            self.db.execute("INSERT OR IGNORE INTO visited VALUES (?, ?)", (row["sequence"], position))
            next_point = packed([result["cursor"], result["state"]], sort_keys=True)
            next_position = hashlib.sha256(next_point.encode("utf-8")).digest()
            if result["status"] == "paused" and self.db.execute(
                "SELECT 1 FROM visited WHERE event = ? AND position = ?", (row["sequence"], next_position),
            ).fetchone():
                result = result | {"status": "cycle"}
            phase = {"paused": "paused", "waiting": "waiting", "reached": "finished",
                     "stopped": "finished", "cycle": "error"}[result["status"]]
            error = "The event returned to an earlier execution state." if phase == "error" else None
            saved = packed(result)
            self.db.execute("""
                UPDATE jobs SET state = ?, cursor = ?, status = ?, result = ?, error = ?, pulses = pulses + 1
                WHERE id = ?
            """, (packed(result["state"]), result["cursor"], phase, saved, error, row["job"]))
            status = "active" if phase in {"paused", "error"} else "processed"
            self.db.execute("UPDATE events SET status = ?, result = ?, pulses = pulses + 1 WHERE sequence = ?",
                            (status, saved, row["sequence"]))
            if status == "processed":
                self.db.execute("DELETE FROM visited WHERE event = ?", (row["sequence"],))
            if phase == "finished":
                self.db.execute("UPDATE events SET status = 'skipped' WHERE job = ? AND status = 'queued'", (row["job"],))
            return receipt | result


def emit(result):
    if sys.stdout is not None:
        print(packed(result), flush=True)


def run(queue, args):
    if not math.isfinite(args.interval) or args.interval <= 0:
        raise ValueError("The pulse interval must be positive.")
    capture = None
    if args.windows_events:
        from pulse_windows import capture_events
        capture = capture_events
    next_capture = 0.0
    previous_mismatch = []
    errors = False
    LOG.info("Runner started.")
    while True:
        if capture and time.monotonic() >= next_capture:
            try:
                capture(queue)
            except (OSError, ValueError) as error:
                LOG.warning("System event intake could not run. %s", error)
            next_capture = time.monotonic() + 15
        result = queue.pulse()
        if result is None:
            mismatch = queue.incompatible()
            if mismatch and not args.watch:
                raise ValueError(f"Restore the saved Vault version for {', '.join(mismatch)}.")
            if mismatch and mismatch != previous_mismatch:
                LOG.warning("Waiting for the saved Vault version for %s.", ", ".join(mismatch))
            previous_mismatch = mismatch
            if not args.watch:
                return int(errors)
        else:
            emit(result)
            LOG.info("Job %s event %s %s.", result["job"], result["event"], result["status"])
            errors = errors or result["status"] in {"error", "cycle"}
        if args.once:
            return int(errors)
        time.sleep(args.interval if args.watch or args.pace else 0)


def main():
    parser = argparse.ArgumentParser(description="Save and run bounded Vault pulses through a durable event queue.")
    parser.add_argument("--store", type=Path, default=STORE)
    parser.add_argument("--log", type=Path)
    commands = parser.add_subparsers(dest="command", required=True)
    submit = commands.add_parser("submit", help="store a program and queue its first event")
    submit.add_argument("job")
    submit.add_argument("program", type=Path)
    submit.add_argument("--event-id")
    submit.add_argument("--max-steps", type=int)
    submit.add_argument("--defer", action="store_true")
    message = commands.add_parser("message", help="queue a typed message for a saved job")
    message.add_argument("job")
    message.add_argument("text")
    message.add_argument("--id")
    event = commands.add_parser("enqueue", help="queue a task, message, or system event from a data file")
    event.add_argument("job")
    event.add_argument("file", type=Path)
    worker = commands.add_parser("run", help="resume queued work from the store")
    modes = worker.add_mutually_exclusive_group()
    modes.add_argument("--watch", action="store_true")
    modes.add_argument("--once", action="store_true")
    worker.add_argument("--interval", type=float, default=0.5)
    worker.add_argument("--pace", action="store_true", help="wait the interval between committed pulses")
    worker.add_argument("--windows-events", action="store_true")
    status = commands.add_parser("status")
    status.add_argument("job", nargs="?")
    retry = commands.add_parser("retry")
    retry.add_argument("job")
    args = parser.parse_args()
    try:
        if args.log:
            args.log.parent.mkdir(parents=True, exist_ok=True)
            handler = RotatingFileHandler(args.log, maxBytes=1 << 20, backupCount=2, encoding="utf-8")
            logging.basicConfig(level=logging.INFO, handlers=[handler], format="%(asctime)s %(message)s")
        with closing(connect(args.store)) as db:
            queue = Queue(db, Runtime())
            if args.command == "run":
                return run(queue, args)
            if args.command == "submit":
                document = json.loads(args.program.read_text(encoding="utf-8"))
                result = queue.submit(args.job, document, args.event_id, args.max_steps, args.defer)
            elif args.command == "message":
                result = queue.enqueue(args.job, args.id or uuid4().hex, {"kind": "message", "text": args.text})
            elif args.command == "enqueue":
                body = json.loads(args.file.read_text(encoding="utf-8"))
                result = queue.enqueue(args.job, body["id"], body)
            elif args.command == "retry":
                result = queue.retry(args.job)
            else:
                result = queue.status(args.job)
            emit(result)
        return 0
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError, KeyError, sqlite3.Error, RuntimeChanged) as error:
        LOG.error("%s", error)
        if sys.stderr is not None and args.log:
            print(error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
