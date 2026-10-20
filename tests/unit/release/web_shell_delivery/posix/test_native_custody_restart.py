"""Native takeover into live Core/Shell processes on the retained listeners.

Release authentication is substituted with a synthetic fixture here; this tests
runtime adoption, not an authenticated candidate or an OS service-manager update.
"""

import base64
import hashlib
import http.client
import json
import os
import platform
import shlex
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from contextlib import suppress
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.app.runtime.custody import adoption, registration_update
from branespace.app.runtime.custody.receiver import receive_native_update_custody
from branespace.app.runtime.web_shell import processes, supervisor
from branespace.app.runtime.web_shell.control import (
    WebShellControlError,
    WebShellControlRequest,
    request_installed_runtime_control,
)
from branespace.app.runtime.web_shell.release_custody import (
    VerifiedWebShellRelease,
    WebShellReleaseError,
)
from branespace.bootstrap.home.installed_runtime import (
    InstalledRuntimeMetadata,
    load_installed_runtime_metadata,
    persist_installed_runtime_metadata,
)
from branespace.bootstrap.storage.runtime import personal_storage_maintenance
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from tests.unit.app.runtime.web_shell_supervisor_fixtures import _spec
from tests.unit.release.web_shell_delivery.posix import (
    test_native_application_guard as guard_fixture,
)
from tests.unit.release.web_shell_delivery.posix.fixtures import NativeApplicationGuardFixture
from tests.unit.release.web_shell_delivery.posix.test_native_custody_receiver import (
    NativeHolderFixture,
)
from tests.unit.release.web_shell_distribution.web_shell_fixtures import WebShellArtifactFixture


