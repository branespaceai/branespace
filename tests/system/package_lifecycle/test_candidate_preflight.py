"""Native package candidate inspection with real same-user SQLite persistence.

The disposable Linux runner supplies UID 65534 and a private /nonexistent tmpfs.
Opt-in macOS preflight uses the invoking sudo user with a disposable account-home
lookup. Portable runtime/release and loaded systemd readback are substituted;
native leases, UID drop, registrations and selected database checks are real.
"""

import hashlib
import os
import select
import shlex
import shutil
import signal
import subprocess
import sys
import time
from contextlib import suppress
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from .fixtures import NativePackageFixture


def _resources(application):
    return application / "Contents/Resources" if sys.platform == "darwin" else application


def candidate_fixture(application, operation, user=None):
    import pwd

    if user is None:
        assert sys.platform == "linux" and os.getuid() in {65534, 10001}
        return _candidate_fixture(application, operation)
    # Vendor candidates may be nested under their operation directory. Keep
    # the account-home substitution inside this exact disposable fixture tree.
    assert sys.platform == "darwin" and application != user.parent
    assert application.is_relative_to(user.parent) and not application.is_relative_to(user)
    account = pwd.getpwuid(os.getuid())
    assert os.getuid() == os.geteuid() == user.stat().st_uid != 0
    assert os.getgid() == os.getegid() == account.pw_gid
    isolated = pwd.struct_passwd((*account[:5], str(user), account[6]))
    with patch.object(pwd, "getpwuid", return_value=isolated):
        return _candidate_fixture(application, operation)


