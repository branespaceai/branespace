"""Shared reviewed-update scenarios for disposable installed APT and DNF fixtures."""

import hashlib
import subprocess
import sys
from pathlib import Path


def write_metadata(case, label):
    record = case.candidate / "release/shell-compatibility.json"
    record.parent.mkdir(exist_ok=True)
    record.write_bytes(f'{{"disposable_compatibility":"{label}"}}\n'.encode())
    configuration = case.application / "distribution.json"
    configuration.write_bytes(f'{{"disposable_distribution":"{label}"}}\n'.encode())
    configuration.chmod(0o644)
    return record, configuration


def offer(owner, name, version, package, metadata):
    digests = [hashlib.sha256(path.read_bytes()).hexdigest() for path in (package, *metadata)]
    return ["v1", owner, name, version, *digests]


def _check_completed(case):
    update_id, journal = case.new_attempt()
    case.assertEqual((journal / "state").read_text(), "completed\n")
    case.assertEqual((case.application / "version").read_text(), "2")
    for uid in (10001, 65534):
        case.probe("verify:" + update_id + ":completed", uid=uid)


def check_desktop_update(case, selection, authentication):
    protocol, owner, _, version, *digests = selection
    arguments = [
        str(case.application / "bin/branespace"),
        "--branespace-reviewed-update",
        owner,
        version,
        *digests,
        "1",
        "1",
        protocol,
    ]
    for position, value in ((2, "shell"), (3, "2;id"), (4, "bad"), (6, "0" * 64), (9, "v2")):
        invalid = arguments.copy()
        invalid[position] = value
        case.run_command(*invalid, success=False)
        case.assertFalse(case.pending.exists())
        case.assertEqual((case.application / "version").read_text(), "1")
    retained_authentication = authentication.with_name(authentication.name + ".retained")
    authentication.rename(retained_authentication)
    try:
        case.run_command(*arguments, success=False)
        case.assertFalse(case.pending.exists())
        case.assertEqual((case.application / "version").read_text(), "1")
    finally:
        retained_authentication.rename(authentication)
    desktop = subprocess.Popen(
        [sys.executable, "-I", "-B", "-c", "import time;time.sleep(30)"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    case.addCleanup(case.close, desktop)
    observed = Path(f"/proc/{desktop.pid}/stat").read_text()
    birth = observed[observed.rindex(")") + 2 :].split()[19]
    arguments[7:9] = [str(desktop.pid), birth]
    case.request()
    process = subprocess.Popen(
        arguments,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env={"PATH": "/usr/bin:/bin", "LD_LIBRARY_PATH": "/unused"},
    )
    case.addCleanup(case.close, process)
    case.assertEqual(
        case.line(process), "Branespace update: waiting for the desktop window to close."
    )
    case.assertIsNone(process.poll())
    case.assertFalse(case.pending.exists())
    case.assertEqual((case.application / "version").read_text(), "1")
    desktop.terminate()
    desktop.communicate(timeout=5)
    stdout, stderr = process.communicate(timeout=30)
    with case.log.open("ab") as stream:
        stream.write(stdout + stderr)
    case.assertEqual(process.returncode, 0, (stdout + stderr).decode())
    case.assertIn(b"The selected Branespace release is installed.", stdout)
    _check_completed(case)


def check_changed_offer(case, selection, command, target):
    owner, name = selection[1:3]
    other_owner, other_version, hold_marker = {
        "apt": ("dnf", "3", "under-hold"),
        "dnf": ("apt", "3-1", "pre-under-hold"),
    }[owner]
    reviewed = {"BRANESPACE_REVIEWED_UPDATE": "\n".join(selection)}
    before = {p.name: p.read_bytes() for p in case.registry.iterdir()}
    case.run_command(*command, "remove", name, success=False, environment=reviewed)
    case.assertFalse(case.pending.exists())
    case.assertEqual((case.application / "version").read_text(), "1")
    case.assertEqual(before, {p.name: p.read_bytes() for p in case.registry.iterdir()})
    case.assertIn("cannot remove the package", case.log.read_text())
    install = (*command, "install", target)
    for index, replacement in (
        (0, "v2"),
        (1, other_owner),
        (2, "other"),
        (3, other_version),
        (4, "0" * 64),
        (5, "0" * 64),
        (6, "0" * 64),
    ):
        changed = selection.copy()
        changed[index] = replacement
        with case.subTest(field=index):
            case.request()
            case.run_command(
                *install,
                success=False,
                environment={"BRANESPACE_REVIEWED_UPDATE": "\n".join(changed)},
            )
            update_id, journal = case.new_attempt(prepared=False)
            staged = case.candidates / update_id / "application"
            case.assertTrue(
                (staged / "release/shell-compatibility.json").is_file(),
                sorted(str(p.relative_to(staged)) for p in staged.rglob("*")),
            )
            case.assertFalse(journal.exists())
            case.assertFalse(case.pending.exists())
            case.assertFalse((case.workspace / hold_marker).exists())
            case.assertEqual((case.application / "version").read_text(), "1")
    case.assertIn("package selection changed", case.log.read_text())
    case.request()
    case.run_command(*install, environment=reviewed)
    _check_completed(case)
