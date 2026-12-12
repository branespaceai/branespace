"""Private handoff integrity and stale-operation refusal, using real files."""

import json
import unittest
from contextlib import nullcontext
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.app.runtime.custody.homebrew.attach import Attach
from branespace.app.runtime.custody.homebrew.checkpoint import (
    HOLD,
    Checkpoint,
    digest,
    require_no_handoff,
)
from branespace.app.runtime.custody.registrations import RegisteredConsumer
from branespace.app.runtime.desktop import application, launchd
from branespace.app.runtime.desktop.files import DesktopServiceError, json_bytes, write_bytes
from branespace.app.runtime.desktop.selection import workspace_definition
from branespace.bootstrap.storage.binding import CoreStorageBinding
from tests.unit.app.desktop.fixtures import prepared


class PrivateHandoffTests(unittest.TestCase):
    def setUp(self):
        self.paths, self.selection = prepared(self)
        self.binding = CoreStorageBinding(
            "storage.sqlite",
            "local",
            "core.storage.v1",
            "a" * 64,
            "core.sqlite3",
            str(uuid4()),
            str(uuid4()),
            str(uuid4()),
            "a" * 64,
        )
        self.consumer = RegisteredConsumer(
            self.paths, self.selection, digest(launchd.definition(self.paths, self.selection))
        )
        self.snapshot = SimpleNamespace(consumers=(self.consumer,), require_current=lambda: None)
        self.checkpoint = Checkpoint(self.paths, str(uuid4()))
        self.enterContext(
            patch(
                "branespace.app.runtime.custody.homebrew.checkpoint.capture_settled_binding",
                return_value=self.binding,
            )
        )
        self.checkpoint.capture(self.snapshot, (self.paths.home,), "c" * 64)

    def detached(self):
        self.checkpoint.advance("captured", "detaching")
        self.checkpoint.fence()
        self.checkpoint.advance("detaching", "detached")

    def test_preserves_exact_selection_identity_storage_and_running_state(self):
        (saved,) = self.checkpoint.consumers(request_digest="c" * 64)
        self.assertEqual(saved.selection, self.selection)
        self.assertEqual(saved.storage, self.binding)
        self.assertTrue(saved.was_running)
        self.assertEqual(saved.paths, self.paths)

    def test_captured_checkpoint_cannot_authorize_attach(self):
        with self.assertRaisesRegex(DesktopServiceError, "repair_required"):
            self.checkpoint.bind("d" * 64)

    def test_requires_a_known_definition_and_never_resumes_a_foreground_only_workspace(self):
        marker = digest(workspace_definition(self.paths, self.selection))
        for definition, running in (("b" * 64, ()), (marker, (self.paths.home,))):
            with self.subTest(definition=definition):
                checkpoint = Checkpoint(self.paths, str(uuid4()))
                saved = replace(self.consumer, definition_sha256=definition)
                snapshot = SimpleNamespace(consumers=(saved,), require_current=lambda: None)
                with self.assertRaisesRegex(DesktopServiceError, "invalid_homebrew_handoff"):
                    checkpoint.capture(snapshot, running, "c" * 64)
                self.assertFalse((checkpoint.path / "intent.json").exists())

    def test_first_candidate_cannot_be_rebound_by_old_rollback_hook(self):
        self.detached()
        self.checkpoint.bind("d" * 64)
        for candidate in ("a" * 64, "d" * 64):
            with (
                self.subTest(candidate=candidate),
                self.assertRaisesRegex(DesktopServiceError, "repair_required"),
            ):
                self.checkpoint.bind(candidate)
        self.assertEqual(self.checkpoint.state()["candidate_sha256"], "d" * 64)

    def test_capture_never_overwrites_an_existing_attempt(self):
        with self.assertRaises(FileExistsError):
            self.checkpoint.capture(self.snapshot, (), "c" * 64)
        self.assertTrue(self.checkpoint.consumers()[0].was_running)

    def test_foreign_request_is_rejected(self):
        with self.assertRaisesRegex(DesktopServiceError, "invalid_homebrew_handoff"):
            self.checkpoint.consumers(request_digest="e" * 64)

    def test_changed_selection_is_not_accepted_as_a_new_install(self):
        path = self.checkpoint.path / (self.paths.label + ".json")
        payload = json.loads(path.read_text())
        payload["selection"]["installation_id"] = str(uuid4())
        write_bytes(path, json_bytes(payload), replace=True)
        with self.assertRaisesRegex(DesktopServiceError, "invalid_homebrew_handoff"):
            self.checkpoint.consumers()

    def test_ticket_path_cannot_escape_private_checkpoint(self):
        path = self.checkpoint.path / "intent.json"
        payload = json.loads(path.read_text())
        payload["consumers"][0]["label"] = "../../selection"
        write_bytes(path, json_bytes(payload), replace=True)
        with self.assertRaisesRegex(DesktopServiceError, "invalid_homebrew_handoff"):
            self.checkpoint.consumers()

    def test_a_detached_or_uncertain_operation_keeps_startup_fenced(self):
        self.detached()
        with self.assertRaisesRegex(DesktopServiceError, "homebrew_repair_required"):
            require_no_handoff(self.paths)
        with self.assertRaisesRegex(DesktopServiceError, "homebrew_repair_required"):
            self.checkpoint.release_fences()
        self.assertTrue((self.paths.directory / HOLD).exists())

    def test_changed_fence_is_not_removed(self):
        self.detached()
        write_bytes(
            self.paths.directory / HOLD, json_bytes({"operation": str(uuid4())}), replace=True
        )
        with self.assertRaisesRegex(DesktopServiceError, "homebrew_repair_required"):
            self.checkpoint.require_fences()

    def test_recovery_can_repeat_its_own_fence_but_cannot_replace_another(self):
        self.detached()
        path = self.paths.directory / HOLD
        expected = path.read_bytes()
        self.checkpoint.fence()
        self.assertEqual(path.read_bytes(), expected)
        foreign = json_bytes({"operation": str(uuid4())})
        write_bytes(path, foreign, replace=True)
        with self.assertRaisesRegex(DesktopServiceError, "homebrew_repair_required"):
            self.checkpoint.fence()
        self.assertEqual(path.read_bytes(), foreign)

    def test_only_completed_own_operation_can_release_startup_fence(self):
        self.detached()
        self.checkpoint.bind("d" * 64)
        for before, after in zip(
            ("preparing", "prepared", "admitting", "admitted", "selected", "restarting"),
            ("prepared", "admitting", "admitted", "selected", "restarting", "completed"),
            strict=True,
        ):
            self.checkpoint.advance(before, after)
        self.checkpoint.release_fences()
        require_no_handoff(self.paths)