def _candidate_fixture(bundle, operation):
    import pwd

    from branespace.app.runtime.custody import direct_update, registration_update, registrations
    from branespace.app.runtime.desktop import application, launchd, runner, systemd
    from branespace.app.runtime.desktop.files import DesktopServiceError, read_json, write_bytes
    from branespace.app.runtime.desktop.selection import DesktopSelection, ServicePaths, load, save
    from branespace.app.runtime.storage.selection import initialize_selected_core
    from branespace.app.runtime.web_shell.processes import WebShellLaunchSpec
    from branespace.bootstrap.home.installed_runtime import (
        InstalledRuntimeMetadata,
        persist_installed_runtime_metadata,
    )

    assert os.getuid() == os.geteuid() != 0
    resources = _resources(bundle)
    user = Path(pwd.getpwuid(os.getuid()).pw_dir)
    suffix = (resources / "fixture-instance").read_text()
    home = user / ("candidate-instance-" + suffix)

    if operation.startswith("retirement-") or operation == "--package-owner-retirement":
        from .retirement_probe import exercise

        return exercise(resources, home, operation)

    def spec(root, selected_home, digest):
        return WebShellLaunchSpec(
            **{key: root / "release" / name for key, name in application.RELEASE_FILES.items()},
            expected_compatibility_record_sha256="sha256:" + digest * 64,
            plugin_source_roots=(root / "plugins",),
            app_home=selected_home,
        )

    if operation == "prepare":
        if (resources / "fixture-old-storage").exists():
            # Only the previous release's identity is synthetic. Its database,
            # admission receipts and subsequent code-only maintenance are real.
            with patch(
                "branespace.app.runtime.storage.selection._artifact_digest", return_value="0" * 64
            ):
                initialize_selected_core(home)
        else:
            initialize_selected_core(home)
        metadata = persist_installed_runtime_metadata(
            home,
            InstalledRuntimeMetadata.create(shell_port=49152).mark_initial_pairing_issued(),
        )
        paths = ServicePaths(home, user, sys.platform)
        paths.prepare()
        selected = DesktopSelection(
            spec(resources, home, "a"),
            metadata.installation_id,
            resources / "runtime/bin/python3.14",
        )
        save(paths, selected)
        manager = systemd if sys.platform == "linux" else launchd
        write_bytes(
            paths.unit if sys.platform == "linux" else paths.plist,
            manager.definition(paths, selected),
        )
        runner.record(paths, "stopped", attempts=[])
        shared = registrations.SharedPackageRegistration.for_selection(paths, selected)
        shared.prepare()
        shared.activate()
        return 0
    if operation in {"starting", "stopped"}:
        runner.record(ServicePaths(home, user, sys.platform), operation, attempts=[])
        return 0
    if operation.startswith("storage:"):
        from .test_transaction_repair import storage_probe

        return storage_probe(home, operation)
    if operation.startswith("verify:"):
        _, update_id, expected, *release = operation.split(":")
        assert len(release) <= 1
        release = release[0] if release else ("b" if expected in {"completed", "selected"} else "a")
        assert release in {"a", "b"}
        paths = ServicePaths(home, user, sys.platform)
        state = read_json(
            paths.directory.parent.parent / "package-updates" / update_id / "state.json"
        )
        assert state["phase"] == expected, state
        selected = load(paths)
        assert selected.spec.expected_compatibility_record_sha256 == "sha256:" + release * 64
        assert registration_update.registration_update_pending(paths) == (expected == "selected")
        if expected != "selected":
            shared = registrations.SharedPackageRegistration.for_selection(paths, selected)
            pending = bundle.parent / ("." + bundle.name + ".branespace-update-pending")
            if pending.exists():
                try:
                    shared.require_active()
                except DesktopServiceError as error:
                    assert (
                        expected in {"stopped", "backed_up"} and str(error) == "update_incomplete"
                    )
                else:
                    raise AssertionError("Global pending hold unexpectedly allowed inspection")
            else:
                shared.require_active()
        assert runner.read_state(paths)["state"] == "stopped"
        return 0
    repairing = operation.startswith("repair:")
    assert repairing or operation in {
        "--package-owner-preflight",
        "--package-owner-update",
        "--package-owner-repair",
    }
    assert not any(key in os.environ for key in ("PYTHONPATH", "BRANE_PRIVATE_SENTINEL"))
    if sys.platform == "linux":
        status = dict(
            line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines()
        )
        assert all(int(status[key], 16) == 0 for key in ("CapInh", "CapPrm", "CapEff", "CapAmb"))
    else:
        try:
            os.seteuid(0)
        except PermissionError:
            pass
        else:
            raise AssertionError("The candidate inspector retained root authority")
    sys.argv = ["candidate-fixture", operation, str(bundle)]
    mode = (resources / "fixture-mode").read_text()
    if mode == "inherited-descriptor":
        if sys.platform == "linux":
            forbidden = str(bundle.parent / "installer-private-fixture")
            for descriptor in Path("/proc/self/fd").iterdir():
                with suppress(FileNotFoundError):
                    assert os.readlink(descriptor) != forbidden
        else:
            import errno
            import fcntl

            for descriptor in range(200, 256):
                try:
                    fcntl.fcntl(descriptor, fcntl.F_GETFD)
                except OSError as error:
                    assert error.errno == errno.EBADF
                else:
                    raise AssertionError("Installer descriptor survived the UID drop")
    if mode == "pause":
        # Synthetic coordination between the test's root process and its child.
        # It is outside the production inspector and contains no application data.
        (home / "preflight-ready").write_bytes(b"")
        deadline = time.monotonic() + 5
        while not (home / "preflight-continue").exists():
            if time.monotonic() > deadline:
                raise RuntimeError("Fixture did not release candidate inspection")
            time.sleep(0.01)
    with (
        patch.object(application, "app_spec", side_effect=lambda root, home: spec(root, home, "b")),
        patch.object(
            direct_update,
            "verify_web_shell_release",
            side_effect=DesktopServiceError("invalid_app_bundle")
            if mode == "reject-release"
            else None,
        ),
        patch.object(registration_update, "verify_web_shell_release"),
        patch.object(
            systemd.SystemdUserService,
            "_state",
            autospec=True,
            side_effect=lambda service: {
                "LoadState": "loaded",
                "FragmentPath": str(service.paths.unit),
                "DropInPaths": "",
                "NeedDaemonReload": "no",
            },
        ),
        patch.object(
            systemd.SystemdUserService,
            "command",
            side_effect=AssertionError("Read-only inspection cannot change services"),
        ),
        patch.object(
            launchd.LaunchAgent,
            "command",
            side_effect=AssertionError("Read-only inspection cannot change services"),
        ),
    ):
        if repairing:
            from .test_package_repair import repair_fixture

            return repair_fixture(resources, home, operation)
        if operation in {"--package-owner-update", "--package-owner-repair"} and mode in {
            "slow-backup",
            "foreign-backup-pulse",
        }:
            from functools import partial

            from branespace.app.runtime.custody.direct_repair import _PackageOwnerRepair
            from branespace.app.runtime.custody.personal_backup import backup_liveness

            participant_type = (
                _PackageOwnerRepair
                if operation == "--package-owner-repair"
                else direct_update._PackageOwnerUpdate
            )
            original_backup, original_reply = (
                participant_type.backup,
                direct_update._owner_reply,
            )

            def delayed(participant):
                time.sleep(0.35)
                return original_backup(participant)

            def reply(stream, state, digest):
                if mode == "foreign-backup-pulse" and state == "backing_up":
                    digest = b"0" * 64
                return original_reply(stream, state, digest)

            with (
                patch.object(participant_type, "backup", delayed),
                patch.object(
                    direct_update, "backup_liveness", partial(backup_liveness, interval=0.02)
                ),
                patch.object(direct_update, "_owner_reply", reply),
            ):
                return direct_update._package_owner_update_main()
        if operation == "--package-owner-repair":
            from .test_transaction_repair import storage_fault

            with storage_fault(home, operation, mode):
                return direct_update._package_owner_update_main()
        if operation == "--package-owner-update":
            if mode == "storage-publication-error":
                from .test_transaction_repair import storage_fault

                with storage_fault(home, operation, mode):
                    return direct_update._package_owner_update_main()
            if (
                mode
                in {
                    "second-prepare-error",
                    "second-backup-error",
                    "second-publish-error",
                    "second-finish-error",
                }
                and os.getuid() == 65534
            ):
                with patch.object(
                    direct_update._PackageOwnerUpdate,
                    {
                        "second-prepare-error": "prepare",
                        "second-backup-error": "backup",
                        "second-publish-error": "publish",
                        "second-finish-error": "finish",
                    }[mode],
                    side_effect=RuntimeError("private fixture diagnostic"),
                ):
                    return direct_update._package_owner_update_main()
            if mode == "private-error":
                with patch.object(
                    direct_update._PackageOwnerUpdate,
                    "prepare",
                    side_effect=RuntimeError("private fixture diagnostic"),
                ):
                    return direct_update._package_owner_update_main()
            if mode in {"lost-stop-reply", "oversized-reply", "wrong-reply-binding"}:
                original = direct_update._owner_reply

                def lose_reply(stream, state, digest):
                    if mode == "lost-stop-reply" and state == "stopped":
                        os._exit(9)
                    if mode == "oversized-reply" and state == "inspected":
                        stream.sendall((1 << 31).to_bytes(4, "big"))
                        os._exit(9)
                    if mode == "wrong-reply-binding" and state == "inspected":
                        return original(stream, state, b"a" * 64)
                    return original(stream, state, digest)

                with patch.object(direct_update, "_owner_reply", side_effect=lose_reply):
                    return direct_update._package_owner_update_main()
            return direct_update._package_owner_update_main()
        return registrations._inspection_main()


