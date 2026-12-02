"""Private package preparation, using actual runtime and selected-storage locks."""

import hashlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from contextlib import ExitStack, contextmanager, nullcontext
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

from branespace.app.runtime.custody import direct_update, registrations, updates
from branespace.app.runtime.custody.registration_update import RegistrationUpdatePlan
from branespace.app.runtime.desktop import application, windows
from branespace.app.runtime.desktop.files import (
    DesktopServiceError,
    is_locked,
    locked,
    read_json,
    write_bytes,
)
from branespace.app.runtime.desktop.selection import workspace_definition
from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.runtime.web_shell.installed_endpoints import _acquire_installed_runtime_lock
from branespace.app.runtime.web_shell.processes import WebShellRuntimeAlreadyActiveError
from branespace.bootstrap.home.paths import ensure_home
from branespace.bootstrap.storage import maintenance
from branespace.bootstrap.storage.runtime import personal_storage_maintenance
from branespace.data_layer.sqlite.database.manager import database_path
from tests.unit.app.desktop.fixtures import prepared


@unittest.skipUnless(
    sys.platform in {"linux", "darwin"}, "Windows uses the native ordinary-account fixture"
)
class PackagePreparationTests(unittest.TestCase):
    def setUp(self):
        paths, self.selected = prepared(self, platform=sys.platform)
        # Exercise Windows manager dispatch over the same private fixture files.
        self.paths = replace(paths, platform="win32", local_state_home=paths.directory.parents[2])
        self.assertEqual(self.paths.directory, paths.directory)
        initialize_selected_core(self.paths.home)
        self.binding = maintenance.capture_settled_binding(self.paths.home)
        self.update = str(uuid4())
        self.plan = RegistrationUpdatePlan(
            self.update,
            self.selected,
            replace(
                self.selected,
                spec=replace(
                    self.selected.spec, expected_compatibility_record_sha256="sha256:" + "b" * 64
                ),
            ),
            self.binding,
            self.binding,
            False,
        )
        self.snapshot = SimpleNamespace(
            consumers=(SimpleNamespace(paths=self.paths, selection=self.selected),),
            require_current=MagicMock(),
        )
        self.custody = self.enterContext(ExitStack())

    def preparation(self, plan=None):
        return updates.PackagePreparationCustody(
            self.snapshot,
            (self.plan if plan is None else plan,),
            update_id=self.update,
            selection_digest="c" * 64,
            custody=self.custody,
        )

    def assert_released(self):
        self.assertFalse(is_locked(self.paths.directory / "runner.lock"))
        with _acquire_installed_runtime_lock(self.paths.home):
            pass
        with personal_storage_maintenance(self.paths.home, require_existing=True):
            pass
        self.assertEqual(maintenance.capture_settled_binding(self.paths.home), self.binding)
        self.assertIsNone(maintenance.read_maintenance(self.paths.home))

    def test_stopped_preparation_holds_every_lock_and_release_preserves_data(self):
        database = database_path(self.paths.home)
        before = hashlib.sha256(database.read_bytes()).digest()
        selected = self.paths.selection.read_bytes()
        participant = self.preparation()
        with patch.object(updates, "InstanceUpdateGroup") as running:
            self.assertEqual(participant.prepare(), "ready")
        running.assert_not_called()
        self.assertTrue(is_locked(self.paths.directory / "runner.lock"))
        self.assertEqual(set(participant.storage), {self.paths.home})
        self.assertEqual(set(participant.runtimes), {self.paths.home})
        with (
            self.assertRaisesRegex(DesktopServiceError, "service_busy"),
            locked(self.paths.directory / "runner.lock"),
        ):
            self.fail("A competing runner acquired preparation's gate")
        self.custody.close()
        self.assert_released()
        self.assertEqual(hashlib.sha256(database.read_bytes()).digest(), before)
        self.assertEqual(self.paths.selection.read_bytes(), selected)

    def test_busy_runtime_keeps_acquired_gate_until_caller_cancels_without_replay(self):
        participant = self.preparation()
        with (
            _acquire_installed_runtime_lock(self.paths.home),
            self.assertRaises(WebShellRuntimeAlreadyActiveError),
        ):
            participant.prepare()
        self.assertTrue(is_locked(self.paths.directory / "runner.lock"))
        with self.assertRaisesRegex(DesktopServiceError, "update_incomplete"):
            participant.prepare()
        self.custody.close()
        self.assert_released()

    def test_changed_storage_after_acquisition_cannot_report_ready(self):
        participant = self.preparation()
        with (
            patch.object(maintenance, "capture_settled_binding", return_value=object()),
            self.assertRaisesRegex(DesktopServiceError, "storage_selection_changed"),
        ):
            participant.prepare()
        self.assertTrue(is_locked(self.paths.directory / "runner.lock"))
        self.custody.close()
        self.assert_released()

    def test_private_inventory_drift_before_preparation_acquires_nothing(self):
        participant = self.preparation()
        self.snapshot.require_current.side_effect = DesktopServiceError("registration_changed")
        with self.assertRaisesRegex(DesktopServiceError, "registration_changed"):
            participant.prepare()
        self.assertFalse(participant.started)
        self.assertFalse(participant.runner_gates)
        self.assert_released()

    def test_plan_must_match_update_and_original_consumer_before_acquiring(self):
        for plan in (replace(self.plan, update_id=str(uuid4())), SimpleNamespace()):
            with (
                self.subTest(plan=type(plan)),
                self.assertRaisesRegex(DesktopServiceError, "invalid_update_registration"),
            ):
                self.preparation(plan)
        self.assert_released()

    def test_failed_running_prepare_remains_available_to_owner_cancellation(self):
        group = MagicMock()
        group.prepare.return_value = "unavailable"
        group.cancel.return_value = "postponed"
        owner = direct_update._PackageOwnerUpdate.__new__(direct_update._PackageOwnerUpdate)
        owner.snapshot = self.snapshot
        owner.inspected = SimpleNamespace(
            plans=(replace(self.plan, was_running=True),),
            intent=SimpleNamespace(update_id=self.update, selection_digest="c" * 64),
        )
        owner._custody = self.custody
        owner._require, owner._phase, owner._unchanged = MagicMock(), MagicMock(), MagicMock()
        with patch.object(updates, "InstanceUpdateGroup", return_value=group):
            with self.assertRaisesRegex(DesktopServiceError, "update_postponed"):
                owner.prepare()
            self.assertIs(owner._group, group)
            self.assertEqual(owner.cancel(), "postponed")
        group.prepare.assert_called_once_with(timeout_seconds=15)
        group.cancel.assert_called_once_with(timeout_seconds=15)
        group.stop.assert_not_called()
        owner._phase.assert_any_call("cancelled")
        self.assert_released()

    def test_unknown_cancellation_cannot_be_journalled_as_cancelled(self):
        owner = direct_update._PackageOwnerUpdate.__new__(direct_update._PackageOwnerUpdate)
        owner._require, owner._phase, owner._group = MagicMock(), MagicMock(), MagicMock()
        owner._group.cancel.return_value = "unavailable"
        with self.assertRaisesRegex(DesktopServiceError, "update_incomplete"):
            owner.cancel()
        owner._phase.assert_called_once_with("cancelling")

    def test_windows_running_preparation_fences_admission_until_before_cancellation(self):
        group, transfer = MagicMock(), MagicMock()
        group.prepare.return_value = "ready"
        events = []

        @contextmanager
        def reservation(home):
            self.assertEqual(home, self.paths.home)
            events.append("reserved")
            try:
                yield transfer
            finally:
                events.append("released")

        def cancel(**_kwargs):
            events.append("cancelled")
            return "postponed"

        group.cancel.side_effect = cancel
        participant = self.preparation(replace(self.plan, was_running=True))
        with (
            patch.object(sys, "platform", "win32"),
            patch.object(windows, "user_sid", return_value="S-1-5-21-1-2-3-1001"),
            patch.object(updates, "InstanceUpdateGroup", return_value=group),
            patch(
                "branespace.bootstrap.storage.runtime.windows_storage_transfer",
                side_effect=reservation,
            ),
        ):
            self.assertEqual(participant.prepare(), "ready")
        self.assertEqual(participant.transfers, {self.paths.home: transfer})
        self.assertEqual(events, ["reserved"])
        owner = updates._WindowsPackagePreparation.__new__(updates._WindowsPackagePreparation)
        owner._require, owner._phase = MagicMock(), MagicMock()
        owner.preparation, owner.custody = participant, self.custody
        owner.cancel()
        self.assertEqual(events, ["reserved", "released", "cancelled"])
        transfer.claim.assert_not_called()
        group.stop.assert_not_called()

    def protocol(self, commands, *, bad_binding=False, running=False, snapshot_exit_error=False):
        raw = (
            "branespace.windows_package_preparation.v1\n"
            + self.update
            + "\n"
            + "d" * 64
            + "\n"
            + "e" * 64
            + "\n"
            + "b" * 64
            + "\n/installed\nowned-records\n"
        ).encode()
        digest = hashlib.sha256(raw).hexdigest().encode()

        def frame(body):
            return len(body).to_bytes(4, "big") + body

        incoming = frame(raw) + b"".join(
            frame(command.encode() + b"\n" + (b"0" * 64 if bad_binding else digest) + b"\n")
            for command in commands
        )
        plan = replace(self.plan, was_running=running)
        observations = []
        active = False

        @contextmanager
        def inspect(*_args, **_kwargs):
            nonlocal active
            active = True
            try:
                yield self.snapshot, ((plan,), (None,))
            finally:
                active = False
                if snapshot_exit_error:
                    raise DesktopServiceError("fixture private path must never be forwarded")

        class FragmentedInput(io.BytesIO):
            def read(self, size):
                return super().read(min(size, 3))

        paths = self.paths

        class ObservedOutput(io.BytesIO):
            def write(self, value):
                phase = value[4:].split(b"\n")[0]
                observations.append((phase, active, is_locked(paths.directory / "runner.lock")))
                return super().write(value)

        output = ObservedOutput()
        with (
            patch.object(windows, "user_sid", return_value="S-1-5-21-1-2-3-1001"),
            patch.object(
                registrations,
                "_package_owner_records",
                return_value=(self.paths, (b"owned-records\n",)),
            ),
            patch.object(application, "app_spec", return_value=plan.after.spec),
            patch.object(direct_update, "inspect_package_update", side_effect=inspect),
            patch(
                "branespace.bootstrap.windows.custody.create_private_directory",
                side_effect=lambda path: path.mkdir(mode=0o700),
            ),
        ):
            self.snapshot.sha256 = "a" * 64
            result = updates._windows_preparation_session(
                FragmentedInput(incoming), output, Path("/candidate"), self.update
            )
        responses, encoded = [], io.BytesIO(output.getvalue())
        while length := encoded.read(4):
            body = encoded.read(int.from_bytes(length, "big"))
            phase, binding, empty = body.split(b"\n")
            self.assertEqual((binding, empty), (digest, b""))
            responses.append(phase.decode())
        attempt = self.paths.directory.parent.parent / "package-updates" / self.update
        return result, responses, observations, attempt

    def test_protocol_terminal_reply_follows_private_custody_and_snapshot_exit(self):
        result, responses, observations, attempt = self.protocol(["prepare", "cancel"])
        self.assertEqual((result, responses), (0, ["inspected", "ready", "cancelled"]))
        self.assertEqual(
            observations,
            [(b"inspected", True, False), (b"ready", True, True), (b"cancelled", False, False)],
        )
        self.assertEqual(read_json(attempt / "state.json")["phase"], "cancelled")
        self.assert_released()

    def test_protocol_completion_reply_follows_private_custody_and_snapshot_exit(self):
        for fail_exit in (False, True):
            self.update = str(uuid4())
            self.plan = replace(self.plan, update_id=self.update)
            with (
                patch("branespace.app.runtime.custody.application.windows_update_reservation"),
                patch.object(windows.WindowsUserTask, "require_retirement_ready"),
                patch("branespace.app.runtime.web_shell.release_custody.verify_web_shell_release"),
                patch(
                    "branespace.app.runtime.custody.registration_update.publish_registration_update"
                ),
                patch(
                    "branespace.app.runtime.custody.registration_update.publish_windows_package_registration_update"
                ),
                patch(
                    "branespace.app.runtime.custody.registration_update.complete_windows_stopped_registration_update"
                ),
            ):
                result, replies, observed, attempt = self.protocol(
                    ["prepare", "stop", "backup", "admit", "select", "publish", "complete"],
                    snapshot_exit_error=fail_exit,
                )
            self.assertEqual(result, int(fail_exit))
            self.assertEqual(replies[-1], "unavailable" if fail_exit else "completed")
            if not fail_exit:
                self.assertEqual(observed[-1], (b"completed", False, False))
            self.assertEqual(read_json(attempt / "state.json")["phase"], "completed")
            self.assert_released()

    def test_protocol_lost_peer_cancels_pre_stop_custody_without_claiming_confirmation(self):
        result, responses, _observations, attempt = self.protocol(["prepare"])
        self.assertEqual((result, responses), (1, ["inspected", "ready", "unavailable"]))
        self.assertEqual(read_json(attempt / "state.json")["phase"], "cancelled")
        self.assert_released()

    def test_protocol_mismatched_binding_cannot_prepare(self):
        result, responses, _observations, attempt = self.protocol(["prepare"], bad_binding=True)
        self.assertEqual((result, responses), (1, ["inspected", "unavailable"]))
        self.assertEqual(read_json(attempt / "state.json")["phase"], "cancelled")
        self.assert_released()

    def test_protocol_refuses_stop_and_repeated_prepare_without_replaying(self):
        for commands in (["prepare", "prepare"], ["stop"]):
            self.update = str(uuid4())
            self.plan = replace(self.plan, update_id=self.update)
            result, responses, _observations, attempt = self.protocol(commands)
            self.assertEqual(result, 1)
            self.assertEqual(responses[-1], "unavailable")
            self.assertEqual(responses.count("ready"), int(commands[0] == "prepare"))
            self.assertEqual(read_json(attempt / "state.json")["phase"], "cancelled")
            self.assert_released()

    def test_stopped_protocol_retains_journal_and_never_cancels_after_dispatch(self):
        for ending in ([], ["stop"], ["cancel"]):
            self.update = str(uuid4())
            self.plan = replace(self.plan, update_id=self.update)
            with (
                patch("branespace.app.runtime.custody.application.windows_update_reservation"),
                patch.object(windows.WindowsUserTask, "require_retirement_ready") as idle,
            ):
                result, responses, _observations, attempt = self.protocol(
                    ["prepare", "stop", *ending]
                )
            self.assertEqual(
                (result, responses), (1, ["inspected", "ready", "stopped", "unavailable"])
            )
            self.assertEqual(read_json(attempt / "state.json")["phase"], "stopped")
            idle.assert_called_once_with(self.selected)
            self.assert_released()

    def test_update_only_stopped_protocol_observes_no_task_and_preserves_storage(self):
        write_bytes(self.paths.update_only, workspace_definition(self.paths, self.selected))
        original = database_path(self.paths.home).read_bytes()
        with (
            patch("branespace.app.runtime.custody.application.windows_update_reservation"),
            patch.object(windows, "_task_request", return_value={"registered": False}) as scheduler,
            patch.object(updates, "InstanceUpdateGroup") as group,
        ):
            _, replies, _, attempt = self.protocol(["prepare", "stop"])
        self.assertEqual(replies[:3], ["inspected", "ready", "stopped"])
        self.assertEqual(read_json(attempt / "state.json")["phase"], "stopped")
        scheduler.assert_called_once_with(self.paths, "inspect", self.selected)
        group.assert_not_called()
        self.assertEqual(database_path(self.paths.home).read_bytes(), original)
        self.assert_released()

    def test_backup_gate_cannot_be_skipped_or_replayed(self):
        for ending, phase in (
            (["admit"], "stopped"),
            (["backup", "backup"], "backed_up"),
            (["hold", "backup", "hold", "cancel"], "backed_up"),
        ):
            self.update = str(uuid4())
            self.plan = replace(self.plan, update_id=self.update)
            with (
                patch("branespace.app.runtime.custody.application.windows_update_reservation"),
                patch.object(windows.WindowsUserTask, "require_retirement_ready"),
            ):
                result, replies, _observations, attempt = self.protocol(
                    ["prepare", "stop", *ending]
                )
            self.assertEqual(result, 1)
            self.assertEqual(replies[-1], "unavailable")
            self.assertNotIn("admitted", replies)
            self.assertEqual(replies.count("backed_up"), int("backup" in ending))
            self.assertEqual(read_json(attempt / "state.json")["phase"], phase)
            self.assert_released()

    def test_failed_capture_retains_backup_phase_without_admission(self):
        with (
            patch("branespace.app.runtime.custody.application.windows_update_reservation"),
            patch.object(windows.WindowsUserTask, "require_retirement_ready"),
            patch(
                "branespace.app.runtime.custody.personal_backup.capture_update_backups",
                side_effect=OSError("Uncertain native backup"),
            ) as capture,
        ):
            result, replies, _observations, attempt = self.protocol(
                ["prepare", "stop", "backup", "admit"]
            )
        self.assertEqual((result, replies), (1, ["inspected", "ready", "stopped", "unavailable"]))
        capture.assert_called_once()
        self.assertEqual(read_json(attempt / "state.json")["phase"], "backing_up")
        self.assert_released()

    def test_missing_native_reservation_cannot_stop_or_admit_storage(self):
        with (
            patch(
                "branespace.app.runtime.custody.application.windows_update_reservation",
                side_effect=OSError("fixture absent hold"),
            ),
            patch.object(windows.WindowsUserTask, "require_retirement_ready") as idle,
        ):
            result, responses, _observations, attempt = self.protocol(["prepare", "stop"])
        self.assertEqual((result, responses), (1, ["inspected", "ready", "unavailable"]))
        self.assertEqual(read_json(attempt / "state.json")["phase"], "cancelled")
        idle.assert_not_called()
        self.assert_released()

    def test_unconfirmed_retirement_keeps_received_custody_and_stop_journal(self):
        from branespace.app.runtime.custody import handoff

        participant = self.preparation(replace(self.plan, was_running=True))
        participant.transfers[self.paths.home] = MagicMock()
        participant.group = MagicMock()
        participant.group.stop.return_value = "stopped"
        participant.group.observations = (
            handoff.InstanceUpdateObservation(
                self.paths.home, str(uuid4()), self.update, "c" * 64, "stopped"
            ),
        )
        owner = updates._WindowsPackagePreparation.__new__(updates._WindowsPackagePreparation)
        owner.owner = participant.owner
        owner.active, owner.state = True, "prepared"
        owner.preparation, owner.custody = participant, self.custody
        owner.installed, owner.received = Path("/inert-installed"), {}
        owner.attempt = self.paths.directory / "fixture-stop"
        owner.attempt.mkdir(mode=0o700)
        receipt = MagicMock()
        receipt.retire.side_effect = control_error = OSError("fixture acknowledgement lost")
        with (
            patch("branespace.app.runtime.custody.application.windows_update_reservation"),
            patch.object(handoff, "prepare_windows_update_retirement", return_value=receipt),
            self.assertRaises(OSError) as caught,
        ):
            owner.stop()
        self.assertIs(caught.exception, control_error)
        self.assertEqual(owner.received, {self.paths.home: receipt})
        receipt.close.assert_not_called()
        participant.transfers[self.paths.home].claim.assert_not_called()
        with self.assertRaises(DesktopServiceError):
            owner.cancel()
        owner.close()
        receipt.close.assert_called_once()
        participant.group.cancel.assert_not_called()
        self.assertEqual(read_json(owner.attempt / "state.json")["phase"], "stopping")

    def test_protocol_admission_requires_stop_and_retains_nonterminal_success(self):
        result, responses, _observations, attempt = self.protocol(["admit"])
        self.assertEqual((result, responses), (1, ["inspected", "unavailable"]))
        self.assertEqual(read_json(attempt / "state.json")["phase"], "cancelled")
        for ending in ([], ["admit"], ["cancel"]):
            self.update = str(uuid4())
            self.plan = replace(self.plan, update_id=self.update)
            with (
                patch("branespace.app.runtime.custody.application.windows_update_reservation"),
                patch.object(windows.WindowsUserTask, "require_retirement_ready"),
                patch("branespace.app.runtime.web_shell.release_custody.verify_web_shell_release"),
            ):
                result, responses, _observations, attempt = self.protocol(
                    ["prepare", "stop", "backup", "admit", *ending]
                )
            self.assertEqual(
                (result, responses),
                (1, ["inspected", "ready", "stopped", "backed_up", "admitted", "unavailable"]),
            )
            self.assertEqual(read_json(attempt / "state.json")["phase"], "storage_admitted")
            self.assert_released()

    def test_protocol_selection_requires_admission_and_never_claims_completion(self):
        for ending in ([], ["select"], ["cancel"]):
            self.update = str(uuid4())
            self.plan = replace(self.plan, update_id=self.update)
            with (
                patch("branespace.app.runtime.custody.application.windows_update_reservation"),
                patch.object(windows.WindowsUserTask, "require_retirement_ready"),
                patch("branespace.app.runtime.web_shell.release_custody.verify_web_shell_release"),
                patch(
                    "branespace.app.runtime.custody.registration_update.publish_registration_update"
                ) as publish,
            ):
                result, responses, _observations, attempt = self.protocol(
                    ["prepare", "stop", "backup", "admit", "select", *ending]
                )
            self.assertEqual(
                (result, responses),
                (
                    1,
                    [
                        "inspected",
                        "ready",
                        "stopped",
                        "backed_up",
                        "admitted",
                        "selected",
                        "unavailable",
                    ],
                ),
            )
            publish.assert_called_once()
            self.assertEqual(read_json(attempt / "state.json")["phase"], "selected")
            self.assert_released()

    def test_protocol_prior_request_is_retained_and_never_replayed(self):
        self.protocol(["cancel"])
        result, responses, _observations, attempt = self.protocol(["prepare", "cancel"])
        self.assertEqual((result, responses), (1, ["unavailable"]))
        self.assertEqual(read_json(attempt / "state.json")["phase"], "cancelled")
        self.assert_released()

    def test_protocol_unknown_cancellation_keeps_journal_and_does_not_retry(self):
        group = MagicMock()
        group.prepare.return_value = "ready"
        group.cancel.return_value = "unavailable"
        with patch.object(updates, "InstanceUpdateGroup", return_value=group):
            result, responses, _observations, attempt = self.protocol(
                ["prepare", "cancel"], running=True
            )
        self.assertEqual((result, responses), (1, ["inspected", "ready", "unavailable"]))
        self.assertEqual(read_json(attempt / "state.json")["phase"], "cancelling")
        group.cancel.assert_called_once_with(timeout_seconds=15)
        group.stop.assert_not_called()

    def test_protocol_snapshot_cleanup_failure_cannot_publish_terminal_success(self):
        result, responses, _observations, _attempt = self.protocol(
            ["prepare", "cancel"], snapshot_exit_error=True
        )
        self.assertEqual((result, responses), (1, ["inspected", "ready", "unavailable"]))
        self.assert_released()


