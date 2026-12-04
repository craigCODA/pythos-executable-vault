import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch
from xml.etree import ElementTree

from pulse_windows import SOURCE, capture_events, parse_events, task_xml


class WindowsPulseTests(unittest.TestCase):
    def test_event_has_a_stable_id_and_only_keeps_system_metadata(self):
        xml = b"""<Events><Event xmlns="http://schemas.microsoft.com/win/2004/08/events/event">
          <System><Provider Name="Microsoft-Windows-Kernel-General"/><EventID>12</EventID>
            <TimeCreated SystemTime="2026-11-24T10:12:13Z"/><EventRecordID>41</EventRecordID></System>
          <EventData><Data>Additional log details</Data></EventData>
        </Event><Event><System><Provider Name="Unrelated"/><EventID>12</EventID></System></Event></Events>"""
        [event] = parse_events(xml)
        self.assertEqual(event, {
            "kind": "system", "name": "startup", "record_id": 41, "at": "2026-11-24T10:12:13Z",
            "id": "windows:System:41:2026-11-24T10:12:13Z",
        })
        self.assertEqual(parse_events(b""), [])

    def test_capture_recovers_when_the_event_log_counter_resets(self):
        queue = Mock()
        queue.checkpoint.return_value = 246
        queue.runtime.version = "0123456789abcdef"
        event = {"id": "windows:System:2:2026-11-24T10:12:13Z", "record_id": 2, "kind": "system"}
        with patch("pulse_windows.system_records", side_effect=[[], [event], [event]]) as records:
            capture_events(queue)
        self.assertEqual(records.call_args_list, [call(246), call(None), call(0)])
        queue.intake.assert_called_once_with(SOURCE, 246, 2, "windows-system-0123456789abcdef", [event])

    def test_task_runs_hidden_with_a_current_user_logon_trigger(self):
        root = Path(__file__).resolve().parents[1]
        xml = ElementTree.fromstring(task_xml("S-1-5-21-10", root / "pythonw.exe", root))
        self.assertEqual(xml.findtext(".//{*}LogonTrigger/{*}UserId"), "S-1-5-21-10")
        self.assertEqual(xml.findtext(".//{*}Principal/{*}LogonType"), "InteractiveToken")
        self.assertEqual(xml.findtext(".//{*}RunLevel"), "LeastPrivilege")
        self.assertTrue(xml.findtext(".//{*}Command").endswith("pythonw.exe"))
        self.assertIn("--windows-events", xml.findtext(".//{*}Arguments"))
        self.assertEqual(xml.findtext(".//{*}MultipleInstancesPolicy"), "IgnoreNew")


if __name__ == "__main__":
    unittest.main()
