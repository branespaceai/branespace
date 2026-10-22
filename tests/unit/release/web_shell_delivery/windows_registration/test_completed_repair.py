"""Stopped Windows repair with real private inventory, runtime/storage locks and SQLite.

Native identity, Task Scheduler, public CAS transport, completion receipt and
release authentication are substituted. These tests do not qualify Windows.
"""

import hashlib
import sys
import tempfile
import unittest
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.app.runtime.custody import (
    application as native_application,
)
from branespace.app.runtime.custody import (
    direct_repair,
    direct_update,
    registration_update,
    registrations,
    storage,
)
from branespace.app.runtime.desktop import application, runner, windows
from branespace.app.runtime.desktop.files import (
    DesktopServiceError,
    json_bytes,
    read_json,
    write_bytes,
)
from branespace.app.runtime.desktop.selection import DesktopSelection, ServicePaths, save
from branespace.app.runtime.inspection import windows_update
from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.runtime.web_shell.installed_endpoints import (
    InstalledRuntimeCustody,
    _acquire_installed_runtime_lock,
)
from branespace.app.runtime.web_shell.processes import WebShellLaunchSpec
from branespace.bootstrap.home.installed_runtime import (
    InstalledRuntimeMetadata,
    persist_installed_runtime_metadata,
)
from branespace.bootstrap.storage.maintenance import capture_settled_binding
from branespace.data_layer.sqlite.database.manager import database_path


