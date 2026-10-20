"""Actual POSIX UID/filesystem checks in disposable directories; no private homes."""

import hashlib
import os
import select
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

_SOURCE = r"""
#include "consumer_registry.h"
#include "application_guard.h"
#include "application_lease.h"
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
static int sync_count;
int brane_test_fsync(int fd) {
    const char *fault = getenv("BRANE_CONSUMER_FAIL_FSYNC");
    if (fault && ++sync_count == atoi(fault)) { errno = EIO; return -1; }
    return fsync(fd);
}
int main(int argc, char **argv) {
    if (argc < 3) return 2;
    if (!strcmp(argv[1], "foreign-record-access") && argc == 3) {
        int read_fd = open(argv[2], O_RDONLY);
        int read_denied = read_fd < 0 && errno == EACCES;
        if (read_fd >= 0) close(read_fd);
        int removed = unlink(argv[2]);
        int removal_denied = removed < 0 && (errno == EACCES || errno == EPERM);
        int write_fd = open(argv[2], O_WRONLY);
        int write_denied = write_fd < 0 && errno == EACCES;
        if (write_fd >= 0) close(write_fd);
        printf("%d %d %d\n", read_denied, removal_denied, write_denied);
        return 0;
    }
    if (!strcmp(argv[1], "lease") && argc == 3) {
        int fd = branespace_application_lease(argv[0], argv[2], 0);
        printf("%d\n", fd >= 3 ? 1 : fd); fflush(stdout);
        if (fd >= 3) { while (getchar() != 'q') {} close(fd); }
        return 0;
    }
    if (!strcmp(argv[1], "guard") && argc == 3) {
        struct brane_consumer_snapshot snapshot;
        int retained[4];
        int result = branespace_consumer_registry_freeze(argv[2], &snapshot);
        if (result == BRANE_CONSUMERS_OK)
            result = branespace_application_update_guard(argv[2], snapshot.sha256, 64, 0, retained);
        printf("%d\n", result); fflush(stdout);
        if (result == 1) {
            int byte;
            while ((byte = getchar()) != EOF && byte != 'q') {
                if (byte == 'r') {
                    branespace_consumer_registry_release(&snapshot);
                    printf("1\n"); fflush(stdout);
                }
            }
            for (int i = 0; i < 4; i++) close(retained[i]);
        }
        branespace_consumer_registry_release(&snapshot);
        return 0;
    }
    if (!strcmp(argv[1], "initialize") && argc == 3) {
        printf("%d\n", branespace_consumer_registry_initialize(argv[2]));
        return 0;
    }
    if (!strcmp(argv[1], "freeze") && argc == 3) {
        struct brane_consumer_snapshot snapshot;
        int result = branespace_consumer_registry_freeze(argv[2], &snapshot);
        printf("%d %zu %s\n", result, snapshot.count, snapshot.sha256); fflush(stdout);
        if (result != BRANE_CONSUMERS_OK) return 0;
        int byte;
        while ((byte = getchar()) != EOF && byte != 'q') {
            if (byte == 'c') { printf("%d\n", branespace_consumer_registry_current(&snapshot)); fflush(stdout); }
        }
        branespace_consumer_registry_release(&snapshot);
        return 0;
    }
    if ((!strcmp(argv[1], "change") || !strcmp(argv[1], "discard-pending")) && argc == 11) {
        struct brane_package_consumer before = {0}, after = {0};
        before.uid = after.uid = (uid_t)strtoul(argv[3], NULL, 10);
        snprintf(before.registration, sizeof(before.registration), "%s", argv[4]);
        snprintf(before.installation, sizeof(before.installation), "%s", argv[5]);
        snprintf(before.definition_sha256, sizeof(before.definition_sha256), "%s", argv[10]);
        after = before;
        snprintf(before.state, sizeof(before.state), "%s", argv[6]);
        snprintf(after.state, sizeof(after.state), "%s", argv[7]);
        snprintf(before.selection_sha256, sizeof(before.selection_sha256), "%s", argv[8]);
        snprintf(after.selection_sha256, sizeof(after.selection_sha256), "%s", argv[9]);
        int result = !strcmp(argv[1], "discard-pending")
            ? branespace_consumer_registry_discard_pending(argv[2], &after)
            : branespace_consumer_registry_change(argv[2],
                strcmp(argv[6], "-") ? &before : NULL, strcmp(argv[7], "-") ? &after : NULL);
        printf("%d\n", result);
        return 0;
    }
    return 2;
}
"""


