"""Linux native entry and installer custody; no package/release authentication claim."""

import os
import select
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from tools.web_shell.linux.launcher import install_launcher

_HARNESS = r"""
#include "application_guard.h"
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
extern int __real_fsync(int);
static int sync_count;
int __wrap_fsync(int descriptor) {
    const char *fault = getenv("BRANE_TEST_FAIL_FSYNC");
    if (fault && ++sync_count == atoi(fault)) { errno = EIO; return -1; }
    return __real_fsync(descriptor);
}
int main(int argc, char **argv) {
    if (argc != 5) return 2;
    int retained[4];
    const char *app = argv[1], *update = argv[3], *intent = argv[4];
    size_t size = strlen(intent);
    if (!strcmp(argv[2], "completed")) {
        printf("%d\n", branespace_application_update_completed(app, update, intent, size));
        return 0;
    }
    int result = branespace_application_update_guard(
        app, intent, size, !strcmp(argv[2], "resume"), retained);
    printf("%d\n", result); fflush(stdout);
    if (result != 1) return 0;
    int command;
    while ((command = getchar()) != EOF) {
        if (command == 'i') result = branespace_application_update_guard_current(
            app, intent, size, retained);
        else if (command == 'c') result = branespace_application_update_complete(
            app, update, intent, size, retained);
        else if (command == 'q') break;
        else continue;
        printf("%d\n", result); fflush(stdout);
    }
    for (int i = 0; i < 4; i++) if (retained[i] >= 0) close(retained[i]);
    return 0;
}
"""