@unittest.skipUnless(sys.platform in {"darwin", "linux"}, "Native Windows uses the owner fixture")
class CompletedWindowsRepairTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.app, self.home = self.root / "application", self.root / "instance"
        self.app.mkdir(mode=0o700)
        initialize_selected_core(self.home)
        metadata = persist_installed_runtime_metadata(
            self.home,
            InstalledRuntimeMetadata.create(shell_port=49152).mark_initial_pairing_issued(),
        )
        user = self.root / "user"
        local = user / "local"
        self.paths = ServicePaths(self.home, user, "win32", local)
        self.paths.directory.mkdir(mode=0o700, parents=True)
        self.paths.directory.parent.chmod(0o700)
        self.before = DesktopSelection(
            WebShellLaunchSpec(
                **{
                    key: self.app / "release" / name
                    for key, name in application.RELEASE_FILES.items()
                },
                expected_compatibility_record_sha256="sha256:" + "a" * 64,
                app_home=self.home,
                plugin_source_roots=(self.app / "plugins",),
            ),
            metadata.installation_id,
            self.app / "runtime/python.exe",
        )
        self.after = replace(
            self.before,
            spec=replace(
                self.before.spec,
                expected_compatibility_record_sha256="sha256:" + "b" * 64,
            ),
        )
        self.update_id = str(uuid4())
        binding = capture_settled_binding(self.home)
        self.plan = registration_update.RegistrationUpdatePlan(
            self.update_id,
            self.before,
            self.after,
            binding,
            binding,
            False,
        )
        save(self.paths, self.before)
        runner.record(self.paths, "stopped", attempts=[])
        for module in (windows_update, registrations):
            self.enterContext(patch.object(module, "sys", SimpleNamespace(platform="win32")))
        self.enterContext(patch.object(windows, "user_paths", return_value=(user, local)))
        self.enterContext(patch.object(windows, "user_sid", return_value="S-1-5-21-1000"))
        self.enterContext(patch.object(windows, "definition", return_value=b"inert native task"))
        self.enterContext(patch.object(windows, "task_names", return_value=(self.paths.label,)))
        self.enterContext(patch.object(windows.WindowsUserTask, "require_definition"))
        self.idle = self.enterContext(
            patch.object(windows.WindowsUserTask, "require_retirement_ready")
        )
        self.enterContext(patch.object(InstalledRuntimeCustody, "require_windows"))
        self.enterContext(patch.object(application, "app_spec", return_value=self.after.spec))
        self.release = self.enterContext(patch.object(windows_update, "verify_web_shell_release"))
        self.proof = Mock()
        self.receipt = self.enterContext(
            patch.object(
                native_application,
                "windows_update_completion",
                side_effect=lambda *args: nullcontext(self.proof),
            )
        )
        self.enterContext(
            patch.object(
                registrations.SharedPackageRegistration, "for_selection", side_effect=self.shared
            )
        )
        self.enterContext(
            patch.object(
                registrations.SharedPackageRegistration,
                "_process_owner",
                return_value="S-1-5-21-1000",
            )
        )
        self.request = self.enterContext(
            patch.object(
                registrations.SharedPackageRegistration,
                "_request",
                autospec=True,
                side_effect=self.native_request,
            )
        )
        self.public = self.shared(self.paths, self.before)._record("active")
        self.other_public = {}
        self.original_public = self.public
        self.changes, self.lose_change_reply = 0, False
        with registrations.registered_consumers(self.paths, self.app) as snapshot:
            original_digest = snapshot.sha256
        prefix = (
            "branespace.windows_package_preparation.v1\n"
            + self.update_id
            + "\n"
            + "c" * 64
            + "\n"
            + "d" * 64
            + "\n"
            + "b" * 64
            + "\n"
            + str(self.app)
            + "\n"
        ).encode()
        self.parse_records = self.enterContext(
            patch.object(
                registrations, "_package_owner_records", return_value=(self.paths, (self.public,))
            )
        )
        self.attempt = self.paths.directory.parent.parent / "package-updates" / self.update_id
        self.attempt.mkdir(mode=0o700, parents=True)
        self.attempt.parent.chmod(0o700)
        self.intent = {
            "schema": "branespace.windows_package_preparation.v2",
            "update_id": self.update_id,
            "selection_sha256": hashlib.sha256(prefix).hexdigest(),
            "private_registrations_sha256": original_digest,
            "registrations": [self.plan.recovery_record()],
            "storage_intents": [None],
        }
        write_bytes(self.attempt / "request", prefix + self.public)
        write_bytes(self.attempt / "intent.json", json_bytes(self.intent))
        self.phase("publishing")
        write_bytes(self.paths.selection, json_bytes(self.after.payload()), replace=True)
        self.journal("selected")
        self.admit = self.enterContext(
            patch.object(
                storage,
                "admit_selected_core_update",
                side_effect=AssertionError("Repair must not repeat storage admission"),
            )
        )
        self.start = self.enterContext(
            patch.object(
                windows.WindowsUserTask,
                "start",
                side_effect=AssertionError("Stopped repair must not start a task"),
            )
        )

    def shared(self, paths, selected):
        shared = object.__new__(registrations.SharedPackageRegistration)
        shared._command, shared._registration = self.app / "bin/Branespace.exe", paths.label
        shared._facts = registrations._registration_facts(paths, selected, "S-1-5-21-1000")
        return shared

    def native_request(self, client, operation, *args, payload=b""):
        if operation == "observe":
            return 1, self.other_public.get(client._registration, self.public)
        self.assertEqual(operation, "change")
        old, new = payload[: int(args[0])], payload[int(args[0]) :]
        current = self.other_public.get(client._registration, self.public)
        self.assertEqual(old, current)
        if client._registration in self.other_public:
            self.other_public[client._registration] = new
        else:
            self.public = new
        self.changes += 1
        if self.lose_change_reply:
            self.lose_change_reply = False
            raise DesktopServiceError("service_operation_unverified")
        return 1, b""

    def phase(self, value):
        write_bytes(
            self.attempt / "state.json",
            json_bytes({"schema": "branespace.package_owner_update_state.v1", "phase": value}),
            replace=True,
        )

    def journal(self, phase):
        write_bytes(
            self.paths.directory / "registration-update.json",
            json_bytes({**self.plan.evidence(), "phase": phase}),
            replace=True,
        )

    def repair(self, *, apply=False, expected=None):
        return direct_repair.repair_completed_package_update(
            self.paths, self.after.spec, apply=apply, expected_update=expected
        )

    def test_inspect_and_apply_finish_only_registration_with_real_private_custody(self):
        original = (database_path(self.home).read_bytes(), self.paths.state.read_bytes())
        inspected = self.repair()
        self.assertEqual(inspected["state"], "package_update_repair_ready")
        self.assertEqual(self.changes, 0)
        self.assertTrue(registration_update.registration_update_pending(self.paths))
        result = self.repair(apply=True, expected=inspected["expected_update"])
        self.assertEqual(result["state"], "updated")
        self.assertEqual(result["restarted_instances"], 0)
        self.assertEqual(self.changes, 1)
        self.assertEqual(
            (database_path(self.home).read_bytes(), self.paths.state.read_bytes()), original
        )
        self.assertFalse(registration_update.registration_update_pending(self.paths))
        self.assertEqual(read_json(self.attempt / "state.json")["phase"], "completed")
        self.admit.assert_not_called()
        self.start.assert_not_called()
        self.idle.assert_called()

    def test_lost_public_acknowledgement_is_read_back_without_repeating_cas(self):
        self.lose_change_reply = True
        observation = self.repair()
        with self.assertRaises(direct_update.DirectUpdateIncomplete):
            self.repair(apply=True, expected=observation["expected_update"])
        self.assertEqual(self.changes, 1)
        self.assertTrue(registration_update.registration_update_pending(self.paths))
        current = self.repair()
        self.assertNotEqual(current["expected_update"], observation["expected_update"])
        self.repair(apply=True, expected=current["expected_update"])
        self.assertEqual(self.changes, 1)

    def test_lost_private_completion_acknowledgement_only_finishes_owner_record(self):
        original = registration_update.write_bytes

        def lost(path, raw, **kwargs):
            original(path, raw, **kwargs)
            raise OSError("fixture lost completion acknowledgement")

        observation = self.repair()
        with (
            patch.object(registration_update, "write_bytes", side_effect=lost),
            self.assertRaises(direct_update.DirectUpdateIncomplete),
        ):
            self.repair(apply=True, expected=observation["expected_update"])
        self.assertFalse(registration_update.registration_update_pending(self.paths))
        current = self.repair()
        self.assertEqual(current["state"], "updated")
        self.repair(apply=True, expected=current["expected_update"])
        self.assertEqual(self.changes, 1)
        self.assertEqual(read_json(self.attempt / "state.json")["phase"], "completed")

    def test_stale_observation_cannot_mutate(self):
        observation = self.repair()
        self.phase("published")
        with self.assertRaisesRegex(DesktopServiceError, "update_selection_changed"):
            self.repair(apply=True, expected=observation["expected_update"])
        self.assertEqual(self.public, self.original_public)

    def test_missing_native_proof_keeps_private_startup_hold(self):
        self.receipt.side_effect = DesktopServiceError("fixture completion unavailable")
        with self.assertRaisesRegex(DesktopServiceError, "fixture completion unavailable"):
            self.repair()
        self.assertTrue(registration_update.registration_update_pending(self.paths))
        self.assertEqual(self.changes, 0)

    def test_busy_runtime_prevents_publication(self):
        observation = self.repair()
        with (
            _acquire_installed_runtime_lock(self.home),
            self.assertRaises(direct_update.DirectUpdateIncomplete),
        ):
            self.repair(apply=True, expected=observation["expected_update"])
        self.assertEqual(self.changes, 0)
        self.assertEqual(read_json(self.attempt / "state.json")["phase"], "publishing")

    def test_unfinished_running_plan_never_becomes_stopped_repair(self):
        self.plan = replace(self.plan, was_running=True)
        self.intent["registrations"] = [self.plan.recovery_record()]
        write_bytes(self.attempt / "intent.json", json_bytes(self.intent), replace=True)
        self.journal("selected")
        with self.assertRaisesRegex(DesktopServiceError, "update_running_repair_required"):
            self.repair()
        self.start.assert_not_called()
        self.assertEqual(self.changes, 0)

    def test_completed_running_plan_is_read_back_without_starting_again(self):
        self.plan = replace(self.plan, was_running=True)
        self.intent["registrations"] = [self.plan.recovery_record()]
        write_bytes(self.attempt / "intent.json", json_bytes(self.intent), replace=True)
        self.journal("completed")
        self.public = self.shared(self.paths, self.after)._record("active")
        observation = self.repair()
        self.assertEqual(observation["state"], "updated")
        self.repair(apply=True, expected=observation["expected_update"])
        self.start.assert_not_called()
        self.idle.assert_not_called()
        self.assertEqual(self.changes, 0)

    def test_changed_origin_digest_and_unknown_owner_phase_are_rejected(self):
        for field, value in (
            ("private_registrations_sha256", "0" * 64),
            ("selection_sha256", "0" * 64),
        ):
            with self.subTest(field=field):
                write_bytes(
                    self.attempt / "intent.json",
                    json_bytes({**self.intent, field: value}),
                    replace=True,
                )
                with self.assertRaises(DesktopServiceError):
                    self.repair()
        write_bytes(self.attempt / "intent.json", json_bytes(self.intent), replace=True)
        self.phase("admitting_storage")
        with self.assertRaisesRegex(DesktopServiceError, "invalid_application_update"):
            self.repair()
        self.assertEqual(self.changes, 0)

    def test_unrelated_public_selection_is_not_repaired(self):
        self.public = b"foreign record"
        with self.assertRaisesRegex(DesktopServiceError, "registration_changed"):
            self.repair()
        self.assertEqual(self.changes, 0)

    def test_either_home_can_finish_two_stopped_instances_from_original_account_inventory(self):
        other_home = self.root / "other-instance"
        initialize_selected_core(other_home)
        metadata = persist_installed_runtime_metadata(
            other_home,
            InstalledRuntimeMetadata.create(shell_port=49153).mark_initial_pairing_issued(),
        )
        other = replace(self.paths, home=other_home)
        other.directory.mkdir(mode=0o700)
        before = replace(
            self.before,
            spec=replace(self.before.spec, app_home=other_home),
            installation_id=metadata.installation_id,
        )
        after = replace(
            before,
            spec=replace(before.spec, expected_compatibility_record_sha256="sha256:" + "b" * 64),
        )
        binding = capture_settled_binding(other_home)
        other_plan = registration_update.RegistrationUpdatePlan(
            self.update_id, before, after, binding, binding, False
        )
        save(other, before)
        write_bytes(self.paths.selection, json_bytes(self.before.payload()), replace=True)
        with registrations.registered_consumers(self.paths, self.app) as snapshot:
            consumers = snapshot.consumers
            self.intent["private_registrations_sha256"] = snapshot.sha256
            self.intent["registrations"] = [
                (self.plan if item.paths == self.paths else other_plan).recovery_record()
                for item in consumers
            ]
            self.intent["storage_intents"] = [None, None]
        records = tuple(
            self.shared(item.paths, item.selection)._record("active") for item in consumers
        )
        original, caller = consumers[0].paths, consumers[1].paths
        self.parse_records.return_value = (original, records)
        self.other_public[other.label] = self.shared(other, before)._record("active")
        request = (self.attempt / "request").read_bytes().split(b"\n", 6)
        write_bytes(
            self.attempt / "request",
            b"\n".join(request[:6]) + b"\n" + b"".join(records),
            replace=True,
        )
        write_bytes(self.attempt / "intent.json", json_bytes(self.intent), replace=True)
        write_bytes(self.paths.selection, json_bytes(self.after.payload()), replace=True)
        write_bytes(other.selection, json_bytes(after.payload()), replace=True)
        write_bytes(
            other.directory / "registration-update.json",
            json_bytes({**other_plan.evidence(), "phase": "selected"}),
        )
        spec = replace(self.after.spec, app_home=caller.home)
        with patch.object(application, "app_spec", return_value=spec):
            observation = direct_repair.repair_completed_package_update(caller, spec)
            self.assertEqual(observation["instances"], 2)
            result = direct_repair.repair_completed_package_update(
                caller, spec, expected_update=observation["expected_update"], apply=True
            )
        self.assertEqual(result["state"], "updated")
        self.assertEqual(self.changes, 2)
        for paths in (self.paths, other):
            registration_update.require_no_registration_update(paths)
        self.admit.assert_not_called()
        self.start.assert_not_called()