@unittest.skipUnless(
    sys.platform in {"linux", "darwin"}
    and os.getuid() == 0
    and (
        sys.platform == "linux"
        or (sys.platform == "darwin" and os.environ.get("BRANESPACE_TEST_MACOS_PACKAGE") == "1")
    ),
    "isolated Linux container or opt-in disposable macOS root/UID fixture",
)
class LinuxConsumerRegistryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        build = tempfile.TemporaryDirectory(
            prefix="brane-consumer-native-",
            dir="/private/tmp" if sys.platform == "darwin" else None,
        )
        cls.addClassCleanup(build.cleanup)
        root = Path(build.name).resolve()
        root.chmod(0o755)
        harness = root / "harness.c"
        harness.write_text(_SOURCE)
        cls.binary = root / "registry-test"
        native = Path(__file__).resolve().parents[3] / "tools/web_shell/package_linux"
        objects = []
        for source in (
            native / "consumer_registry.c",
            native.parent / "native/application_guard.c",
            native.parent / "native/application_lease.c",
        ):
            output = root / (source.stem + ".o")
            subprocess.run(
                [
                    "/usr/bin/cc",
                    "-std=c11",
                    "-O2",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    "-Dfsync=brane_test_fsync",
                    "-c",
                    str(source),
                    "-o",
                    str(output),
                ],
                check=True,
                capture_output=True,
                timeout=30,
            )
            objects.append(str(output))
        subprocess.run(
            [
                "/usr/bin/cc",
                "-std=c11",
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-I",
                str(native),
                "-I",
                str(native.parent / "native"),
                *objects,
                str(harness),
                "-o",
                str(cls.binary),
            ],
            check=True,
            capture_output=True,
            timeout=30,
        )

    def setUp(self):
        self.root = Path(
            self.enterContext(
                tempfile.TemporaryDirectory(
                    dir="/private/tmp" if sys.platform == "darwin" else None
                )
            )
        ).resolve()
        self.root.chmod(0o755)
        self.application = self.root / (
            "Branespace-rd.app" if sys.platform == "darwin" else "branespace-rd"
        )
        self.application.mkdir(mode=0o755)
        self.registry = self.root / f".{self.application.name}.branespace-consumers"
        self.pending = self.root / f".{self.application.name}.branespace-update-pending"
        self.registration = "ai.branespace.desktop." + "a" * 24
        self.installation = str(uuid4())
        self.assertEqual(self.run_command("initialize"), "1")

    @staticmethod
    def as_user(uid):
        def enter():
            os.setgroups([])
            os.setgid(uid)
            os.setuid(uid)

        return enter

    def run_command(self, action, *arguments, uid=0, fault=None, application=None):
        environment = {"PATH": "/usr/bin:/bin"}
        if fault is not None:
            environment["BRANE_CONSUMER_FAIL_FSYNC"] = str(fault)
        result = subprocess.run(
            [str(self.binary), action, str(application or self.application), *map(str, arguments)],
            capture_output=True,
            text=True,
            timeout=5,
            env=environment,
            preexec_fn=self.as_user(uid) if uid else None,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def change(self, before, after, *, uid=10001, claimed_uid=None, old="1", new="1", **kwargs):
        return int(
            self.run_command(
                "change",
                uid if claimed_uid is None else claimed_uid,
                self.registration,
                self.installation,
                before,
                after,
                old * 64,
                new * 64,
                "2" * 64,
                uid=uid,
                **kwargs,
            )
        )

    def activate(self, uid=10001):
        self.assertEqual(self.change("-", "preparing", uid=uid), 1)
        self.assertEqual(self.change("preparing", "active", uid=uid), 1)

    def record(self, uid=10001):
        return self.registry / f"{uid}-{self.registration}"

    def read_line(self, process):
        self.assertTrue(select.select([process.stdout], [], [], 5)[0], "native inventory timed out")
        return process.stdout.readline().decode().strip()

    def stop(self, process):
        if process.poll() is None:
            process.kill()
        process.communicate(timeout=5)

    def freeze(self, expected=1, uid=0, application=None):
        process = subprocess.Popen(
            [str(self.binary), "freeze", str(application or self.application)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={"PATH": "/usr/bin:/bin"},
            preexec_fn=self.as_user(uid) if uid else None,
        )
        self.addCleanup(self.stop, process)
        values = self.read_line(process).split()
        self.assertEqual(int(values[0]), expected)
        if expected != 1:
            self.assertEqual(process.wait(timeout=5), 0)
        return process, values

    def current(self, process):
        process.stdin.write(b"c\n")
        process.stdin.flush()
        return self.read_line(process)

    def release(self, process):
        process.stdin.write(b"q\n")
        process.stdin.flush()
        self.assertEqual(process.wait(timeout=5), 0)

    def test_two_dormant_users_remain_counted_and_inventory_is_canonical(self):
        self.activate(10002)
        self.activate(10001)
        process, values = self.freeze()
        expected = (
            b"branespace.package_consumers.v1\n"
            + self.record().read_bytes()
            + self.record(10002).read_bytes()
        )
        self.assertEqual(values[1:], ["2", hashlib.sha256(expected).hexdigest()])
        self.assertEqual(self.current(process), "1")
        self.assertEqual(self.registry.stat().st_mode & 0o7777, 0o1777)
        self.assertEqual(self.record().stat().st_mode & 0o7777, 0o600)
        self.assertEqual(self.record().stat().st_uid, 10001)
        self.assertNotIn(str(self.root), self.record().read_text())

    def test_exclusive_snapshot_blocks_changes_until_released(self):
        self.activate()
        process, _ = self.freeze()
        self.assertEqual(self.change("active", "retiring"), -2)
        self.assertEqual(self.change("-", "preparing", uid=10002), -2)
        self.freeze(expected=-2)
        self.release(process)
        self.assertEqual(self.change("active", "retiring"), 1)

    def test_root_only_initialization_and_snapshot_no_root_user_records(self):
        self.assertEqual(self.run_command("initialize", uid=10001), "-1")
        self.freeze(expected=-1, uid=10001)
        self.assertEqual(self.change("-", "preparing", uid=0), -1)

    def test_other_user_cannot_change_remove_read_or_spoof_record(self):
        self.activate()
        self.assertEqual(self.change("active", "retiring", uid=10002, claimed_uid=10001), -1)
        observed = subprocess.run(
            [str(self.binary), "foreign-record-access", str(self.record())],
            preexec_fn=self.as_user(10002),
            capture_output=True,
            timeout=5,
        )
        self.assertEqual(observed.returncode, 0, observed.stderr)
        self.assertEqual(observed.stdout, b"1 1 1\n")
        self.freeze()

    def test_incomplete_registration_and_retirement_postpone(self):
        self.assertEqual(self.change("-", "active"), -1)
        self.assertEqual(self.change("-", "preparing"), 1)
        self.freeze(expected=-5)
        self.assertEqual(self.change("preparing", "active"), 1)
        self.assertEqual(self.change("active", "-"), -1)
        self.assertEqual(self.change("active", "retiring"), 1)
        self.freeze(expected=-5)
        self.assertEqual(self.change("retiring", "-"), 1)
        _, values = self.freeze()
        self.assertEqual(values[1], "0")

    def test_compare_and_set_preserves_newer_registration(self):
        self.activate()
        self.assertEqual(self.change("active", "active", new="3"), 1)
        self.assertEqual(self.change("active", "retiring", old="1"), -3)
        self.assertIn("3" * 64, self.record().read_text())
        self.freeze()

    def test_native_pending_marker_survives_process_exit_and_blocks_changes(self):
        self.activate()
        self.pending.write_text("owned-native-update-intent")
        self.pending.chmod(0o600)
        self.assertEqual(self.change("active", "retiring"), -4)
        self.assertEqual(self.run_command("initialize"), "-4")
        self.freeze(expected=-4)
        self.pending.unlink()
        self.pending.symlink_to(self.root / "missing")
        self.assertEqual(self.change("-", "preparing", uid=10002), -4)
        self.freeze(expected=-4)

    def test_partial_publication_blocks_inventory_and_is_not_replayed(self):
        self.assertEqual(self.change("-", "preparing", fault=1), -1)
        temporary = self.record().with_name(self.record().name + ".next")
        self.assertTrue(temporary.exists())
        self.assertFalse(self.record().exists())
        self.freeze(expected=-1)
        self.assertEqual(self.change("-", "preparing"), -5)
        self.assertTrue(temporary.exists())

    def test_discard_flush_failure_does_not_publish_or_claim_success(self):
        self.assertEqual(self.change("-", "preparing", fault=1), -1)
        arguments = (
            10001,
            self.registration,
            self.installation,
            "-",
            "preparing",
            "1" * 64,
            "1" * 64,
            "2" * 64,
        )
        self.assertEqual(self.run_command("discard-pending", *arguments, uid=10001, fault=1), "-1")
        self.assertEqual(list(self.registry.iterdir()), [])
        self.assertEqual(self.run_command("discard-pending", *arguments, uid=10001), "2")
        self.assertFalse(self.record().exists())

    def test_digest_detects_bypass_mutation_without_interpreting_content(self):
        self.activate()
        process, _ = self.freeze()
        # Host-native code can ignore advisory locks for its own record. The
        # package must recheck the captured snapshot and retain entrypoint custody.
        raw = self.record().read_bytes()
        self.record().write_bytes(raw.replace(b"1" * 64, b"3" * 64))
        self.assertEqual(self.current(process), "0")

    def test_invalid_custody_and_record_shapes_block_instead_of_disappearing(self):
        for kind in (
            "owner",
            "public",
            "hardlink",
            "symlink",
            "fifo",
            "directory",
            "unknown",
            "extra",
            "nul",
            "uid",
            "leading_zero",
        ):
            with self.subTest(kind=kind):
                self.activate()
                path = self.record()
                extra = None
                if kind == "owner":
                    os.chown(path, 10002, 10002)
                elif kind == "public":
                    path.chmod(0o644)
                elif kind == "hardlink":
                    extra = self.root / "hardlink"
                    os.link(path, extra)
                elif kind in {"symlink", "fifo", "directory"}:
                    path.unlink()
                    if kind == "symlink":
                        path.symlink_to(self.root / "missing")
                    elif kind == "fifo":
                        os.mkfifo(path, 0o600)
                    else:
                        path.mkdir()
                elif kind == "unknown":
                    extra = self.registry / "unexpected"
                    extra.write_text("Do not execute me")
                else:
                    raw = path.read_bytes()
                    if kind == "extra":
                        raw += b"command=/bin/false\n"
                    elif kind == "nul":
                        raw = raw[:-1] + b"\0\n"
                    elif kind == "uid":
                        raw = raw.replace(b"\n10001\n", b"\n10002\n")
                    elif kind == "leading_zero":
                        raw = raw.replace(b"\n10001\n", b"\n010001\n")
                    path.write_bytes(raw)
                self.freeze(expected=-1)
                if path.is_dir():
                    path.rmdir()
                else:
                    path.unlink()
                if extra is not None:
                    extra.unlink()

    def test_registry_or_parent_alias_and_permissions_are_rejected(self):
        self.registry.chmod(0o777)
        self.freeze(expected=-1)
        self.assertEqual(self.change("-", "preparing"), -1)
        self.assertEqual(self.run_command("initialize"), "-1")
        self.registry.chmod(0o1777)
        original = self.registry.with_name("original")
        self.registry.rename(original)
        self.registry.symlink_to(original, target_is_directory=True)
        self.freeze(expected=-1)
        self.registry.unlink()
        original.rename(self.registry)
        linked = self.root / "alias"
        linked.symlink_to(self.root, target_is_directory=True)
        self.freeze(expected=-1, application=linked / self.application.name)
        self.root.chmod(0o777)
        self.freeze(expected=-1)
        self.root.chmod(0o755)

    def test_replaced_registry_invalidates_retained_snapshot(self):
        self.activate()
        process, _ = self.freeze()
        self.registry.rename(self.registry.with_name("old-registry"))
        self.assertEqual(self.run_command("initialize"), "1")
        self.assertEqual(self.current(process), "0")

    @unittest.skipUnless(sys.platform == "darwin", "macOS administrator-owned Applications parent")
    def test_only_administrator_group_writable_parent_is_admitted(self):
        import grp

        self.root.chmod(0o775)
        os.chown(self.root, 0, 10001)
        self.freeze(expected=-1)
        os.chown(self.root, 0, grp.getgrnam("admin").gr_gid)
        process, _ = self.freeze()
        self.release(process)
        self.root.chmod(0o777)
        self.freeze(expected=-1)

    def test_existing_destination_is_not_overwritten_during_first_publication(self):
        self.activate()
        original = self.record().read_bytes()
        self.assertEqual(self.change("-", "preparing", new="3"), -3)
        self.assertEqual(self.record().read_bytes(), original)

    def test_record_limit_is_enforced_before_snapshot_authorizes_anything(self):
        self.activate()
        raw = self.record().read_text()
        for index in range(4096):
            registration = "ai.branespace.desktop." + f"{index:024x}"
            path = self.registry / f"10001-{registration}"
            path.write_text(raw.replace(self.registration, registration))
            os.chown(path, 10001, 10001)
            path.chmod(0o600)
        self.freeze(expected=-1)

    def test_final_namespace_flush_failure_remains_inspectable_without_replay(self):
        self.assertEqual(self.change("-", "preparing", fault=2), -1)
        self.assertTrue(self.record().exists())
        self.assertIn("preparing", self.record().read_text())
        self.freeze(expected=-5)
        self.assertEqual(self.change("-", "preparing"), -3)

    def test_inventory_handoff_to_native_guard_excludes_two_users_and_hook_gaps(self):
        self.activate(10001)
        self.activate(10002)
        names = (
            ("BranespaceCLI", "Branespace")
            if sys.platform == "darwin"
            else ("branespace", "branespace-desktop")
        )
        if sys.platform == "darwin":
            (self.application / "Contents").mkdir(mode=0o755)
        binaries = self.application / ("Contents/MacOS" if sys.platform == "darwin" else "bin")
        binaries.mkdir(mode=0o755)
        for name in names:
            shutil.copyfile(self.binary, binaries / name)
            (binaries / name).chmod(0o755)

        def start(action, expected, uid=0, executable=None):
            process = subprocess.Popen(
                [str(executable or self.binary), action, str(self.application)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env={"PATH": "/usr/bin:/bin"},
                preexec_fn=self.as_user(uid) if uid else None,
            )
            self.addCleanup(self.stop, process)
            self.assertEqual(self.read_line(process), str(expected))
            return process

        first = start("lease", 1, uid=10001, executable=binaries / names[0])
        second = start("lease", 1, uid=10002, executable=binaries / names[1])
        blocked = start("guard", -2)
        self.assertEqual(blocked.wait(timeout=5), 0)
        self.assertFalse(self.pending.exists())
        self.release(first)
        blocked = start("guard", -2)
        self.assertEqual(blocked.wait(timeout=5), 0)
        self.assertFalse(self.pending.exists())
        self.release(second)
        guard = start("guard", 1)
        self.assertTrue(self.pending.exists())
        guard.stdin.write(b"r\n")
        guard.stdin.flush()
        self.assertEqual(self.read_line(guard), "1")
        self.assertEqual(self.change("active", "retiring"), -4)
        self.release(guard)
        for uid in (10001, 10002):
            denied = start("lease", -2, uid=uid, executable=binaries / names[0])
            self.assertEqual(denied.wait(timeout=5), 0)
            self.assertEqual(self.change("active", "retiring", uid=uid), -4)
        self.freeze(expected=-4)


if __name__ == "__main__":
    unittest.main()