class PackageCandidateFixture(NativePackageFixture):
    def setUp(self):
        import pwd

        super().setUp()
        self.candidate = self.root / ("candidate.app" if sys.platform == "darwin" else "candidate")
        shutil.copytree(self.application, self.candidate)
        source = Path(__file__).resolve().parents[3]
        if sys.platform == "darwin":
            self.owner_uid = int(os.environ.get("SUDO_UID", "0"))
            if self.owner_uid <= 0:
                self.skipTest("macOS fixture requires the invoking sudo user's UID")
            account = pwd.getpwuid(self.owner_uid)
            self.user = self.root / "user"
            self.user.mkdir(mode=0o700)
            os.chown(self.user, self.owner_uid, account.pw_gid)
        else:
            self.owner_uid, self.user = 65534, Path("/nonexistent")
            self.assertEqual(pwd.getpwuid(self.owner_uid).pw_dir, str(self.user))
            self.assertEqual(self.user.stat().st_uid, self.owner_uid)
        self.home = self.user / ("candidate-instance-" + self.root.name)
        owner_trace = ""
        if sys.platform == "darwin":
            # Preserve only Python stacks for disposable owner protocol children.
            # Native timeout and protocol behavior are unchanged.
            owner_trace = (
                "import faulthandler,os;"
                f"owner_path=Path({str(self.user)!r})/('candidate-owner-'+str(os.getpid())+'.stack');"
                "owner_trace=open(owner_path,'x') if sys.argv[2].startswith('--package-owner-') else None;"
                "faulthandler.dump_traceback_later(10,file=owner_trace) if owner_trace else None;"
            )
        self.fixture_driver = (
            f"import sys;from pathlib import Path;sys.path.insert(0,{str(source)!r});"
            + owner_trace
            + "from tests.system.package_lifecycle.test_candidate_preflight import candidate_fixture;"
            "raise SystemExit(candidate_fixture(Path(sys.argv[1]),sys.argv[2],"
            + (f"Path({str(self.user)!r})" if sys.platform == "darwin" else "None")
            + "))"
        )
        for bundle in (self.application, self.candidate):
            resources = _resources(bundle)
            runtime = resources / "runtime/bin"
            runtime.mkdir(parents=True, mode=0o755)
            for parent in (resources, resources / "runtime"):
                parent.chmod(0o755)
            wrapper = runtime / "python3.14"
            wrapper.write_text(
                "#!/bin/sh\nexec "
                + shlex.join([sys.executable, "-I", "-B", "-c", self.fixture_driver])
                + ' "$6" "$5"\n'
            )
            wrapper.chmod(0o755)
            (resources / "fixture-mode").write_text("accept")
            (resources / "fixture-instance").write_text(self.root.name)
            if getattr(self, "old_storage", False):
                (resources / "fixture-old-storage").write_text("previous artifact identity")
        self.probe("prepare")

    def cleanup_instance(self, uid):
        import pwd

        from branespace.app.runtime.desktop.selection import ServicePaths

        # Only synthetic fixture state: removing the home alone leaves a saved
        # startup consumer that correctly prevents later updates at the same path.
        user = self.user if sys.platform == "darwin" else Path(pwd.getpwuid(uid).pw_dir)
        if sys.platform == "darwin":
            self.assertEqual(user.parent, self.root)
        else:
            self.assertEqual(user, Path({65534: "/nonexistent", 10001: "/brane-second-user"}[uid]))
        home = user / ("candidate-instance-" + self.root.name)
        paths = ServicePaths(home, user, sys.platform)
        (paths.unit if sys.platform == "linux" else paths.plist).unlink(missing_ok=True)
        shutil.rmtree(paths.directory, ignore_errors=True)
        shutil.rmtree(home, ignore_errors=True)

    def probe(self, operation, *, uid=None, expected_returncode=0, resources=None):
        uid = self.owner_uid if uid is None else uid
        if operation == "prepare":
            self.addCleanup(self.cleanup_instance, uid)
        # Keep a fixture-only stack before a bounded child is killed. Captured
        # stderr is not included in TimeoutExpired's default unittest rendering.
        import pwd

        diagnostic_user = self.user if sys.platform == "darwin" else Path(pwd.getpwuid(uid).pw_dir)
        diagnostic = diagnostic_user / ("candidate-probe-" + str(uuid4()) + ".stack")
        driver = (
            "import faulthandler;"
            f"probe_trace=open({str(diagnostic)!r},'x');"
            "faulthandler.dump_traceback_later(10,file=probe_trace);" + self.fixture_driver
        )
        # Preparation initializes a fresh real database in a cold Python child.
        # Loaded hosted Intel runners can need more than 15s for required storage
        # imports. This is fixture setup, not the native update/control protocol.
        timeout_seconds = 30 if operation == "prepare" else 15
        try:
            result = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-B",
                    "-c",
                    driver,
                    str(resources or self.application),
                    operation,
                ],
                env={"PATH": "/usr/bin:/bin"},
                preexec_fn=self.as_user(uid),
                capture_output=True,
                timeout=timeout_seconds,
            )
        except subprocess.TimeoutExpired as error:
            stack = (
                diagnostic.read_text(errors="backslashreplace")
                if diagnostic.exists()
                else "No child stack captured"
            )
            errors = (error.stderr or b"")[-4000:].decode(errors="backslashreplace")
            self.fail(
                f"Candidate fixture {operation} exceeded {timeout_seconds} seconds.\n"
                f"{stack[-12000:]}\n{errors}"
            )
        finally:
            diagnostic.unlink(missing_ok=True)
        self.assertEqual(result.returncode, expected_returncode, result.stderr.decode())
        self.assertEqual((result.stdout, result.stderr), (b"", b""))

    def preflight(self, candidate=None, *, uid=0):
        return self.native(
            "preflight-owner", str(self.owner_uid), str(candidate or self.candidate), uid=uid
        )

    def observed(self):
        # Synthetic test fixtures only; production root code never reads these.
        roots = [
            self.home,
            self.registry,
            self.user / ("Library" if sys.platform == "darwin" else ".local"),
        ]
        return {
            str(path): hashlib.sha256(path.read_bytes()).hexdigest()
            for root in roots
            for path in root.rglob("*")
            if path.is_file() and path.stat().st_size
        }


