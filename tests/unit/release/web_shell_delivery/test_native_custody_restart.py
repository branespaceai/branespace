"""Native takeover into live Core/Shell processes on the retained listeners.

Release authentication is substituted with a synthetic fixture here; this tests
runtime adoption, not an authenticated candidate or an OS service-manager update.
"""

import http.client
import json
import os
import platform
import socket
import sys
import tarfile
import tempfile
import unittest
from contextlib import suppress
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.app.runtime.custody import adoption
from branespace.app.runtime.custody.receiver import receive_native_update_custody
from branespace.app.runtime.web_shell import processes, supervisor
from branespace.app.runtime.web_shell.control import (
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
from tests.unit.release.web_shell_delivery.test_native_custody_receiver import NativeHolderFixture
from tests.unit.release.web_shell_distribution.web_shell_fixtures import WebShellArtifactFixture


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
            plugin_source_roots=(Path(__file__).resolve().parents[4] / "plugins",),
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
                        "name": "macos",
                        "version": platform.mac_ver()[0],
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
        source = Path(__file__).resolve().parents[4]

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
