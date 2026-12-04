import argparse
import csv
import json
import logging
import os
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree as XML

from vocabulary_links import ROOT


PROVIDERS = {
    ("Microsoft-Windows-Kernel-General", "12"): "startup",
    ("Microsoft-Windows-Power-Troubleshooter", "1"): "resume",
}
SOURCE = "windows:System"
LOG = logging.getLogger("raw-vault-pulse")


def parse_events(payload):
    if not payload.strip():
        return []
    try:
        document = XML.fromstring(payload)
    except XML.ParseError as error:
        raise ValueError("Windows returned an invalid event log response.") from error
    results = []
    for event in document.iterfind(".//{*}Event"):
        system = event.find("{*}System")
        if system is None:
            continue
        provider = system.find("{*}Provider")
        if provider is None:
            continue
        name = PROVIDERS.get((provider.get("Name"), system.findtext("{*}EventID")))
        if name is None:
            continue
        try:
            record = int(system.findtext("{*}EventRecordID", ""))
            when = system.find("{*}TimeCreated").attrib["SystemTime"]
        except (ValueError, AttributeError, KeyError) as error:
            raise ValueError("A Windows event is missing its record ID or timestamp.") from error
        results.append({"kind": "system", "name": name, "record_id": record, "at": when,
                        "id": f"{SOURCE}:{record}:{when}"})
    return sorted(results, key=lambda item: item["record_id"])


def system_records(previous):
    if os.name != "nt":
        raise ValueError("Windows event intake requires Windows.")
    providers = " or ".join(f"(Provider[@Name='{name}'] and EventID={code})" for name, code in PROVIDERS)
    limit_filter = f" and EventRecordID > {int(previous)}" if previous is not None else ""
    query = f"*[System[({providers}){limit_filter}]]"
    command = ["wevtutil.exe", "qe", "System", "/q:" + query, "/f:xml", "/e:Events",
               "/c:1" if previous is None else "/c:64",
               "/rd:true" if previous is None else "/rd:false"]
    try:
        result = subprocess.run(command, capture_output=True, timeout=10,
                                creationflags=subprocess.CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired as error:
        raise OSError("The Windows System event query timed out.") from error
    if result.returncode:
        raise OSError(result.stderr.decode(errors="replace").strip() or "The Windows System event query failed.")
    return parse_events(result.stdout)


def capture_events(queue):
    previous = queue.checkpoint(SOURCE)
    events = system_records(previous)
    if not events and previous is not None:
        latest = system_records(None)
        if latest and latest[0]["record_id"] < previous:
            events = system_records(0)
    if not events:
        return
    job = "windows-system-" + queue.runtime.version[:16]
    if queue.db.execute("SELECT 1 FROM jobs WHERE id = ?", (job,)).fetchone() is None:
        definition = json.loads((queue.runtime.root / "pulse-system.vault").read_text(encoding="utf-8"))
        queue.submit(job, definition, defer=True)
    if queue.intake(SOURCE, previous, events[-1]["record_id"], job, events):
        LOG.info("Received %s Windows System event(s).", len(events))


def add(parent, name, value):
    XML.SubElement(parent, name).text = value


def task_xml(sid, interpreter, root):
    task = XML.Element("Task", {"version": "1.2", "xmlns": "http://schemas.microsoft.com/windows/2004/02/mit/task"})
    registration = XML.SubElement(task, "RegistrationInfo")
    add(registration, "Description", "Resume Raw Vault work and receive Windows startup and wake events.")
    triggers = XML.SubElement(task, "Triggers")
    logon = XML.SubElement(triggers, "LogonTrigger")
    add(logon, "Enabled", "true")
    add(logon, "UserId", sid)
    principals = XML.SubElement(task, "Principals")
    principal = XML.SubElement(principals, "Principal", {"id": "Owner"})
    add(principal, "UserId", sid)
    add(principal, "LogonType", "InteractiveToken")
    add(principal, "RunLevel", "LeastPrivilege")
    settings = XML.SubElement(task, "Settings")
    add(settings, "MultipleInstancesPolicy", "IgnoreNew")
    add(settings, "DisallowStartIfOnBatteries", "false")
    add(settings, "StopIfGoingOnBatteries", "false")
    add(settings, "StartWhenAvailable", "true")
    add(settings, "ExecutionTimeLimit", "PT0S")
    restart = XML.SubElement(settings, "RestartOnFailure")
    add(restart, "Interval", "PT1M")
    add(restart, "Count", "3")
    actions = XML.SubElement(task, "Actions", {"Context": "Owner"})
    execution = XML.SubElement(actions, "Exec")
    add(execution, "Command", str(interpreter))
    arguments = ["-E", "-S", "-B", str(root / "scripts" / "pulse_runner.py"),
                 "--log", str(root / "runtime" / "pulse.log"), "run", "--watch", "--windows-events"]
    add(execution, "Arguments", subprocess.list2cmdline(arguments))
    add(execution, "WorkingDirectory", str(root))
    return XML.tostring(task, encoding="utf-16", xml_declaration=True)


def current_sid():
    result = subprocess.check_output(["whoami.exe", "/user", "/fo", "csv", "/nh"], text=True,
                                     creationflags=subprocess.CREATE_NO_WINDOW, timeout=10)
    (_, sid), = csv.reader(result.splitlines())
    return sid


def main():
    parser = argparse.ArgumentParser(description="Write the Raw Vault Windows logon task definition.")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        if os.name != "nt":
            raise ValueError("The logon task requires Windows.")
        interpreter = Path(sys.executable).with_name("pythonw.exe")
        if not interpreter.is_file():
            raise ValueError("This Python installation has no windowless interpreter.")
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_bytes(task_xml(current_sid(), interpreter, ROOT))
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        parser.exit(1, f"{error}\n")
    print(args.output.resolve())


if __name__ == "__main__":
    main()
