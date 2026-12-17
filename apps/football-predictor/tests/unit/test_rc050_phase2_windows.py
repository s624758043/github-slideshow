import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
import xml.etree.ElementTree as ET


GENERATOR = (Path(__file__).resolve().parents[2] / "scripts" / "windows"
             / "rc050-phase2" / "generate_tasks.py")
NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
INTERVALS = {"fixtures": 15, "predict": 1, "results": 120, "quality": 30,
             "evaluate": 44640, "sync": 60}
PYTHON = r"C:\Approved Runtime & Tools\Scripts\python.exe"
APP = r"C:\Apps & Data\足球 predictor"
REGISTRATION = r"\\approved-host\study share\Owner's folder\phase 2 & 3.json"
SID = "S-1-5-21-111-222-333-1001"
SYNC_SID = "S-1-5-21-111-222-333-1002"
BOUNDARY = "2027-01-15T08:00:00+08:00"
AUTH_SHA = "e" * 64


class Phase2WindowsPreviewTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.preview = Path(tmp.name) / "previews"
        self.options = {
            "--python-exe": PYTHON,
            "--app-dir": APP,
            "--registration": REGISTRATION,
            "--principal-sid": SID,
            "--sync-sid": SYNC_SID,
            "--start-boundary": BOUNDARY,
            "--output-dir": str(self.preview),
            **{f"--{task}-minutes": str(interval) for task, interval in INTERVALS.items()},
        }

    def generate(self, overrides=None):
        options = self.options | (overrides or {})
        args = [item for pair in options.items() for item in pair]
        return subprocess.run(
            [sys.executable, str(GENERATOR), *args],
            env={**os.environ, "FOOTBALL_RC050_ENABLED": "1", "FOOTBALL_RC050_AUTH_SHA256": AUTH_SHA},
            capture_output=True,
            text=True,
            timeout=10,
        )

    def test_six_disabled_independent_actions_round_trip_as_xml(self):
        result = self.generate()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            {path.name for path in self.preview.iterdir()},
            {f"Football-RC050-Phase2-{task}.xml" for task in INTERVALS},
        )
        for task, minutes in INTERVALS.items():
            with self.subTest(task=task):
                name = f"Football-RC050-Phase2-{task}"
                raw = (self.preview / f"{name}.xml").read_text(encoding="utf-16")
                self.assertIn("&amp;", raw)
                self.assertNotIn("FOOTBALL_RC050_", raw)
                self.assertNotIn(AUTH_SHA, raw)
                root = ET.fromstring(raw)
                self.assertEqual(root.tag, f"{{{NS['t']}}}Task")

                def text(path):
                    return root.findtext("t:" + path.replace("/", "/t:"), namespaces=NS)

                self.assertEqual(text("RegistrationInfo/URI"), "\\" + name)
                self.assertEqual(text("Settings/Enabled"), "false")
                self.assertEqual(text("Settings/MultipleInstancesPolicy"), "IgnoreNew")
                self.assertEqual(text("Settings/StartWhenAvailable"), "true")
                self.assertEqual(text("Settings/RestartOnFailure/Interval"), "PT5M")
                self.assertEqual(text("Settings/RestartOnFailure/Count"), "3")
                triggers = root.find("t:Triggers", NS)
                self.assertEqual([el.tag for el in triggers], [f"{{{NS['t']}}}TimeTrigger"])
                self.assertEqual(text("Triggers/TimeTrigger/StartBoundary"), BOUNDARY)
                self.assertEqual(text("Triggers/TimeTrigger/Repetition/Interval"), f"PT{minutes}M")
                self.assertIsNone(text("Triggers/TimeTrigger/Repetition/Duration"))

                principal = root.find("t:Principals/t:Principal", NS)
                actions = root.find("t:Actions", NS)
                self.assertEqual(actions.attrib["Context"], principal.attrib["id"])
                self.assertEqual(text("Principals/Principal/UserId"), SYNC_SID if task == "sync" else SID)
                self.assertEqual(text("Principals/Principal/LogonType"), "InteractiveToken")
                self.assertEqual(text("Principals/Principal/RunLevel"), "LeastPrivilege")
                self.assertEqual([el.tag for el in actions], [f"{{{NS['t']}}}Exec"])
                self.assertEqual(text("Actions/Exec/Command"), PYTHON)
                self.assertEqual(text("Actions/Exec/WorkingDirectory"), APP)
                args = text("Actions/Exec/Arguments")
                self.assertEqual(
                    args,
                    f'"{APP}\\scripts\\v050_rc_phase2.py" run-task '
                    f'--registration "{REGISTRATION}" --task {task}',
                )
                self.assertNotIn(SID, args)
                self.assertNotIn(SYNC_SID, args)

    def test_s4u_is_explicit_and_never_enables_the_task(self):
        result = self.generate({"--logon-type": "S4U"})
        self.assertEqual(result.returncode, 0, result.stderr)
        for path in self.preview.glob("*.xml"):
            root = ET.parse(path).getroot()
            self.assertEqual(root.findtext("t:Principals/t:Principal/t:LogonType", namespaces=NS),
                             "S4U")
            self.assertEqual(root.findtext("t:Settings/t:Enabled", namespaces=NS), "false")

    def test_unsafe_inputs_are_not_interpreted_or_written(self):
        for flag, value in (
            ("--principal-sid", SID + '"><\\UserId> & exit'),
            ("--sync-sid", "S-1-5-4294967296"),
            ("--python-exe", r"python.exe"),
            ("--python-exe", r"C:\Bin\python.bat"),
            ("--app-dir", r"C:relative"),
            ("--app-dir", r"C:\%UNAPPROVED_APP%"),
            ("--app-dir", r"C:\Apps\..\Another App"),
            ("--registration", r"\root-relative.json"),
            ("--registration", "/etc/registration.json"),
            ("--registration", "C:\\shadow\\"),
            ("--registration", 'C:\\shadow\\" --task sync'),
            ("--start-boundary", "2027-02-30T00:00:00Z"),
            ("--start-boundary", "2027-01-15T08:00:00"),
            ("--fixtures-minutes", "0"),
            ("--evaluate-minutes", "44641"),
        ):
            with self.subTest(flag=flag, value=value):
                result = self.generate({flag: value})
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn(flag, result.stderr)
                self.assertFalse(self.preview.exists())

    def test_existing_preview_is_not_overwritten(self):
        self.preview.mkdir()
        existing = self.preview / "Football-RC050-Phase2-sync.xml"
        existing.write_text("existing", encoding="utf-8")
        result = self.generate()
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(existing.read_text(encoding="utf-8"), "existing")
        self.assertEqual(list(self.preview.iterdir()), [existing])


if __name__ == "__main__":
    unittest.main()