class WindowsTaskRetirementReadinessTests(unittest.TestCase):
    def test_idle_exact_registration_requires_no_scheduler_mutation(self):
        for state in (1, 3):
            agent = windows.WindowsUserTask(None)
            agent._request = MagicMock(
                return_value={"registered": True, "state": state, "instances": 0}
            )
            selected = object()
            agent.settle_retirement(selected)
            agent._request.assert_called_once_with("inspect", selected)

    def test_busy_unknown_or_missing_task_is_refused_without_signalling(self):
        for registered, state, instances in (
            (False, 0, 0),
            (True, 4, 0),
            (True, 3, 1),
            (True, 2, 0),
            (True, 0, 0),
        ):
            agent = windows.WindowsUserTask(None)
            agent._request = MagicMock(
                return_value={"registered": registered, "state": state, "instances": instances}
            )
            selected = object()
            with self.assertRaises(DesktopServiceError):
                agent.settle_retirement(selected)
            agent._request.assert_called_once_with("inspect", selected)


if __name__ == "__main__":
    unittest.main()


class WindowsPrivateSelectionDefinitionTests(unittest.TestCase):
    def test_windows_selection_uses_task_definition_and_refuses_changed_definition(self):
        from branespace.app.runtime.desktop.selection import load

        paths, selected = prepared(self, platform=sys.platform)
        replacement = replace(
            selected,
            spec=replace(selected.spec, expected_compatibility_record_sha256="sha256:" + "b" * 64),
        )
        native_paths = replace(paths, platform="win32", local_state_home=paths.directory.parents[2])
        consumer = registrations.RegisteredConsumer(
            native_paths, selected, hashlib.sha256(b"native definition").hexdigest()
        )
        snapshot = registrations.RegistrationSnapshot.__new__(registrations.RegistrationSnapshot)
        snapshot._current_consumers = (consumer,)
        snapshot.require_current = MagicMock()
        snapshot._capture_matches = MagicMock(return_value=True)
        with (
            patch.object(
                registrations,
                "_startup_definition",
                side_effect=AssertionError("POSIX startup file"),
            ),
            patch.object(windows, "definition", return_value=b"changed") as definition,
        ):
            with self.assertRaisesRegex(DesktopServiceError, "registration_changed"):
                snapshot._publish_selection(consumer, replacement)
            self.assertEqual(load(paths), selected)
            self.assertEqual(snapshot._current_consumers, (consumer,))
            definition.return_value = b"native definition"
            snapshot._publish_selection(consumer, replacement)
        self.assertEqual(load(paths), replacement)
        self.assertEqual(snapshot._current_consumers[0].selection, replacement)