@unittest.skipUnless(sys.platform in {"darwin", "linux"}, "Native POSIX registration completion")
class NativeStoppedRegistrationTests(NativeApplicationGuardFixture, unittest.TestCase):
    def setUp(self):
        from branespace.app.runtime.desktop import launchd, systemd
        from branespace.app.runtime.desktop.files import write_bytes
        from branespace.app.runtime.desktop.selection import DesktopSelection, ServicePaths, save
        from branespace.app.runtime.storage.selection import initialize_selected_core
        from branespace.bootstrap.storage.maintenance import capture_settled_binding

        super().setUp()
        self.home = self.root / "home"
        initialize_selected_core(self.home)
        user = self.root / "user"
        user.mkdir(mode=0o700)
        self.paths = ServicePaths(self.home, user, sys.platform)
        self.paths.prepare()
        metadata = persist_installed_runtime_metadata(
            self.home,
            InstalledRuntimeMetadata.create(shell_port=49152).mark_initial_pairing_issued(),
        )
        spec = replace(
            _spec(self.root),
            **{
                field: self.resources / "release" / field
                for field in (
                    "compatibility_record_path",
                    "compatibility_lock_path",
                    "shell_archive_path",
                    "core_wheel_path",
                    "integration_contract_path",
                )
            },
        )
        selected = DesktopSelection(
            spec,
            metadata.installation_id,
            self.resources / "runtime/bin/python3.14",
        )
        save(self.paths, selected)
        if sys.platform == "linux":
            write_bytes(self.paths.unit, systemd.definition(self.paths, selected))
        else:
            launchd.LaunchAgent(self.paths).publish(selected)
        binding = capture_settled_binding(self.home)
        self.plan = registration_update.RegistrationUpdatePlan(
            self.request["update_id"],
            selected,
            replace(
                selected,
                spec=replace(spec, expected_compatibility_record_sha256="sha256:" + "b" * 64),
            ),
            binding,
            binding,
            False,
        )
        # Only release authentication uses synthetic coordinates. Native file
        # custody, selected SQLite, saved registration and its locks are real.
        self.enterContext(patch.object(registration_update, "verify_web_shell_release"))

    def updating(self, *, complete_application=True):
        from contextlib import ExitStack

        from branespace.app.runtime.custody.application_guard import (
            ApplicationUpdateIntent,
            NativeApplicationGuard,
        )
        from branespace.app.runtime.custody.registrations import registered_consumers
        from branespace.app.runtime.web_shell.installed_endpoints import (
            _acquire_installed_runtime_lock,
        )

        stack = self.enterContext(ExitStack())
        self.snapshot = stack.enter_context(registered_consumers(self.paths, self.app))
        self.runtime = stack.enter_context(_acquire_installed_runtime_lock(self.home))
        self.storage_scope = stack.enter_context(ExitStack())
        self.storage = self.storage_scope.enter_context(personal_storage_maintenance(self.home))
        intent = ApplicationUpdateIntent(
            self.app,
            "direct",
            self.plan.update_id,
            self.request["previous_sha256"],
            self.request["candidate_sha256"],
            self.snapshot.sha256,
        )
        self.application_guard = stack.enter_context(
            NativeApplicationGuard(self.guard, intent, timeout=10)
        )
        self.replace_candidate()
        registration_update.publish_registration_update(
            self.snapshot, self.plan, custody=self.storage
        )
        self.application_guard.verify_candidate()
        if complete_application:
            self.application_guard.complete()

    def complete(self, **overrides):
        return registration_update.complete_stopped_registration_update(
            self.snapshot,
            self.plan,
            **{
                "custody": self.storage,
                "runtime_custody": self.runtime,
                "application_guard": self.application_guard,
            }
            | overrides,
        )

    def test_stopped_consumer_completes_without_starting_or_changing_attention(self):
        from branespace.app.runtime.desktop import runner

        runner.record(self.paths, "needs_attention", attempts=[1.0], reason="recovery_limit")
        before = self.paths.state.read_bytes()
        metadata = load_installed_runtime_metadata(self.home)
        self.updating()
        with patch.object(runner, "start_web_shell") as start:
            self.assertEqual(self.complete(), "completed")
            self.assertEqual(self.complete(), "completed")
            start.assert_not_called()
        self.assertEqual(self.paths.state.read_bytes(), before)
        self.assertEqual(load_installed_runtime_metadata(self.home), metadata)
        self.assertFalse(registration_update.registration_update_pending(self.paths))

    def test_pending_application_cannot_complete_private_registration(self):
        from branespace.app.runtime.desktop.files import DesktopServiceError

        self.updating(complete_application=False)
        with self.assertRaises(DesktopServiceError):
            self.complete()
        self.assertEqual(registration_update._read(self.paths)["phase"], "selected")
        self.assertTrue(self.marker.exists())

    def test_changed_candidate_cannot_complete_private_registration(self):
        from branespace.app.runtime.desktop.files import DesktopServiceError

        self.updating()
        (self.resources / "candidate-version.txt").write_text("changed")
        with self.assertRaises(DesktopServiceError):
            self.complete()
        self.assertTrue(registration_update.registration_update_pending(self.paths))

    def test_running_consumer_must_complete_through_its_native_service(self):
        from branespace.app.runtime.desktop.files import DesktopServiceError

        self.plan = replace(self.plan, was_running=True)
        self.updating()
        with self.assertRaises(DesktopServiceError):
            self.complete()
        self.assertTrue(registration_update.registration_update_pending(self.paths))

    def test_runner_custody_blocks_completion(self):
        from branespace.app.runtime.desktop.files import DesktopServiceError, locked

        self.updating()
        with locked(self.paths.directory / "runner.lock"), self.assertRaises(DesktopServiceError):
            self.complete()
        self.assertTrue(registration_update.registration_update_pending(self.paths))

    def test_released_runtime_custody_cannot_complete(self):
        self.updating()
        self.runtime.close()
        with self.assertRaises(processes.WebShellLaunchError):
            self.complete()
        self.assertTrue(registration_update.registration_update_pending(self.paths))

    def test_released_storage_custody_cannot_complete(self):
        self.updating()
        self.storage_scope.close()
        with self.assertRaises(CoreStorageUnavailable):
            self.complete()
        self.assertTrue(registration_update.registration_update_pending(self.paths))

    def test_changed_selected_database_cannot_complete(self):
        from branespace.app.runtime.desktop.files import DesktopServiceError

        self.updating()
        with (
            patch.object(
                registration_update,
                "select_core_storage",
                return_value=Mock(
                    binding=replace(self.plan.storage_after, history_id=str(uuid4()))
                ),
            ),
            self.assertRaises(DesktopServiceError),
        ):
            self.complete()
        self.assertTrue(registration_update.registration_update_pending(self.paths))

    def test_another_homes_exclusive_runtime_handle_is_not_authority(self):
        from branespace.app.runtime.web_shell.installed_endpoints import (
            _acquire_installed_runtime_lock,
        )

        self.updating()
        with (
            _acquire_installed_runtime_lock(self.root / "other-home") as other,
            self.assertRaises(processes.WebShellLaunchError),
        ):
            self.complete(runtime_custody=other)
        self.assertTrue(registration_update.registration_update_pending(self.paths))

    def test_lost_journal_acknowledgement_is_only_read_back(self):
        from branespace.app.runtime.desktop.files import write_bytes

        self.updating()

        def lose_acknowledgement(*args, **kwargs):
            write_bytes(*args, **kwargs)
            raise OSError("disposable flush acknowledgement loss")

        with (
            patch.object(registration_update, "write_bytes", side_effect=lose_acknowledgement),
            self.assertRaises(OSError),
        ):
            self.complete()
        with patch.object(registration_update, "write_bytes") as write:
            self.assertEqual(self.complete(), "completed")
            write.assert_not_called()