class PackageCandidatePreflightTests(PackageCandidateFixture):
    macos_inventory = True

    def test_candidate_checks_real_selected_sqlite_without_mutating_the_instance(self):
        before = self.observed()
        self.assertEqual(self.preflight(), b"1\n")
        self.assertEqual(self.observed(), before)
        self.assertFalse(self.pending.exists())

    def test_candidate_release_rejection_precedes_any_instance_change(self):
        (_resources(self.candidate) / "fixture-mode").write_text("reject-release")
        before = self.observed()
        self.assertEqual(self.preflight(), b"-1\n")
        self.assertEqual(self.observed(), before)
        self.assertFalse(self.pending.exists())

    def test_unavailable_database_cannot_initialize_a_replacement(self):
        database = self.home / "data/branespace.sqlite3"
        database.rename(self.home / "data/retained.db")
        before = self.observed()
        self.assertEqual(self.preflight(), b"-1\n")
        self.assertEqual(self.observed(), before)
        self.assertFalse(database.exists())

    def test_uncertain_service_state_is_postponed_without_stop_or_repair(self):
        self.probe("starting")
        before = self.observed()
        self.assertEqual(self.preflight(), b"-1\n")
        self.assertEqual(self.observed(), before)
        self.assertFalse(self.pending.exists())

    def test_user_writable_candidate_files_are_rejected_before_code_execution(self):
        import pwd

        resources = _resources(self.candidate)
        for path in (resources / "fixture-mode", resources / "runtime/bin/python3.14"):
            with self.subTest(path=path.name):
                mode = path.stat().st_mode & 0o777
                path.chmod(mode | 0o020)
                self.assertEqual(self.preflight(), b"-1\n")
                path.chmod(mode)
                os.chown(path, self.owner_uid, pwd.getpwuid(self.owner_uid).pw_gid)
                self.assertEqual(self.preflight(), b"-1\n")
                os.chown(path, 0, 0)
        self.assertEqual(self.preflight(), b"1\n")

    def test_alias_overlap_and_ordinary_user_cannot_select_a_candidate(self):
        alias = self.root / "alias"
        alias.symlink_to(self.candidate, target_is_directory=True)
        for candidate in (alias, self.application, self.root, self.candidate / ".." / "candidate"):
            self.assertEqual(self.preflight(candidate), b"-1\n")
        self.assertEqual(self.preflight(uid=self.owner_uid), b"-1\n")
        self.assertFalse(self.pending.exists())

    def test_both_leases_span_inspection_and_changed_candidate_cannot_pass(self):
        import fcntl

        (_resources(self.candidate) / "fixture-mode").write_text("pause")
        child = subprocess.Popen(
            [
                str(self.command),
                "--branespace-package-consumers",
                "preflight-owner",
                str(self.owner_uid),
                str(self.candidate),
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={"PATH": "/usr/bin:/bin"},
        )
        try:
            deadline = time.monotonic() + 8
            while not (self.home / "preflight-ready").exists():
                self.assertIsNone(child.poll())
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.01)
            candidate_command = self.candidate / self.command.relative_to(self.application)
            for image in (self.command, candidate_command):
                with image.open("rb") as stream, self.assertRaises(BlockingIOError):
                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            (_resources(self.candidate) / "fixture-mode").write_text("changed")
            (self.home / "preflight-continue").touch()
            output, errors = child.communicate(timeout=15)
            self.assertEqual((child.returncode, output, errors), (0, b"-3\n", b""))
        finally:
            if child.poll() is None:
                child.kill()
                child.communicate(timeout=5)
        self.assertFalse(self.pending.exists())