class RunningPackageArtifactTests(unittest.TestCase):
    """Exercise the rehearsal's actual archive writer and startup preconditions."""

    def setUp(self):
        from tests.unit.release.web_shell_delivery.windows_tasks import running_package_support

        self.support = running_package_support
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = ensure_home(self.root / "home")
        self.runtime = self.root / "prepared application" / "runtime"
        self.runtime.mkdir(parents=True)
        (self.runtime / "desktop-runtime.json").write_text("{}\n")
        (self.runtime / "branespace-ca.pem").write_bytes(b"synthetic CA bytes\n")

    def test_completion_failure_survives_runner_handling_without_replay_or_raw_details(self):
        paths = SimpleNamespace(home=self.home)
        error = DesktopServiceError("private callback input")
        callback = MagicMock(side_effect=error)
        caught = []

        def run(actual_paths, **options):
            self.assertIs(actual_paths, paths)
            self.assertIs(options["native_custody"], custody)
            try:
                options["on_running"]()
            except DesktopServiceError as failure:
                caught.append(failure)
            return 0

        custody = object()
        owner = SimpleNamespace(_run_owned=run)
        self.support._runner_completion_diagnostics(self.home, owner)
        self.assertEqual(owner._run_owned(paths, native_custody=custody, on_running=callback), 0)
        self.assertEqual(caught, [error])
        callback.assert_called_once_with()
        files = list((self.home / "logs").glob("fixture-update-*.json"))
        self.assertEqual(len(files), 1)
        record = json.loads(files[0].read_bytes())
        self.assertEqual(record["stage"], "completion")
        self.assertEqual(record["exception"], "DesktopServiceError")
        self.assertIn("ready", [frame["function"] for frame in record["frames"]])
        self.assertNotIn("private callback input", files[0].read_text())

    def test_pending_recovery_diagnostics_preserve_original_failure(self):
        @contextmanager
        def inspect(*args):
            yield "original inspection"

        owner = SimpleNamespace(_pending_package_snapshot=inspect)
        self.support._owner_preflight_diagnostics(self.home, owner, "_pending_package_snapshot")
        with (
            self.assertRaisesRegex(ValueError, "private repair input"),
            owner._pending_package_snapshot() as value,
        ):
            self.assertEqual(value, "original inspection")
            raise ValueError("private repair input")
        records = list((self.home / "logs").glob("fixture-update-*.json"))
        self.assertEqual(len(records), 1)
        self.assertEqual(json.loads(records[0].read_bytes())["stage"], "participant")
        self.assertNotIn("private repair input", records[0].read_text())

    def test_repair_checkpoint_detects_backup_replacement_without_mutation(self):
        paths = SimpleNamespace(directory=self.home / "desktop/registration")
        identity, update, capture = (str(uuid4()) for _ in range(3))
        attempt = self.home / "package-updates" / update
        archive = attempt / ("backup-capture-" + capture)
        archive.mkdir(parents=True)
        record = attempt / ("backup-" + identity + ".json")
        record.write_text(
            json.dumps(
                {"backup_required": True, "manifest_digest": "fixture", "capture_ids": [capture]}
            )
        )
        (attempt / "request").write_bytes(b"original public request")
        (attempt / "intent.json").write_text('{"fixture": "original intent"}')
        dump = archive / "core.dump"
        dump.write_bytes(b"original backup")
        for path in attempt.rglob("*"):
            if path.is_file():
                path.chmod(0o600)
        before = {path: path.read_bytes() for path in attempt.rglob("*") if path.is_file()}
        first = self.support.interruption_evidence(paths, identity, update)
        self.assertEqual(first, self.support.interruption_evidence(paths, identity, update))
        self.assertEqual(before, {path: path.read_bytes() for path in before})
        dump.write_bytes(b"different backup")
        self.assertNotEqual(first, self.support.interruption_evidence(paths, identity, update))
        record.write_text(
            json.dumps(
                {
                    "backup_required": True,
                    "manifest_digest": "fixture",
                    "capture_ids": [capture, str(uuid4())],
                }
            )
        )
        with self.assertRaises(AssertionError):
            self.support.interruption_evidence(paths, identity, update)

    def test_explicit_fixture_repair_preserves_original_id_and_refuses_ambiguous_attempts(self):
        powershell = shutil.which("pwsh") or shutil.which("powershell.exe")
        if powershell is None:
            self.skipTest("PowerShell is required for native fixture command planning")
        script = self.root / "plan.ps1"
        script.write_text(r"""
param([string]$Fixture,[string]$Work)
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$utf8=[Text.UTF8Encoding]::new($false)
$tokens=$null; $errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($Fixture,[ref]$tokens,[ref]$errors)
if($errors.Count){throw 'Fixture syntax is invalid.'}
$functions=@($ast.FindAll({param($node)
    $node -is [Management.Automation.Language.FunctionDefinitionAst] -and
    $node.Name -in @('JsonFile','PlanUpdate')
},$false))
if($functions.Count -ne 2){throw 'Fixture plan functions changed.'}
. ([scriptblock]::Create(($functions|ForEach-Object {$_.Extent.Text}) -join "`n"))
$selection=@{payload=@{version='0.1.0';compatibility_sha256=('a'*64);archive_sha256=('b'*64);archive_bytes=123};pin=('c'*64)}
function Refused($mode) {
    try{$null=PlanUpdate $mode $Work $selection 'S-1-5-21-1-2-3-4'}catch{return}
    throw 'Unexpectedly admitted a duplicate or unproven attempt.'
}
Refused Repair
$interrupted=PlanUpdate Interrupt $Work $selection 'S-1-5-21-1-2-3-4'
$update=$interrupted.update_id
if(-not $interrupted.start.Arguments.EndsWith(' retain-published')){throw 'Not an interruption.'}
$original=[IO.File]::ReadAllBytes((Join-Path $Work 'update-attempt.json'))
Refused Interrupt
Refused Update
Refused Repair
$result=Join-Path $Work 'interruption-result.json'
$marker="candidate-ready`r`npreparation-published-and-reservation-retained=1`r`n"
foreach($variant in @('wrong-id','failed-native','missing-marker')) {
    JsonFile $result @{
        update_id=$(if($variant -ceq 'wrong-id'){[guid]::NewGuid().ToString()}else{$update})
        native_exit=$(if($variant -ceq 'failed-native'){75}else{0})
        native_output=$(if($variant -ceq 'missing-marker'){'candidate-ready'}else{$marker})
    }
    Refused Repair
    if(Test-Path (Join-Path $Work 'repair-attempt.json')){throw 'Failed inspection wrote a repair attempt.'}
}
JsonFile $result @{update_id=$update;native_exit=0;native_output=$marker}
$repair=PlanUpdate Repair $Work $selection 'S-1-5-21-1-2-3-4'
if($repair.update_id -cne $update -or $repair.log -cne 'repair' -or
    $repair.start.FileName -cne (Join-Path $Work 'payload/BranespaceInstaller.exe') -or
    -not $repair.start.Arguments.StartsWith(('repair "{0}" {1} ' -f (Join-Path $Work 'application'),$update))){
    throw 'Repair did not retain product entry and original request.'
}
Refused Repair
$retained=[IO.File]::ReadAllBytes((Join-Path $Work 'update-attempt.json'))
if([Convert]::ToBase64String($original) -cne [Convert]::ToBase64String($retained)){
    throw 'Original evidence changed.'
}
[ordered]@{passed=$true;original_request_preserved=$true;unproven_repairs_refused=$true;no_process_started=$true}|ConvertTo-Json
""")
        result = subprocess.run(
            [
                powershell,
                "-NoProfile",
                "-NonInteractive",
                "-File",
                str(script),
                str(Path(__file__).with_name("running_package_vm.ps1")),
                str(self.root),
            ],
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            json.loads(result.stdout),
            {
                "passed": True,
                "original_request_preserved": True,
                "unproven_repairs_refused": True,
                "no_process_started": True,
            },
        )

    def archive(self, *, refused=False):
        powershell = shutil.which("pwsh") or shutil.which("powershell.exe")
        if powershell is None:
            self.skipTest("PowerShell is required for the fixture archive round trip")
        script = self.root / "archive.ps1"
        script.write_text(r"""
param([string]$Fixture,[string]$Content,[string]$Archive)
$ErrorActionPreference='Stop'
$tokens=$null; $errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($Fixture,[ref]$tokens,[ref]$errors)
if($errors.Count){throw 'Fixture syntax is invalid.'}
$functions=@($ast.FindAll({param($node)
    $node -is [Management.Automation.Language.FunctionDefinitionAst] -and
    $node.Name -ceq 'ArchiveApplication'
},$false))
if($functions.Count -ne 1){throw 'Archive function is not unique.'}
. ([scriptblock]::Create($functions[0].Extent.Text))
ArchiveApplication $Content $Archive
""")
        target = self.root / "application.zip"
        result = subprocess.run(
            [
                powershell,
                "-NoProfile",
                "-NonInteractive",
                "-File",
                str(script),
                str(Path(__file__).with_name("running_package_vm.ps1")),
                str(self.runtime.parent),
                str(target),
            ],
            capture_output=True,
            text=True,
            timeout=20,
        )
        if refused:
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertIn("Indirect fixture archive input", result.stderr)
        else:
            self.assertEqual(result.returncode, 0, result.stderr)
        return target

    def test_archive_round_trip_preserves_empty_tls_directory_and_file_bytes(self):
        from branespace.app.runtime.desktop import tls

        (self.runtime / "branespace-ca.d").mkdir()
        payload = self.runtime / "Lib" / "fixture.bin"
        payload.parent.mkdir()
        payload.write_bytes(bytes(range(256)) * 1024)
        (self.runtime.parent / "plugins").mkdir()
        target = self.root / "unpacked"
        with zipfile.ZipFile(self.archive()) as archive:
            self.assertEqual(archive.getinfo("runtime/branespace-ca.d/").file_size, 0)
            self.assertEqual(archive.read("runtime/Lib/fixture.bin"), payload.read_bytes())
            archive.extractall(target)
        self.assertTrue((target / "plugins").is_dir())
        with patch.object(tls.sys, "base_prefix", str(target / "runtime")):
            environment = tls.bundled_tls_environment()
        self.assertEqual(environment["SSL_CERT_DIR"], str(target / "runtime/branespace-ca.d"))
        self.assertEqual(list((target / "runtime/branespace-ca.d").iterdir()), [])

    @unittest.skipIf(sys.platform == "win32", "Creating a link needs separate Windows authority")
    def test_archive_refuses_indirect_input(self):
        (self.runtime / "linked.pem").symlink_to(self.runtime / "branespace-ca.pem")
        self.archive(refused=True)

    def test_incomplete_runtime_refuses_before_owner_preflight_or_shutdown(self):
        from branespace.app.runtime.desktop import tls

        owner = SimpleNamespace(inspect_package_update=MagicMock(return_value=nullcontext(1)))
        inspect = owner.inspect_package_update
        self.support._owner_preflight_diagnostics(self.home, owner)
        with patch.object(tls.sys, "base_prefix", str(self.runtime)):
            with (
                self.assertRaisesRegex(ValueError, "TLS trust is unavailable"),
                owner.inspect_package_update(),
            ):
                self.fail("Incomplete runtime reached update participant")
            inspect.assert_not_called()
            (self.runtime / "branespace-ca.d").mkdir()
            with owner.inspect_package_update() as value:
                self.assertEqual(value, 1)
            inspect.assert_called_once_with()
            (self.runtime / "branespace-ca.d" / "unexpected.pem").write_bytes(b"synthetic")
            with (
                self.assertRaisesRegex(ValueError, "TLS trust is unavailable"),
                owner.inspect_package_update(),
            ):
                self.fail("Unexpected certificate directory reached participant")
            inspect.assert_called_once_with()
        records = [
            json.loads(p.read_bytes()) for p in (self.home / "logs").glob("fixture-update-*")
        ]
        self.assertEqual([record["stage"] for record in records], ["runtime", "runtime"])

    def test_retirement_records_children_after_session_clears_its_collection(self):
        from branespace.app.runtime.web_shell.processes import CORE_UPDATE_STOP_EXIT_CODE

        children = [
            SimpleNamespace(
                role=role,
                process=SimpleNamespace(pid=pid, poll=lambda result=result: result),
                errors=SimpleNamespace(private_tail=lambda: b""),
            )
            for role, pid, result in (("Core", 101, CORE_UPDATE_STOP_EXIT_CODE), ("Shell", 102, 0))
        ]
        session = MagicMock(_children=children)
        session.wait.return_value = 0
        session.__exit__.side_effect = lambda *_args: session._children.clear()
        observed = self.support._observe_session(
            self.home, self.runtime.parent, "old", session, console_attached=False, in_job=True
        )
        with observed as running:
            self.assertEqual(running.wait(), 0)
        self.assertEqual(session._children, [])
        records = list((self.home / "logs").glob("fixture-runtime-*.json"))
        self.assertEqual(len(records), 1)
        record = json.loads(records[0].read_bytes())
        self.assertEqual(record["child_exits"], [CORE_UPDATE_STOP_EXIT_CODE, 0])
        self.assertEqual(record["state"], "settled")
        self.assertEqual(record["result"], 0)
        self.assertEqual([child["pid"] for child in record["children"]], [101, 102])