class NativeServiceResumeTests(NativeHolderFixture, unittest.TestCase):
    """Real native same-PID exec and children, with synthetic release trust."""

    application_name = "Branespace č.app"
    command_path = "bin/branespace" if sys.platform == "linux" else "Contents/MacOS/BranespaceCLI"

    request_bytes = guard_fixture.NativeApplicationGuardTests.request_bytes
    start_guard = guard_fixture.NativeApplicationGuardTests.start_guard
    inspect_candidate = guard_fixture.NativeApplicationGuardTests.inspect_candidate
    finish_guard = guard_fixture.NativeApplicationGuardTests.finish_guard
    replace_candidate = guard_fixture.NativeApplicationGuardTests.replace_candidate

    def settle(self, process=None):
        if process is None:
            super().settle()
        else:
            guard_fixture.NativeApplicationGuardTests.settle(self, process)

    def update_observation(self):
        from branespace.app.runtime.desktop import bundles

        observation = super().update_observation()
        self.app = self.root / self.application_name
        binaries = self.app / ("bin" if sys.platform == "linux" else "Contents/MacOS")
        binaries.mkdir(parents=True)
        names = (
            ("branespace-desktop", "branespace")
            if sys.platform == "linux"
            else ("Branespace", "BranespaceCLI")
        )
        for name in names:
            shutil.copyfile(self.binary, binaries / name)
            (binaries / name).chmod(0o700)
        resources = self.app if sys.platform == "linux" else self.app / "Contents/Resources"
        self.interpreter = resources / "runtime/bin/python3.14"
        self.interpreter.parent.mkdir(parents=True)
        self.release_root = resources / "release"
        self.release_root.mkdir()
        source = Path(__file__).resolve().parents[5]
        driver = (
            f"import sys;sys.path.insert(0,{str(source)!r});"
            "from tests.unit.release.web_shell_delivery.posix.fixtures import native_resume_fixture;"
            f"native_resume_fixture({str(self.root)!r},{sys.executable!r})"
        )
        self.interpreter.write_text(
            "#!/bin/sh\nexec " + shlex.join([sys.executable, "-I", "-B", "-c", driver]) + ' "$@"\n'
        )
        self.interpreter.chmod(0o700)
        self.candidate = self.root / "Candidate.app"
        shutil.copytree(self.app, self.candidate)
        self.version_path = Path(
            "version.txt" if sys.platform == "linux" else "Contents/Resources/version.txt"
        )
        (self.candidate / self.version_path).write_text("next")
        self.guard = self.root / "BranespacePackageGuard"
        shutil.copyfile(self.binary, self.guard)
        self.guard.chmod(0o500)
        self.request = {
            "schema": "branespace.application_guard_request.v1",
            "mode": "begin",
            "application": str(self.app),
            "owner": "direct",
            "update_id": observation.update_id,
            "previous_sha256": bundles.fingerprint(self.app),
            "candidate_sha256": bundles.fingerprint(self.candidate),
            "registrations_sha256": "c" * 64,
        }
        self.intent = {key: value for key, value in self.request.items() if key != "mode"}
        self.intent["schema"] = "branespace.application_update_intent.v1"
        raw = json.dumps(
            self.intent, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode()
        return replace(observation, selection_digest=hashlib.sha256(raw).hexdigest())

    def setUp(self):
        from branespace.app.runtime.desktop import management, runner, systemd
        from branespace.app.runtime.desktop.files import json_bytes, write_bytes
        from branespace.app.runtime.desktop.selection import DesktopSelection, ServicePaths, save
        from branespace.bootstrap.storage.maintenance import capture_settled_binding

        super().setUp()
        self.metadata = persist_installed_runtime_metadata(
            self.home,
            InstalledRuntimeMetadata.create(
                shell_port=self.addresses[1][1]
            ).mark_initial_pairing_issued(),
        )
        self.spec = replace(
            _spec(self.root),
            **{
                name: self.release_root / (name + ".fixture")
                for name in (
                    "compatibility_record_path",
                    "compatibility_lock_path",
                    "shell_archive_path",
                    "core_wheel_path",
                    "integration_contract_path",
                )
            },
            plugin_source_roots=(Path(__file__).resolve().parents[5] / "plugins",),
        )
        (self.root / "user").mkdir(mode=0o700)
        self.paths = ServicePaths(self.home, self.root / "user", sys.platform)
        self.paths.prepare()
        self.selected = DesktopSelection(self.spec, self.metadata.installation_id, self.interpreter)
        save(self.paths, self.selected)
        if sys.platform == "linux":
            # The offline container has no login manager. Exercise exact unit
            # bytes; the child fixture substitutes only systemd's loaded state.
            write_bytes(self.paths.unit, systemd.definition(self.paths, self.selected))
        else:
            management.manager(self.paths).publish(self.selected)
        runner.record(self.paths, "running", attempts=[])
        storage = capture_settled_binding(self.home)
        evidence = {
            "schema": "branespace.desktop_registration_update.v1",
            "update_id": self.observation.update_id,
            "installation_id": self.metadata.installation_id,
            "before_sha256": "a" * 64,
            "after_sha256": hashlib.sha256(json_bytes(self.selected.payload())).hexdigest(),
            "storage_before_sha256": hashlib.sha256(storage.to_bytes()).hexdigest(),
            "storage_after_sha256": hashlib.sha256(storage.to_bytes()).hexdigest(),
            "was_running": True,
            "phase": "selected",
        }
        write_bytes(self.paths.directory / "registration-update.json", json_bytes(evidence))
        release = NativeCustodyRestartTests.prepare_release(self)
        (self.root / "fixture-release.json").write_text(
            json.dumps(
                {
                    "manifest": release.manifest,
                    "payloads": {
                        key: base64.b64encode(value).decode()
                        for key, value in release.archive_payloads.items()
                    },
                    "interpreter": str(self.interpreter),
                }
            )
        )

    def complete_application(self):
        from branespace.app.runtime.custody.application_guard import (
            ApplicationUpdateIntent,
            NativeApplicationGuard,
        )

        intent = ApplicationUpdateIntent(
            **{
                key: Path(value) if key == "application" else value
                for key, value in self.intent.items()
                if key != "schema"
            }
        )
        self.assertEqual(intent.selection_digest, self.observation.selection_digest)
        with NativeApplicationGuard(self.guard, intent, timeout=10) as guard:
            self.replace_candidate()
            guard.verify_candidate()
            guard.complete()

    def test_completed_candidate_native_entry_retains_its_application_files(self):
        self.complete_application()
        result = subprocess.run(
            [str(self.app / self.command_path), "--help"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))

    def completion(self, custody):
        deadline = time.monotonic() + 15
        while True:
            state = custody.inspect_takeover(timeout_seconds=0.2)
            if state != "pending":
                if state == "unconfirmed":
                    _, error = self.holder.communicate(timeout=5)
                    self.resume_error = error.decode(errors="replace")
                return state
            proof = self.root / "resume-process.json"
            if time.monotonic() >= deadline:
                observation = {
                    "state": self.paths.state.read_text(),
                    "exit": self.holder.poll(),
                    "entered_runtime": proof.read_text() if proof.exists() else None,
                }
                self.holder.terminate()
                _, error = self.holder.communicate(timeout=5)
                self.fail(f"{observation!r}\n{error.decode(errors='replace')}")

    def test_same_pid_resumes_real_core_shell_and_completes_exact_registration(self):
        before = (self.home / "config/installed-runtime.sock").stat()
        self.complete_application()
        with receive_native_update_custody(self.observation) as custody:
            custody.resume_service(self.observation, self.intent)
            state = self.completion(custody)
            self.assertEqual(
                state,
                "service_running",
                {
                    "state": self.paths.state.read_text(),
                    "error": getattr(self, "resume_error", ""),
                    "exit": self.holder.poll(),
                },
            )
            self.assertEqual(
                json.loads((self.root / "resume-process.json").read_text())["pid"], self.holder.pid
            )
            self.assertIsNone(self.holder.poll())
            self.assertFalse(registration_update.registration_update_pending(self.paths))
            self.assertEqual(registration_update._read(self.paths)["phase"], "completed")
            self.assertEqual(load_installed_runtime_metadata(self.home), self.metadata)
            after = (self.home / "config/installed-runtime.sock").stat()
            self.assertEqual((before.st_dev, before.st_ino), (after.st_dev, after.st_ino))
            response = request_installed_runtime_control(
                self.home, WebShellControlRequest(str(uuid4()), "status")
            )
            self.assertEqual(
                (response.state, response.shell_origin), ("ok", self.metadata.shell_origin)
            )
            connection = http.client.HTTPConnection(*self.addresses[1], timeout=5)
            try:
                connection.request("GET", "/api/v1/status")
                response = connection.getresponse()
                response.read()
                self.assertEqual(response.status, 200)
            finally:
                connection.close()
            with self.assertRaises(CoreStorageUnavailable), personal_storage_maintenance(self.home):
                self.fail("maintenance overlapped the OS-owned resumed runtime")
            for address in self.addresses:
                with socket.socket() as probe, self.assertRaises(OSError):
                    probe.bind(address)
            for operation in (
                lambda: custody._detach_for_runtime(self.home),
                lambda: custody.resume_service(self.observation, self.intent),
                lambda: custody.take_over(self.observation),
            ):
                with self.assertRaises(WebShellControlError):
                    operation()
        # The restored service outlives the updater and its received duplicates.
        self.assertIsNone(self.holder.poll())
        self.settle()
        self.assertEqual(self.holder.returncode, 0)

    def test_unfinished_application_cannot_resume_or_release_custody(self):
        self.start_guard()
        with receive_native_update_custody(self.observation) as custody:
            custody.resume_service(self.observation, self.intent)
            self.assertEqual(self.completion(custody), "resume_failed")
            self.assert_excluded()
        self.assertTrue(registration_update.registration_update_pending(self.paths))
        self.assertFalse((self.root / "resume-process.json").exists())

    def test_resumed_service_settles_back_into_native_holder_for_its_next_update(self):
        import fcntl

        from branespace.app.runtime.custody.application_guard import (
            ApplicationUpdateIntent,
            NativeApplicationGuard,
        )
        from branespace.app.runtime.custody.updates import InstanceUpdateGroup
        from branespace.app.runtime.desktop import bundles

        self.complete_application()
        with receive_native_update_custody(self.observation) as custody:
            custody.resume_service(self.observation, self.intent)
            self.assertEqual(self.completion(custody), "service_running")
        intent = ApplicationUpdateIntent(
            self.app, "direct", str(uuid4()), bundles.fingerprint(self.app), "e" * 64, "c" * 64
        )
        group = InstanceUpdateGroup(
            (self.home,), update_id=intent.update_id, selection_digest=intent.selection_digest
        )
        self.assertEqual(group.prepare(timeout_seconds=10), "ready")
        with (self.app / self.command_path).open("rb") as image, self.assertRaises(BlockingIOError):
            fcntl.flock(image, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.assertEqual(group.stop(timeout_seconds=15), "stopped")
        self.observation = group.observations[0]
        self.wait_state("retained")
        self.assertIsNone(self.holder.poll())  # Same original OS service process.
        self.assert_excluded()
        self.assertEqual(load_installed_runtime_metadata(self.home), self.metadata)
        with NativeApplicationGuard(self.guard, intent, timeout=10) as guard:
            self.assertEqual(guard.state, "held")
            self.assertEqual(group.inspect(), "stopped")
            with receive_native_update_custody(self.observation):
                self.assert_excluded()
        # This intentionally stops before a second replacement. The disposable
        # pending intent remains; controller loss must not authorize a restart.
        self.assertTrue((self.root / f".{self.app.name}.branespace-update-pending").exists())

    def test_changed_candidate_cannot_resume_even_with_a_completion_receipt(self):
        self.complete_application()
        (self.app / self.version_path).write_text("different")
        with receive_native_update_custody(self.observation) as custody:
            custody.resume_service(self.observation, self.intent)
            self.assertEqual(self.completion(custody), "resume_failed")
            self.assert_excluded()
        self.assertFalse((self.root / "resume-process.json").exists())

    def test_changed_registration_fails_closed_without_completion_or_pairing(self):
        from branespace.app.runtime.desktop.files import json_bytes, write_bytes

        self.complete_application()
        evidence = registration_update._read(self.paths)
        write_bytes(
            self.paths.directory / "registration-update.json",
            json_bytes({**evidence, "after_sha256": "b" * 64}),
            replace=True,
        )
        with receive_native_update_custody(self.observation) as custody:
            custody.resume_service(self.observation, self.intent)
            self.assertEqual(self.completion(custody), "unconfirmed")
            self.assertEqual(self.holder.wait(timeout=5), 0)
            self.assertTrue(registration_update.registration_update_pending(self.paths))
            self.assertEqual(load_installed_runtime_metadata(self.home), self.metadata)

    def test_previously_stopped_registration_is_not_started_by_native_resume(self):
        self.refuse_changed_journal(was_running=False)

    def test_changed_selected_database_is_not_started_by_native_resume(self):
        self.refuse_changed_journal(storage_after_sha256="f" * 64)

    def refuse_changed_journal(self, **changes):
        from branespace.app.runtime.desktop.files import json_bytes, write_bytes

        self.complete_application()
        evidence = registration_update._read(self.paths)
        write_bytes(
            self.paths.directory / "registration-update.json",
            json_bytes(evidence | changes),
            replace=True,
        )
        with receive_native_update_custody(self.observation) as custody:
            custody.resume_service(self.observation, self.intent)
            self.assertEqual(self.completion(custody), "unconfirmed")
        self.assertTrue(registration_update.registration_update_pending(self.paths))
        self.assertEqual(load_installed_runtime_metadata(self.home), self.metadata)

    def test_lost_updater_does_not_stop_a_durably_completed_service(self):
        self.complete_application()
        with receive_native_update_custody(self.observation) as custody:
            custody.resume_service(self.observation, self.intent)
        deadline = time.monotonic() + 15
        while registration_update.registration_update_pending(self.paths):
            self.assertIsNone(self.holder.poll())
            self.assertLess(time.monotonic(), deadline, self.paths.state.read_text())
            time.sleep(0.05)
        result = request_installed_runtime_control(
            self.home, WebShellControlRequest(str(uuid4()), "status")
        )
        self.assertEqual(result.state, "ok")
        self.assertEqual(
            json.loads((self.root / "resume-process.json").read_text())["pid"], self.holder.pid
        )
        self.settle()
        self.assertEqual(self.holder.returncode, 0)


class NativeCustodyRestartTests(NativeHolderFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.metadata = persist_installed_runtime_metadata(
            self.home,
            InstalledRuntimeMetadata.create(
                shell_port=self.addresses[1][1]
            ).mark_initial_pairing_issued(),
        )
        self.spec = replace(
            _spec(self.root),
            plugin_source_roots=(Path(__file__).resolve().parents[5] / "plugins",),
        )
        self.launches = []

    def prepare_release(self):
        fixture = WebShellArtifactFixture()
        self.addCleanup(fixture.close)
        artifact = fixture.build_artifact(
            replace(
                fixture.spec("restart-fixture.tar.gz"),
                server_runtime={
                    "architecture": platform.machine(),
                    "implementation": "cpython",
                    "platform": sys.platform,
                    "version": platform.python_version(),
                },
                operating_systems=(
                    {
                        "architecture": platform.machine(),
                        "name": "linux" if sys.platform == "linux" else "macos",
                        "version": platform.release()
                        if sys.platform == "linux"
                        else platform.mac_ver()[0],
                    },
                ),
            )
        )
        with tarfile.open(artifact.path, "r:gz") as archive:
            payloads = {
                member.name: archive.extractfile(member).read()
                for member in archive.getmembers()
                if member.isfile()
            }
        release = VerifiedWebShellRelease(
            Mock(),
            Mock(),
            Mock(),
            Mock(),
            Mock(),
            payloads,
            json.loads(artifact.manifest_bytes),
            "0.1.0rc1",
        )
        self.enterContext(
            patch.object(supervisor, "verify_web_shell_release", return_value=release)
        )
        spawn = processes._popen
        source = Path(__file__).resolve().parents[5]

        def from_source(command, **kwargs):
            # Exercise the actual changed source, not the development venv's
            # separately installed package. Child isolation/custody stay intact.
            if "--core-child" in command:
                command = [
                    sys.executable,
                    "-I",
                    "-B",
                    "-c",
                    f"import sys;sys.path.insert(0,{str(source)!r});"
                    "from branespace.app.runtime.web_shell.core_child import _core_child_main;"
                    "sys.exit(_core_child_main(sys.argv[1:]))",
                    *command[command.index("--core-child") + 1 :],
                ]
            return spawn(command, **kwargs)

        self.enterContext(patch.object(processes, "_popen", side_effect=from_source))
        return release

    def start(self, custody, **changes):
        return supervisor.start_web_shell(
            replace(self.spec, **changes),
            native_custody=custody,
            trusted_launch_sink=self.launches.append,
        )

    def test_takeover_restarts_real_core_and_shell_at_unchanged_origins_without_pairing(self):
        self.prepare_release()
        path = self.home / "config" / "installed-runtime.sock"
        before = path.stat()
        with receive_native_update_custody(self.observation) as custody:
            with self.assertRaises(supervisor.WebShellLaunchError):
                self.start(custody)
            self.assert_excluded()
            custody.take_over(self.observation)
            self.assertEqual(self.holder.wait(timeout=5), 0)
            with self.start(custody) as session:
                self.assertEqual(session._core_listener.getsockname(), self.addresses[0])
                self.assertEqual(session._shell_listener.getsockname(), self.addresses[1])
                self.assertTrue(all(child.process.poll() is None for child in session._children))
                self.assertEqual(self.launches, [])
                self.assertEqual(load_installed_runtime_metadata(self.home), self.metadata)
                after = path.stat()
                self.assertEqual((before.st_dev, before.st_ino), (after.st_dev, after.st_ino))
                result = request_installed_runtime_control(
                    self.home,
                    WebShellControlRequest(str(uuid4()), "status"),
                )
                self.assertEqual(
                    (result.state, result.shell_origin), ("ok", self.metadata.shell_origin)
                )
                connection = http.client.HTTPConnection(*self.addresses[1], timeout=5)
                try:
                    connection.request("GET", "/api/v1/status")
                    response = connection.getresponse()
                    response.read()
                    self.assertEqual(response.status, 200)
                finally:
                    connection.close()
                with (
                    self.assertRaises(CoreStorageUnavailable),
                    personal_storage_maintenance(self.home),
                ):
                    self.fail("maintenance overlapped the restarted Core")
                for address in self.addresses:
                    with socket.socket() as probe, self.assertRaises(OSError):
                        probe.bind(address)
                with self.assertRaises(supervisor.WebShellLaunchError):
                    self.start(custody)
        with personal_storage_maintenance(self.home, require_existing=True):
            pass
        self.assertFalse(path.exists())

    def test_rejected_release_does_not_consume_takeover_resources(self):
        with receive_native_update_custody(self.observation) as custody:
            custody.take_over(self.observation)
            self.assertEqual(self.holder.wait(timeout=5), 0)
            with (
                patch.object(
                    supervisor,
                    "verify_web_shell_release",
                    side_effect=WebShellReleaseError("fixture"),
                ),
                patch.object(supervisor, "_spawn_core") as spawn,
                self.assertRaises(supervisor.WebShellLaunchError),
            ):
                self.start(custody)
            spawn.assert_not_called()
            self.assertEqual(len(custody.descriptors), 6)
            self.assert_excluded(holder_alive=False)

    def test_takeover_cannot_change_origin_or_enter_setup(self):
        with receive_native_update_custody(self.observation) as custody:
            for changes in ({"rebind_origin": True}, {"storage_setup": True}):
                with (
                    self.subTest(changes=changes),
                    patch.object(supervisor, "verify_web_shell_release", return_value=Mock()),
                    patch.object(supervisor, "_spawn_core") as spawn,
                    self.assertRaises(supervisor.WebShellLaunchError),
                ):
                    self.start(custody, **changes)
                spawn.assert_not_called()
                self.assertEqual(len(custody.descriptors), 6)
            self.assertEqual(load_installed_runtime_metadata(self.home), self.metadata)
            self.assert_excluded()

    def test_failed_start_closes_adopted_handles_without_rewriting_identity(self):
        self.prepare_release()
        with receive_native_update_custody(self.observation) as custody:
            custody.take_over(self.observation)
            self.assertEqual(self.holder.wait(timeout=5), 0)
            with (
                patch.object(
                    supervisor, "_spawn_core", side_effect=supervisor.WebShellLaunchError("fixture")
                ) as spawn,
                self.assertRaises(supervisor.WebShellLaunchError),
            ):
                self.start(custody)
            spawn.assert_called_once()
            self.assertEqual(load_installed_runtime_metadata(self.home), self.metadata)
            self.assertEqual(self.launches, [])
        with personal_storage_maintenance(self.home, require_existing=True):
            pass
        for address in self.addresses:
            with socket.socket() as probe:
                probe.bind(address)

    def test_unpaired_installation_is_not_automatically_paired_during_adoption(self):
        with receive_native_update_custody(self.observation) as custody:
            custody.take_over(self.observation)
            with (
                patch.object(
                    adoption,
                    "load_installed_runtime_metadata",
                    return_value=replace(self.metadata, initial_pairing_issued=False),
                ),
                patch.object(supervisor, "verify_web_shell_release", return_value=Mock()),
                patch.object(supervisor, "_spawn_core") as spawn,
                self.assertRaises(supervisor.WebShellLaunchError),
            ):
                self.start(custody)
            spawn.assert_not_called()
            self.assertEqual(self.launches, [])
            self.assertEqual(len(custody.descriptors), 6)
            self.assert_excluded(holder_alive=False)

    def test_invalid_core_listener_closes_every_duplicate(self):
        self.invalid_listener(role=4)

    def test_invalid_control_listener_closes_every_duplicate(self):
        self.invalid_listener(role=3)

    def invalid_listener(self, *, role):
        with (
            receive_native_update_custody(self.observation) as custody,
            tempfile.TemporaryFile() as file,
        ):
            custody.take_over(self.observation)
            self.assertEqual(self.holder.wait(timeout=5), 0)
            handles = list(custody.descriptors)
            os.close(handles[role])
            handles[role] = os.dup(file.fileno())
            custody._descriptors = tuple(handles)
            duplicated = []
            duplicate = os.dup

            def observed(descriptor):
                result = duplicate(descriptor)
                duplicated.append(result)
                return result

            try:
                with (
                    patch.object(adoption.os, "dup", side_effect=observed),
                    patch.object(supervisor, "verify_web_shell_release", return_value=Mock()),
                    patch.object(supervisor, "_spawn_core") as spawn,
                    self.assertRaises(supervisor.WebShellLaunchError),
                ):
                    self.start(custody)
                spawn.assert_not_called()
                for descriptor in duplicated:
                    with self.assertRaises(OSError):
                        os.fstat(descriptor)
            finally:
                for descriptor in duplicated:
                    with suppress(OSError):
                        os.close(descriptor)