# The C fixture is only the native installer's driver. It never opens a private
# home or performs file replacement. Root's test process replaces inert bytes
# separately while the production native guard holds the application.
OWNER_DRIVER = r"""
#define _GNU_SOURCE
#include "package_linux/owner_update.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
int main(int argc, char **argv) {
    if (argc != 8) return 2;
    struct brane_consumer_snapshot inventory;
    if (branespace_consumer_registry_freeze(argv[1], &inventory) != BRANE_CONSUMERS_OK) return 3;
    struct brane_package_update update = {argv[1], argv[2], argv[3], argv[4], argv[5], argv[6]};
    struct brane_owner_update session;
    int started = branespace_owner_update_start(&update, &inventory,
        (uid_t)strtoul(argv[7], NULL, 10), &session, 5000);
    printf("%d %d\n", started, session.phase); fflush(stdout);
    char command[96];
    while (started && fgets(command, sizeof(command), stdin)) {
        command[strcspn(command, "\n")] = 0;
        int result;
        if (!strcmp(command, "close")) break;
        if (!strcmp(command, "release")) {
            branespace_consumer_registry_release(&inventory); result = 1;
        } else {
            if (!strcmp(command, "wrong-binding")) {
                session.digest[0] = session.digest[0] == 'a' ? 'b' : 'a';
                strcpy(command, "prepare");
            }
            int timeout = 5000;
            if (!strcmp(command, "short-backup")) { strcpy(command, "backup"); timeout = 100; }
            result = branespace_owner_update_step(&session, command, timeout);
        }
        printf("%d %d\n", result, session.phase); fflush(stdout);
    }
    branespace_owner_update_close(&session);
    branespace_consumer_registry_release(&inventory);
    return 0;
}
"""