class AttachmentWorkflowTests(unittest.TestCase):
    """Real journals, files and locks; native manager and database ports are substituted.

    Real SQLite admission is covered by HomebrewStorageAdmissionTests. These
    scenarios exercise publication/start ordering at the private worker boundary.
    """

    def setUp(self):
        PrivateHandoffTests.setUp(self)
        PrivateHandoffTests.detached(self)
        self.paths.selection.unlink()
        self.after = replace(
            self.selection,
            spec=replace(
                self.selection.spec, expected_compatibility_record_sha256="sha256:" + "e" * 64
            ),
        )
        self.target = self.paths.home.parent / "Branespace.app"
        self.target.mkdir()
        self.request = SimpleNamespace(
            mode="attach",
            target=self.target,
            candidate="d" * 64,
            previous="a" * 64,
            checkpoint=lambda: self.checkpoint,
        )
        self.started = False
        self.enterContext(
            patch.object(
                launchd.LaunchAgent,
                "command",
                autospec=True,
                side_effect=lambda agent, *arguments, **_kwargs: (
                    0 if arguments == ("print", agent.domain) else 1
                ),
            )
        )
        self.agent = Mock(wraps=launchd.LaunchAgent(self.paths))
        self.agent.registered.return_value = False
        self.agent.start.side_effect = self.start_service
        self.shared = Mock()
        self.shared.require_active.side_effect = lambda: self.assertTrue(
            self.shared.activate.called
        )
        prefix = "branespace.app.runtime.custody.homebrew.attach."
        for name, value in (
            ("application.app_spec", self.selection.spec),
            ("_candidate_for_target", self.target),
            ("management.manager", self.agent),
            ("SharedPackageRegistration.for_selection", self.shared),
            ("personal_storage_maintenance", nullcontext(object())),
            ("personal_storage_runtime", nullcontext()),
            ("bundles.shared_fingerprint", "d" * 64),
        ):
            self.enterContext(patch(prefix + name, return_value=value))
        self.enterContext(
            patch(prefix + "management._runner_active", side_effect=lambda _: self.started)
        )
        self.enterContext(
            patch(
                prefix + "management._wait_ready",
                side_effect=lambda _: self.assertTrue(self.started),
            )
        )
        self.plans = SimpleNamespace(
            plans=(SimpleNamespace(after=self.after),),
            backup=self.backup,
            admit=self.admit,
            require_admitted=lambda: None,
        )
        self.enterContext(patch(prefix + "StoragePlans", return_value=self.plans))

    def backup(self):
        if self.checkpoint.state()["phase"] == "preparing":
            self.checkpoint.advance("preparing", "prepared")

    def admit(self):
        if self.checkpoint.state()["phase"] == "prepared":
            self.checkpoint.advance("prepared", "admitting")
            self.checkpoint.advance("admitting", "admitted")

    def start_service(self):
        from branespace.app.runtime.desktop.files import locked

        self.assertFalse((self.paths.directory / HOLD).exists())
        self.shared.require_active.assert_called()
        with locked(self.paths.directory / "runner.lock"):
            self.started = True  # Runtime locks have been released before launch.

    def attach(self):
        worker = Attach(self.request, self.target.parent / "retained")
        self.addCleanup(worker.close)
        worker.prepare()
        worker.stopped()
        worker.backup()
        worker.publish()
        return worker

    def test_service_restarts_only_after_public_registration_and_fence_release(self):
        worker = self.attach()
        self.assertTrue((self.paths.directory / HOLD).exists())
        self.agent.start.assert_not_called()
        self.assertEqual(worker.finish(), "completed")
        self.agent.start.assert_called_once()
        self.assertEqual(self.checkpoint.state()["phase"], "completed")

    def test_previous_stopped_selection_is_restored_without_start(self):
        # Capture another exact stopped operation, rather than editing retained facts.
        checkpoint = Checkpoint(self.paths, str(uuid4()))
        (self.paths.directory / HOLD).unlink()
        checkpoint.capture(self.snapshot, (), "c" * 64)
        checkpoint.advance("captured", "detaching")
        checkpoint.fence()
        checkpoint.advance("detaching", "detached")
        self.checkpoint = checkpoint
        worker = self.attach()
        worker.finish()
        self.agent.start.assert_not_called()
        self.assertTrue(self.paths.selection.exists())
        self.assertTrue(self.paths.plist.exists())

    def remember_stopped_workspace(self):
        (self.paths.directory / HOLD).unlink()
        marker = workspace_definition(self.paths, self.selection)
        write_bytes(self.paths.update_only, marker)
        consumer = replace(self.consumer, definition_sha256=digest(marker))
        self.checkpoint = Checkpoint(self.paths, str(uuid4()))
        snapshot = SimpleNamespace(consumers=(consumer,), require_current=lambda: None)
        self.checkpoint.capture(snapshot, (), "c" * 64)
        self.paths.update_only.unlink()
        PrivateHandoffTests.detached(self)

    def test_remembered_workspace_is_restored_without_a_login_item_even_after_repair(self):
        self.remember_stopped_workspace()
        worker = self.attach()
        self.assertEqual(
            self.paths.update_only.read_bytes(), workspace_definition(self.paths, self.after)
        )
        self.assertFalse(self.paths.plist.exists())
        worker.close()
        self.request.mode = "repair"
        worker = self.attach()
        self.assertEqual(worker.finish(), "completed")
        self.assertFalse(self.paths.plist.exists())
        self.agent.publish.assert_not_called()
        self.agent.start.assert_not_called()
        self.shared.require_active.assert_called()

    def test_remembered_workspace_refuses_an_unexpected_login_item_during_repair(self):
        self.remember_stopped_workspace()
        worker = self.attach()
        worker.close()
        write_bytes(self.paths.plist, launchd.definition(self.paths, self.after))
        self.request.mode = "repair"
        with self.assertRaises(DesktopServiceError):
            self.attach()
        self.assertTrue(self.paths.plist.exists())
        self.shared.activate.assert_not_called()
        self.agent.start.assert_not_called()

    def test_native_file_hold_prohibits_registration_activation_and_restart(self):
        worker = self.attach()
        marker = self.target.parent / ("." + self.target.name + ".branespace-update-pending")
        marker.write_text("retained native hold")
        with self.assertRaisesRegex(DesktopServiceError, "application_guard_unconfirmed"):
            worker.finish()
        self.shared.activate.assert_not_called()
        self.agent.start.assert_not_called()
        self.assertTrue((self.paths.directory / HOLD).exists())

    def test_failed_admission_keeps_registration_absent_and_cannot_be_replayed_automatically(self):
        self.plans.admit = Mock(side_effect=RuntimeError("unconfirmed storage"))
        with self.assertRaisesRegex(RuntimeError, "unconfirmed storage"):
            self.attach()
        self.assertFalse(self.paths.selection.exists())
        self.assertFalse(self.paths.plist.exists())
        self.agent.start.assert_not_called()
        self.assertTrue((self.paths.directory / HOLD).exists())

    def test_status_reports_recovery_even_when_removal_deleted_selection(self):
        result = application.observation(self.paths, self.selection.spec)
        self.assertEqual(result["state"], "needs_attention")
        self.assertEqual(result["reason"], "homebrew_repair_required")
        self.assertFalse(result["start_at_login"])


if __name__ == "__main__":
    unittest.main()
