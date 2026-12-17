"""Generate disabled Windows Task Scheduler XML previews; never register tasks."""

import argparse
from datetime import datetime
from pathlib import Path, PureWindowsPath
import re
from subprocess import list2cmdline
import xml.etree.ElementTree as ET


TASKS = ("fixtures", "predict", "results", "quality", "evaluate", "sync")
NAME_PREFIX = "Football-RC050-Phase2-"
SCHEMA = "http://schemas.microsoft.com/windows/2004/02/mit/task"
MAX_INTERVAL_MINUTES = 31 * 24 * 60


def windows_path(value: str, *, file: bool = False) -> PureWindowsPath:
    literal = value.replace("/", "\\")
    path = PureWindowsPath(literal)
    if not path.is_absolute() or literal.startswith(("\\\\?\\", "\\\\.\\")):
        raise argparse.ArgumentTypeError("use an absolute drive or UNC Windows path")
    is_unc = path.drive.startswith("\\\\")
    if not is_unc and not re.fullmatch(r"[a-zA-Z]:", path.drive):
        raise argparse.ArgumentTypeError("invalid Windows drive")

    # Task Scheduler can expand %VAR% even without a shell. Only accept literal
    # paths, and reject components that Windows would silently reinterpret.
    for part in literal[2 if is_unc else 3:].split("\\"):
        if part.endswith((".", " ")) or re.search(
            r'[%<>:"|?*\x00-\x1f\ud800-\udfff\ufffe\uffff]', part
        ):
            raise argparse.ArgumentTypeError("use a literal Windows path without substitutions")
    if file and (len(path.parts) < 2 or literal.endswith("\\")):
        raise argparse.ArgumentTypeError("use a Windows file path, not a directory")
    return path


def python_exe(value: str) -> PureWindowsPath:
    path = windows_path(value, file=True)
    if path.suffix.lower() != ".exe":
        raise argparse.ArgumentTypeError("use the full path of the approved Python .exe")
    return path


def account_sid(value: str) -> str:
    match = re.fullmatch(r"[Ss]-1-([0-9]{1,15})((?:-[0-9]{1,10}){1,15})", value)
    if (
        not match
        or int(match[1]) >= 2**48
        or any(int(part) >= 2**32 for part in match[2][1:].split("-"))
    ):
        raise argparse.ArgumentTypeError("use a Windows account SID (such as S-1-5-21-…)")
    return value


def start_boundary(value: str) -> str:
    if re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
        r"(?:Z|[+-](?:(?:0[0-9]|1[0-3]):[0-5][0-9]|14:00))",
        value,
    ):
        try:
            datetime.fromisoformat(value)
            return value
        except ValueError:
            pass
    raise argparse.ArgumentTypeError("use YYYY-MM-DDTHH:MM:SS with Z or an explicit UTC offset")


def interval_minutes(value: str) -> int:
    try:
        minutes = int(value)
    except ValueError:
        minutes = 0
    if not 1 <= minutes <= MAX_INTERVAL_MINUTES:
        raise argparse.ArgumentTypeError(f"use whole minutes in 1..{MAX_INTERVAL_MINUTES}")
    return minutes


def task_xml(task: str, sid: str, options: argparse.Namespace) -> bytes:
    def element(parent: ET.Element, tag: str, text: str) -> None:
        ET.SubElement(parent, tag).text = text

    root = ET.Element("Task", {"version": "1.3", "xmlns": SCHEMA})
    info = ET.SubElement(root, "RegistrationInfo")
    element(info, "URI", "\\" + NAME_PREFIX + task)
    element(info, "Description", f"Football Predictor 0.5.0-RC shadow Phase 2: {task}")

    trigger = ET.SubElement(ET.SubElement(root, "Triggers"), "TimeTrigger")
    element(trigger, "StartBoundary", options.start_boundary)
    repetition = ET.SubElement(trigger, "Repetition")
    element(repetition, "Interval", f"PT{getattr(options, task + '_minutes')}M")
    # With no Duration, this trigger repeats indefinitely once the task is enabled.

    principal = ET.SubElement(ET.SubElement(root, "Principals"), "Principal", id="Runner")
    element(principal, "UserId", sid)
    element(principal, "LogonType", options.logon_type)
    element(principal, "RunLevel", "LeastPrivilege")

    settings = ET.SubElement(root, "Settings")
    element(settings, "Enabled", "false")
    element(settings, "MultipleInstancesPolicy", "IgnoreNew")
    element(settings, "StartWhenAvailable", "true")
    restart = ET.SubElement(settings, "RestartOnFailure")
    element(restart, "Interval", "PT5M")
    element(restart, "Count", "3")

    action = ET.SubElement(ET.SubElement(root, "Actions", Context="Runner"), "Exec")
    script = options.app_dir / "scripts" / "v050_rc_phase2.py"
    args = [str(script), "run-task", "--registration", str(options.registration), "--task", task]
    element(action, "Command", str(options.python_exe))
    element(action, "Arguments", list2cmdline(args))
    element(action, "WorkingDirectory", str(options.app_dir))
    ET.indent(root, space="  ")
    return ET.tostring(root, encoding="utf-16", xml_declaration=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--python-exe", required=True, type=python_exe)
    parser.add_argument("--app-dir", required=True, type=windows_path)
    parser.add_argument("--registration", required=True, type=lambda s: windows_path(s, file=True))
    parser.add_argument("--principal-sid", type=account_sid, help="common Windows user SID")
    parser.add_argument("--logon-type", choices=("InteractiveToken", "S4U"),
                        default="InteractiveToken")
    parser.add_argument("--start-boundary", required=True, type=start_boundary)
    for task in TASKS:
        parser.add_argument(f"--{task}-minutes", required=True, type=interval_minutes)
        parser.add_argument(f"--{task}-sid", type=account_sid, help="override the common SID")
    parser.add_argument("--output-dir", required=True, type=Path,
                        help="new local directory for the six disabled XML files")
    options = parser.parse_args(argv)

    for path in (options.python_exe, options.app_dir):
        if len(str(path)) > 260:
            parser.error("Task Scheduler Command and WorkingDirectory paths cannot exceed 260 characters")
    previews = {}
    for task in TASKS:
        sid = getattr(options, task + "_sid") or options.principal_sid
        if not sid:
            parser.error(f"provide --principal-sid or --{task}-sid for {task}")
        previews[NAME_PREFIX + task + ".xml"] = task_xml(task, sid, options)
    try:
        options.output_dir.mkdir()
        for name, xml in previews.items():
            with (options.output_dir / name).open("xb") as file:
                file.write(xml)
    except OSError as exc:
        parser.error(f"could not write XML previews: {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