class PackageOwnerTransportTests(PackageCandidateFixture):
    macos_inventory = True

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        root = Path(cls.build.name) if sys.platform == "darwin" else cls.binary.parents[2]
        source = root / "owner-session.c"
        source.write_text(OWNER_DRIVER)
        cls.driver = root / "owner-session"
        tools = Path(__file__).resolve().parents[3] / "tools/web_shell"
        result = subprocess.run(
            [
                "/usr/bin/cc",
                "-std=c11",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-O2",
                "-I",
                str(tools),
                str(source),
                *[
                    str(tools / name)
                    for name in (
                        "package_linux/consumer_registry.c",
                        "package_linux/owner_inspection.c",
                        "package_linux/owner_update.c",
                        "linux/fingerprint.c",
                        "native/application_lease.c",
                        "native/application_guard.c",
                        "native/update_custody.c",
                    )
                ],
                "-o",
                str(cls.driver),
            ],
            capture_output=True,
            timeout=30,
        )
        if result.returncode:
            raise RuntimeError(result.stderr.decode())

    def setUp(self):
        super().setUp()
        (self.candidate / "version").write_text("candidate")
        self.assertEqual(self.change(None, "preparing"), b"1\n")
        self.assertEqual(self.change("preparing", "active"), b"1\n")
        self.foreign = self.raw("active")
        self.original = {path.name: path.read_bytes() for path in self.registry.iterdir()}
        private = self.root / "root-helper"
        private.mkdir(mode=0o700)
        self.helper = private / "BranespacePackageGuard"
        shutil.copyfile(self.command, self.helper)
        self.helper.chmod(0o500)

    def begin(self, *, mode="accept", owner=None, uid=None, preexec=None, pass_fds=()):
        from branespace.app.runtime.custody.application_guard import ApplicationUpdateIntent
        from branespace.app.runtime.desktop import bundles

        owner = owner or ("homebrew" if sys.platform == "darwin" else "apt")
        uid = self.owner_uid if uid is None else uid
        (_resources(self.candidate) / "fixture-mode").write_text(mode)
        records = sorted(
            self.original.values(), key=lambda raw: (int(raw.splitlines()[1]), raw.splitlines()[2])
        )
        self.intent = ApplicationUpdateIntent(
            self.application,
            owner,
            str(uuid4()),
            bundles.fingerprint(self.application),
            bundles.fingerprint(self.candidate),
            hashlib.sha256(b"branespace.package_consumers.v1\n" + b"".join(records)).hexdigest(),
        )
        process = subprocess.Popen(
            [
                str(self.driver),
                str(self.application),
                str(self.candidate),
                owner,
                self.intent.update_id,
                self.intent.previous_sha256,
                self.intent.candidate_sha256,
                str(uid),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={"PATH": "/usr/bin:/bin", "BRANE_PRIVATE_SENTINEL": "fixture-only"},
            preexec_fn=preexec,
            pass_fds=pass_fds,
            bufsize=0,
        )
        self.addCleanup(self.close, process)
        return process

    @staticmethod
    def close(process):
        if process.poll() is None:
            process.kill()
        process.communicate(timeout=5)

    def line(self, process, *, timeout=15):
        if not select.select([process.stdout], [], [], timeout)[0]:
            traces = sorted(self.user.glob("candidate-owner-*.stack"))[-4:]
            diagnostic = "\n".join(
                path.name + ":\n" + path.read_text(errors="backslashreplace")[-8000:]
                for path in traces
            )
            self.fail(
                f"Fixture deadline; native exit={process.poll()}.\n"
                + (diagnostic or "No disposable owner child stack was captured")
            )
        return process.stdout.readline().decode().strip()

    def phase(self, process, command):
        process.stdin.write(command.encode() + b"\n")
        process.stdin.flush()
        return self.line(process)

    def end(self, process):
        process.stdin.write(b"close\n")
        process.stdin.flush()
        stdout, stderr = process.communicate(timeout=10)
        self.assertEqual((process.returncode, stdout, stderr), (0, b"", b""))

    def test_native_session_completes_selected_database_and_private_registration(self):
        from .test_package_guard import NativeSharedPackageGuardTests as Guard

        process = self.begin(owner="homebrew" if sys.platform == "darwin" else "dnf")
        self.assertEqual(self.line(process), "1 1")
        self.assertEqual(self.phase(process, "publish"), "0 1")
        self.assertEqual(self.phase(process, "prepare"), "1 2")
        self.assertEqual(self.phase(process, "prepare"), "0 2")
        self.assertEqual(self.phase(process, "stop"), "1 3")
        self.assertEqual(self.phase(process, "cancel"), "0 3")
        guard = Guard.start(self)
        self.assertEqual(Guard.reply(self, guard), "held")
        self.assertEqual(self.phase(process, "publish"), "0 3")
        self.assertEqual(self.phase(process, "backup"), "1 7")
        self.assertEqual(self.phase(process, "backup"), "0 7")
        self.application.rename(self.root / "previous")
        shutil.copytree(self.candidate, self.application)
        self.assertEqual(self.phase(process, "publish"), "1 4")
        self.assertEqual(
            Guard.operation(self, guard, "verify_candidate"), "candidate_bytes_verified"
        )
        self.assertEqual(Guard.operation(self, guard, "complete_update"), "completed")
        self.assertEqual(guard.wait(timeout=5), 0)
        self.assertEqual(self.phase(process, "release"), "1 4")
        self.assertEqual(self.phase(process, "finish"), "1 5")
        self.assertEqual(self.phase(process, "finish"), "0 5")
        self.end(process)
        self.probe("verify:" + self.intent.update_id + ":completed")
        self.assertEqual(
            (self.registry / ("10001-" + self.registration)).read_bytes(), self.foreign
        )

    def reply(self, process):
        from .test_package_guard import NativeSharedPackageGuardTests as Guard

        return Guard.reply(self, process)

    def test_backup_liveness_extends_only_its_exact_native_idle_deadline(self):
        process = self.begin(mode="slow-backup")
        self.assertEqual(self.line(process), "1 1")
        self.assertEqual(self.phase(process, "prepare"), "1 2")
        self.assertEqual(self.phase(process, "stop"), "1 3")
        self.assertEqual(self.phase(process, "short-backup"), "1 7")
        self.assertEqual(self.phase(process, "short-backup"), "0 7")
        self.end(process)
        self.probe("verify:" + self.intent.update_id + ":backed_up")

    def test_foreign_backup_pulse_cannot_extend_wait_or_authorize_replacement(self):
        process = self.begin(mode="foreign-backup-pulse")
        self.assertEqual(self.line(process), "1 1")
        self.assertEqual(self.phase(process, "prepare"), "1 2")
        self.assertEqual(self.phase(process, "stop"), "1 3")
        self.assertEqual(self.phase(process, "short-backup"), "0 -1")
        self.assertEqual(self.phase(process, "backup"), "0 -1")
        self.end(process)
        from branespace.app.runtime.desktop.bundles import fingerprint

        self.assertEqual(fingerprint(self.application), self.intent.previous_sha256)

    def test_native_cancel_releases_the_private_participant_without_file_changes(self):
        process = self.begin()
        self.assertEqual(self.line(process), "1 1")
        self.assertEqual(self.phase(process, "prepare"), "1 2")
        self.assertEqual(self.phase(process, "cancel"), "1 6")
        self.end(process)
        self.probe("verify:" + self.intent.update_id + ":cancelled")
        self.assertEqual(
            {path.name: path.read_bytes() for path in self.registry.iterdir()}, self.original
        )
        self.assertFalse(self.pending.exists())

    def test_private_errors_return_only_a_closed_failure_without_replay(self):
        process = self.begin(mode="private-error")
        self.assertEqual(self.line(process), "1 1")
        self.assertEqual(self.phase(process, "prepare"), "0 -1")
        self.assertEqual(self.phase(process, "prepare"), "0 -1")
        self.end(process)
        self.probe("verify:" + self.intent.update_id + ":cancelled")

    def test_lost_stop_acknowledgement_is_never_dispatched_again(self):
        process = self.begin(mode="lost-stop-reply")
        self.assertEqual(self.line(process), "1 1")
        self.assertEqual(self.phase(process, "prepare"), "1 2")
        self.assertEqual(self.phase(process, "stop"), "0 -1")
        self.assertEqual(self.phase(process, "stop"), "0 -1")
        self.end(process)
        self.probe("verify:" + self.intent.update_id + ":stopped")
        self.assertFalse(self.pending.exists())

    def test_command_with_a_different_public_binding_cannot_prepare(self):
        process = self.begin()
        self.assertEqual(self.line(process), "1 1")
        self.assertEqual(self.phase(process, "wrong-binding"), "0 -1")
        self.end(process)
        self.probe("verify:" + self.intent.update_id + ":cancelled")

    def test_ordinary_peer_and_pipe_invocations_cannot_load_python(self):
        marker = self.home / "unexpected-python"
        wrapper = _resources(self.candidate) / "runtime/bin/python3.14"
        wrapper.write_text(f"#!/bin/sh\nprintf 'called' > '{marker}'\n")
        command = self.candidate / self.command.relative_to(self.application)
        actions = [
            "--branespace-package-owner-update",
            "--branespace-package-owner-repair",
            "--branespace-package-owner-retirement",
        ]
        for action in actions:
            for uid in (0, self.owner_uid):
                result = subprocess.run(
                    [str(command), action],
                    input=b"",
                    capture_output=True,
                    preexec_fn=self.as_user(uid),
                    timeout=5,
                )
                self.assertNotEqual(result.returncode, 0)
            # A Unix socket alone is insufficient; its creator is the same
            # ordinary user, not the native installation owner.
            result = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-B",
                    "-c",
                    "import socket,subprocess,sys;a,b=socket.socketpair();"
                    "p=subprocess.run([sys.argv[1],sys.argv[2]],"
                    "stdin=b,stdout=b,stderr=subprocess.PIPE,timeout=5);"
                    "raise SystemExit(0 if p.returncode else 1)",
                    str(command),
                    action,
                ],
                capture_output=True,
                preexec_fn=self.as_user(self.owner_uid),
                timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr.decode())
        self.assertFalse(marker.exists())

    def test_changed_candidate_is_rejected_before_phase_dispatch(self):
        process = self.begin()
        self.assertEqual(self.line(process), "1 1")
        (self.candidate / "version").write_text("changed")
        self.assertEqual(self.phase(process, "prepare"), "0 -1")
        self.end(process)
        self.probe("verify:" + self.intent.update_id + ":cancelled")
        self.assertFalse(self.pending.exists())

    def test_oversized_response_cannot_be_a_successful_handshake(self):
        process = self.begin(mode="oversized-reply")
        self.assertEqual(self.line(process), "0 -1")
        stdout, stderr = process.communicate(timeout=5)
        self.assertEqual((process.returncode, stdout, stderr), (0, b"", b""))
        self.assertFalse(self.pending.exists())

    def test_response_must_bind_the_entire_public_request(self):
        process = self.begin(mode="wrong-reply-binding")
        self.assertEqual(self.line(process), "0 -1")
        stdout, stderr = process.communicate(timeout=5)
        self.assertEqual((process.returncode, stdout, stderr), (0, b"", b""))
        self.probe("verify:" + self.intent.update_id + ":cancelled")

    def test_unowned_child_exit_signal_and_absent_owner_cannot_start_coordination(self):
        process = self.begin(preexec=lambda: signal.signal(signal.SIGCHLD, signal.SIG_IGN))
        self.assertEqual(self.line(process), "0 -1")
        self.assertEqual(process.wait(timeout=5), 0)
        for uid in (0, 10001, 99999):
            process = self.begin(uid=uid)
            self.assertEqual(self.line(process), "0 -1")
            self.assertEqual(process.wait(timeout=5), 0)
        self.assertEqual(
            {path.name: path.read_bytes() for path in self.registry.iterdir()}, self.original
        )

    def test_installer_descriptors_do_not_survive_the_native_privilege_drop(self):
        import fcntl

        sentinel = self.root / "installer-private-fixture"
        sentinel.write_bytes(b"inert fixture")
        sentinel.chmod(0o600)
        with sentinel.open("rb") as stream:
            descriptor = fcntl.fcntl(stream.fileno(), fcntl.F_DUPFD, 200)
        self.addCleanup(os.close, descriptor)
        process = self.begin(mode="inherited-descriptor", pass_fds=(descriptor,))
        self.assertEqual(self.line(process), "1 1")
        self.assertEqual(self.phase(process, "cancel"), "1 6")
        self.end(process)

    def test_native_disconnect_cancels_preparation_but_does_not_undo_a_stop(self):
        for stopped in (False, True):
            with self.subTest(stopped=stopped):
                process = self.begin()
                self.assertEqual(self.line(process), "1 1")
                self.assertEqual(self.phase(process, "prepare"), "1 2")
                if stopped:
                    self.assertEqual(self.phase(process, "stop"), "1 3")
                self.end(process)
                expected = "stopped" if stopped else "cancelled"
                self.probe("verify:" + self.intent.update_id + ":" + expected)
                self.assertFalse(self.pending.exists())
        self.assertFalse(list(self.home.rglob("*update*")))