@unittest.skipUnless(sys.platform == "linux", "Linux native application guard")
class LinuxApplicationGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        build = tempfile.TemporaryDirectory(prefix="brane-linux-guard-")
        cls.addClassCleanup(build.cleanup)
        root = Path(build.name).resolve()
        application = root / "build"
        application.mkdir(mode=0o700)
        install_launcher(application, workspace=root)
        cls.binary = application / "bin/branespace"
        harness = root / "harness.c"
        harness.write_text(_HARNESS)
        cls.guard = root / "guard"
        native = Path(__file__).resolve().parents[4] / "tools/web_shell/native"
        subprocess.run(
            [
                "/usr/bin/cc",
                "-std=c11",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-O2",
                "-Wl,--wrap=fsync",
                "-I",
                str(native),
                str(native / "application_guard.c"),
                str(harness),
                "-o",
                str(cls.guard),
            ],
            check=True,
            capture_output=True,
            timeout=30,
        )

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.app = self.root / "Branespace user's application"
        self.binaries = self.app / "bin"
        self.binaries.mkdir(parents=True)
        for name in ("branespace", "branespace-desktop"):
            target = self.binaries / name
            shutil.copyfile(self.binary, target)
            target.chmod(0o700)
        self.python = self.app / "runtime/bin/python3.14"
        self.python.parent.mkdir(parents=True)
        self.python.write_text('#!/bin/sh\nprintf "RUNTIME\\n"\nexec /bin/cat\n')
        self.python.chmod(0o700)
        desktop = self.app / "desktop/desktop_ui.py"
        desktop.parent.mkdir()
        desktop.write_text("# Disposable interpreter fixture does not read this file.\n")
        self.marker = self.root / f".{self.app.name}.branespace-update-pending"
        self.update = str(uuid4())
        self.intent = '{"disposable_exact_intent":"' + self.update + '"}\n'
        self.receipt = self.root / f".{self.app.name}.branespace-update-completed-{self.update}"
        self.environment = {"PATH": "/usr/bin:/bin"}

    def close_process(self, process):
        if process.poll() is None:
            process.kill()
        process.communicate(timeout=5)

    def read_line(self, process):
        self.assertTrue(select.select([process.stdout], [], [], 5)[0], "native reply timed out")
        return process.stdout.readline().decode().rstrip("\n")

    def start_guard(
        self, *, mode="begin", intent=None, expected=1, application=None, fail_sync=None
    ):
        environment = self.environment.copy()
        if fail_sync is not None:
            environment["BRANE_TEST_FAIL_FSYNC"] = str(fail_sync)
        process = subprocess.Popen(
            [
                str(self.guard),
                str(application or self.app),
                mode,
                self.update,
                intent or self.intent,
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=environment,
        )
        self.addCleanup(self.close_process, process)
        self.assertEqual(self.read_line(process), str(expected))
        if expected != 1:
            self.assertEqual(process.wait(timeout=5), 0)
        return process

    def command(self, process, command):
        process.stdin.write(command.encode())
        process.stdin.flush()
        return self.read_line(process)

    def completed(self, *, intent=None):
        result = subprocess.run(
            [str(self.guard), str(self.app), "completed", self.update, intent or self.intent],
            capture_output=True,
            check=True,
            timeout=5,
        )
        return result.stdout.strip()

    def assert_entry_held(self):
        for name in ("branespace", "branespace-desktop"):
            with self.subTest(entry=name):
                result = subprocess.run(
                    [str(self.binaries / name)],
                    input=b"",
                    capture_output=True,
                    env=self.environment,
                    timeout=5,
                )
                self.assertEqual((result.returncode, result.stdout), (126, b""))
                self.assertIn(b"update is unfinished", result.stderr)

    def test_each_running_entry_prevents_guard_and_pending_publication(self):
        for name in ("branespace", "branespace-desktop"):
            with self.subTest(entry=name):
                process = subprocess.Popen(
                    [str(self.binaries / name)],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    env=self.environment,
                )
                try:
                    self.assertEqual(self.read_line(process), "RUNTIME")
                    self.start_guard(expected=-2)
                    self.assertFalse(self.marker.exists())
                finally:
                    self.close_process(process)
        guard = self.start_guard()
        self.assertEqual(self.command(guard, "i"), "1")
        self.assert_entry_held()

    def test_interrupted_guard_keeps_starts_blocked_and_only_exact_resume_completes(self):
        guard = self.start_guard()
        self.assertEqual(self.marker.read_text(), self.intent)
        self.assertEqual(self.marker.stat().st_mode & 0o7777, 0o600)
        self.assert_entry_held()
        self.start_guard(mode="resume", expected=-2)
        self.close_process(guard)
        self.assert_entry_held()
        self.start_guard(expected=-3)
        self.start_guard(mode="resume", intent=self.intent + " ", expected=-3)
        resumed = self.start_guard(mode="resume")
        self.assertEqual(self.command(resumed, "c"), "1")
        self.assertFalse(self.marker.exists())
        self.assertEqual(self.receipt.read_text(), self.intent)
        self.assertEqual(self.completed(), b"1")
        self.assertEqual(self.completed(intent=self.intent + " "), b"0")
        self.close_process(resumed)
        for name in ("branespace", "branespace-desktop"):
            result = subprocess.run(
                [str(self.binaries / name)], input=b"", capture_output=True, timeout=5
            )
            self.assertEqual((result.returncode, result.stdout), (0, b"RUNTIME\n"))
        later = self.start_guard()
        self.assertEqual(self.completed(), b"0")
        self.close_process(later)

    def test_pending_survives_application_replacement_and_incomplete_unpack(self):
        guard = self.start_guard()
        retained = self.root / "old application"
        self.app.rename(retained)
        self.close_process(guard)
        # Repair custody needs the retained intent, not Python/launchers that
        # an interrupted package replacement may have removed.
        resumed = self.start_guard(mode="resume")
        self.assertEqual(self.command(resumed, "i"), "1")
        shutil.copytree(retained, self.app)
        self.assert_entry_held()
        # Candidate validation belongs to the owning installer; this harness
        # only exercises its native operational-custody primitive.
        self.assertEqual(self.command(resumed, "c"), "1")
        self.assertEqual(self.completed(), b"1")

    def test_changed_pending_inode_or_bytes_cannot_be_completed(self):
        for change in ("inode", "bytes"):
            with self.subTest(change=change):
                guard = self.start_guard()
                if change == "inode":
                    self.marker.rename(self.root / "retained-intent")
                self.marker.write_text("different intent")
                self.marker.chmod(0o600)
                self.assertEqual(self.command(guard, "i"), "0")
                self.assertEqual(self.command(guard, "c"), "0")
                self.assertFalse(self.receipt.exists())
                self.assert_entry_held()
                self.close_process(guard)
                self.marker.unlink()

    def test_partial_or_unsafe_pending_records_are_never_rewritten(self):
        for kind in ("empty", "partial", "symlink", "hardlink", "writable"):
            with self.subTest(kind=kind):
                other = self.root / "other"
                if kind == "symlink":
                    self.marker.symlink_to(other)
                else:
                    self.marker.write_text(
                        ""
                        if kind == "empty"
                        else self.intent[:5]
                        if kind == "partial"
                        else self.intent
                    )
                    self.marker.chmod(0o600 if kind != "writable" else 0o660)
                    if kind == "hardlink":
                        os.link(self.marker, other)
                before = self.marker.lstat()
                self.start_guard(expected=-3)
                self.start_guard(mode="resume", expected=-1 if kind == "symlink" else -3)
                self.assertEqual(self.marker.lstat().st_ino, before.st_ino)
                self.assert_entry_held()
                self.marker.unlink()
                if other.exists():
                    other.unlink()

    def test_existing_changed_receipt_keeps_pending_hold(self):
        guard = self.start_guard()
        self.receipt.write_text("another operation")
        self.receipt.chmod(0o600)
        self.assertEqual(self.command(guard, "c"), "0")
        self.assertEqual(self.receipt.read_text(), "another operation")
        self.assert_entry_held()
        self.assertEqual(self.completed(), b"0")

    def test_sync_failure_preserves_hold_or_reports_only_existing_completion(self):
        self.start_guard(expected=-1, fail_sync=1)
        self.assertEqual(self.marker.read_text(), self.intent)
        self.assert_entry_held()
        for fail_sync in (3, 4, 5):
            with self.subTest(fsync_call=fail_sync):
                guard = self.start_guard(mode="resume", fail_sync=fail_sync)
                self.assertEqual(self.command(guard, "c"), "0")
                self.assertEqual(self.receipt.read_text(), self.intent)
                self.assertEqual(self.marker.exists(), fail_sync < 5)
                self.assertEqual(self.completed(), b"0" if fail_sync < 5 else b"1")
                if fail_sync < 5:
                    self.assert_entry_held()
                self.close_process(guard)

    def test_unsafe_program_inputs_and_parent_cannot_begin(self):
        for target in (self.root, self.app, self.binaries, self.binaries / "branespace"):
            with self.subTest(writable=target.name):
                before = target.stat().st_mode & 0o7777
                try:
                    target.chmod(before | 0o020)
                    self.start_guard(expected=-1)
                    self.assertFalse(self.marker.exists())
                finally:
                    target.chmod(before)
        cli = self.binaries / "branespace"
        copy = self.root / "retained cli"
        cli.rename(copy)
        try:
            for kind in ("symlink", "hardlink"):
                with self.subTest(kind=kind):
                    if kind == "symlink":
                        cli.symlink_to(copy)
                    else:
                        os.link(copy, cli)
                    self.start_guard(expected=-1)
                    self.assertFalse(self.marker.exists())
                    cli.unlink()
        finally:
            copy.rename(cli)
        linked = self.root / "linked application"
        linked.symlink_to(self.app)
        self.start_guard(application=linked, expected=-1)
        self.assertFalse(self.marker.exists())
