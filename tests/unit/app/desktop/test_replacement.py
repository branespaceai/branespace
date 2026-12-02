import contextlib
import io
import json
import os
import plistlib
import shutil
import sys
import unittest
from dataclasses import replace
from unittest.mock import patch

from branespace.app.cli.main import main
from branespace.app.runtime.desktop import application, bundles, management, replacement, runner
from branespace.app.runtime.desktop.files import DesktopServiceError, json_bytes, write_bytes
from branespace.app.runtime.desktop.launchd import LaunchAgent
from branespace.app.runtime.desktop.selection import ServicePaths, load
from branespace.app.runtime.web_shell.installed_endpoints import _acquire_installed_runtime_lock
from branespace.app.runtime.web_shell.processes import WebShellRuntimeAlreadyActiveError
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from tests.unit.app.desktop.fixtures import NormalDirectUpdateFixture, prepared


@unittest.skipUnless(sys.platform in {"darwin", "linux"}, "Native POSIX direct update")
class NormalDirectUpdateTests(NormalDirectUpdateFixture, unittest.TestCase):
    """Real native/SQLite/registration composition; release authentication is synthetic."""

    @unittest.skipUnless(sys.platform == "linux", "Loaded systemd definition inspection")
    def test_loaded_dropin_refuses_before_preparation_or_replacement(self):
        from branespace.app.runtime.custody import direct_update
        from branespace.app.runtime.desktop.systemd import SystemdUserService

        before, state = bundles.fingerprint(self.app), self.paths.state.read_bytes()
        expected = self.inspect()["expected_update"]
        loaded = SystemdUserService(self.paths)._state() | {"DropInPaths": "/changed.conf"}
        with (
            patch.object(SystemdUserService, "_state", return_value=loaded),
            patch.object(direct_update, "_stage", side_effect=AssertionError("staged update")),
            self.assertRaisesRegex(DesktopServiceError, "registration_changed"),
        ):
            self.apply(expected)
        self.assertEqual(bundles.fingerprint(self.app), before)
        self.assertEqual(self.paths.state.read_bytes(), state)

    def repair_after_updater_exit(self, stage):
        import time

        from branespace.app.runtime.custody import direct_update
        from branespace.app.runtime.custody.registration_update import registration_update_pending
        from branespace.app.runtime.storage import maintenance
        from branespace.bootstrap.storage.maintenance import capture_settled_binding

        self.start_real_service()
        other = self.add_consumer(previous_core=True)
        original_state = other.state.read_bytes()
        service_pid = self.service.pid
        original = bundles.fingerprint(self.app)
        process = os.fork()
        if process == 0:
            try:
                swap, restart = bundles.swap, direct_update._restart
                stage_intent = maintenance.stage_maintenance

                def crash(*args, **kwargs):
                    if stage == "after_exchange":
                        swap(*args, **kwargs)
                    elif stage == "after_readiness":
                        restart(*args, **kwargs)
                    elif stage == "before_database_commit":
                        stage_intent(*args, **kwargs)
                    os._exit(42)  # Lose all updater descriptors without cleanup.

                owner, operation = {
                    "before_guard": (direct_update.NativeApplicationGuard, "__enter__"),
                    "before_receive": (direct_update, "_receive"),
                    "after_exchange": (bundles, "swap"),
                    "before_restart": (direct_update, "_restart"),
                    "after_readiness": (direct_update, "_restart"),
                    "after_database_commit": (maintenance, "publish_maintained_binding"),
                    "before_database_commit": (maintenance, "stage_maintenance"),
                }[stage]
                with patch.object(owner, operation, side_effect=crash):
                    self.apply()
            except BaseException:
                os._exit(77)
            os._exit(78)
        deadline = time.monotonic() + 40
        while True:
            settled, status = os.waitpid(process, os.WNOHANG)
            if settled:
                self.assertEqual(os.waitstatus_to_exitcode(status), 42)
                break
            if time.monotonic() >= deadline:
                os.kill(process, 15)  # Our still-unreaped fixture process only.
                os.waitpid(process, 0)
                self.fail("Disposable updater did not reach its interruption point")
            time.sleep(0.02)
        self.assertIsNone(self.service.poll())
        if stage in ("before_guard", "before_receive"):
            self.assertEqual(bundles.fingerprint(self.app), original)
        expected = self.inspect()
        if stage == "after_readiness":
            self.assertEqual(expected, {"state": "already_installed"})
        else:
            self.assertEqual(expected["state"], "update_repair_ready")
            self.assertEqual(expected["running_instances"], 1)
            result = self.apply(expected["expected_update"])
            self.assertEqual((result["instances"], result["restarted_instances"]), (2, 1))
        self.assertEqual(
            json.loads((self.root / "resume-process.json").read_text())["pid"], service_pid
        )
        self.assertIsNone(self.service.poll())
        self.assertEqual(management._origin(self.paths), self.metadata.shell_origin)
        self.assertEqual(other.state.read_bytes(), original_state)
        self.assertEqual(capture_settled_binding(other.home).selection_revision, 2)
        for paths in (self.paths, other):
            self.assertFalse(registration_update_pending(paths))

    def test_running_update_recovers_after_controller_exits_before_app_guard(self):
        self.repair_after_updater_exit("before_guard")

    def test_running_update_recovers_before_any_native_handles_were_dispatched(self):
        from branespace.app.runtime.custody import direct_update
        from branespace.app.runtime.web_shell.control import WebShellControlError

        inspect = direct_update.inspect_native_update_custody
        observations = []

        def not_yet_native(observation):
            observations.append(observation)
            if len(observations) == 1:
                raise WebShellControlError("Native custody response ended early.")
            return inspect(observation)

        with patch.object(
            direct_update, "inspect_native_update_custody", side_effect=not_yet_native
        ):
            self.repair_after_updater_exit("before_receive")
        self.assertGreater(len(observations), 1)

    def test_running_update_recovers_after_controller_exits_after_exchange(self):
        self.repair_after_updater_exit("after_exchange")

    def test_running_update_recovers_after_controller_exits_before_restart(self):
        self.repair_after_updater_exit("before_restart")

    def test_completed_running_update_is_observed_without_another_restart(self):
        self.repair_after_updater_exit("after_readiness")

    def test_running_update_recovers_committed_but_unpublished_database_admission(self):
        self.repair_after_updater_exit("after_database_commit")

    def test_running_update_recovers_before_database_admission_was_committed(self):
        self.repair_after_updater_exit("before_database_commit")

    def test_stopped_update_replaces_and_registers_without_start_or_pairing(self):
        from branespace.app.runtime.custody.registration_update import registration_update_pending
        from branespace.bootstrap.home.installed_runtime import load_installed_runtime_metadata
        from branespace.bootstrap.storage.maintenance import capture_settled_binding

        before, state = capture_settled_binding(self.home), self.paths.state.read_bytes()
        expected = self.inspect()
        self.assertEqual((expected["instances"], expected["running_instances"]), (1, 0))
        result = self.apply(expected["expected_update"])
        self.assertEqual((result["state"], result["restarted_instances"]), ("updated", 0))
        self.assertEqual(capture_settled_binding(self.home), before)
        self.assertEqual(load_installed_runtime_metadata(self.home), self.metadata)
        self.assertEqual(self.paths.state.read_bytes(), state)
        self.assertEqual(
            load(self.paths).spec.expected_compatibility_record_sha256, "sha256:" + "b" * 64
        )
        self.assertFalse(registration_update_pending(self.paths))
        self.assertEqual(bundles.fingerprint(self.app), bundles.fingerprint(self.candidate))
        attempt = self.app.parent / ".branespace-app-updates" / ("normal-" + result["update_id"])
        self.assertEqual(json.loads((attempt / "state.json").read_bytes())["phase"], "completed")
        self.assertTrue((attempt / "Retained.app").is_dir())

    def test_candidate_change_after_review_never_stops_or_replaces(self):
        expected, original = self.inspect()["expected_update"], bundles.fingerprint(self.app)
        (self.candidate / self.relative_resources / "candidate-version.txt").write_text("changed")
        with self.assertRaisesRegex(DesktopServiceError, "update_selection_changed"):
            self.apply(expected)
        self.assertEqual(bundles.fingerprint(self.app), original)
        self.assertFalse((self.app.parent / ".branespace-app-updates").exists())

    def test_exact_installed_candidate_is_a_noop_without_database_access(self):
        from branespace.app.runtime.custody import direct_update

        self.candidate.rename(self.root / "Unused.app")
        shutil.copytree(self.app, self.candidate)
        self.spec = replace(self.spec, expected_compatibility_record_sha256="sha256:" + "a" * 64)
        with patch.object(direct_update, "selected_core_binding") as storage:
            self.assertEqual(self.inspect(), {"state": "already_installed"})
            storage.assert_not_called()
        self.assertFalse((self.app.parent / ".branespace-app-updates").exists())

    def test_lost_exchange_acknowledgement_does_not_repeat_or_reverse(self):
        from branespace.app.runtime.custody.direct_update import DirectUpdateIncomplete

        swap = bundles.swap

        def lose_acknowledgement(*args):
            swap(*args)
            raise OSError("disposable exchange acknowledgement loss")

        with patch.object(bundles, "swap", side_effect=lose_acknowledgement) as exchange:
            with self.assertRaises(DirectUpdateIncomplete) as failure:
                self.apply()
            exchange.assert_called_once()
        self.assertEqual(failure.exception.phase, "replacing")
        self.assertEqual(bundles.fingerprint(self.app), bundles.fingerprint(self.candidate))
        self.assertEqual(load(self.paths), self.selected)
        self.assertTrue((self.app.parent / f".{self.app.name}.branespace-update-pending").exists())
        retained = next(self.app.parent.glob(".branespace-app-updates/normal-*/Retained.app"))
        changed = retained / self.relative_resources / "changed-fixture.txt"
        changed.write_text("changed")
        with self.assertRaisesRegex(DesktopServiceError, "replacement_changed"):
            self.inspect()
        changed.unlink()
        repair = self.inspect()
        self.assertEqual(repair["state"], "update_repair_ready")
        with patch.object(bundles, "swap", side_effect=AssertionError("exchange replay")):
            self.assertEqual(self.apply(repair["expected_update"])["state"], "updated")
        self.assertFalse((self.app.parent / f".{self.app.name}.branespace-update-pending").exists())

    def test_registration_failure_preserves_application_hold(self):
        from branespace.app.runtime.custody import direct_update

        with (
            patch.object(
                direct_update, "publish_registration_update", side_effect=OSError("fixture")
            ),
            self.assertRaises(direct_update.DirectUpdateIncomplete) as failure,
        ):
            self.apply()
        self.assertEqual(failure.exception.phase, "registering")
        self.assertEqual(load(self.paths), self.selected)
        self.assertTrue((self.app.parent / f".{self.app.name}.branespace-update-pending").exists())
        before = self.inspect()["expected_update"]
        candidate_version = self.candidate / self.relative_resources / "candidate-version.txt"
        original = candidate_version.read_bytes()
        candidate_version.write_bytes(b"changed")
        with self.assertRaisesRegex(DesktopServiceError, "replacement_changed"):
            self.apply(before)
        candidate_version.write_bytes(original)
        with patch.object(bundles, "swap", side_effect=AssertionError("exchange replay")):
            self.assertEqual(self.apply(before)["state"], "updated")

    def test_unexchanged_interruption_finishes_only_the_exact_pending_candidate(self):
        from branespace.app.runtime.custody.direct_update import DirectUpdateIncomplete

        original = bundles.fingerprint(self.app)
        with (
            patch.object(bundles, "swap", side_effect=OSError("interrupted before exchange")),
            self.assertRaises(DirectUpdateIncomplete),
        ):
            self.apply()
        self.assertEqual(bundles.fingerprint(self.app), original)
        with patch.object(bundles, "swap", wraps=bundles.swap) as exchange:
            self.assertEqual(self.apply()["state"], "updated")
            exchange.assert_called_once()

    def test_partial_publication_repair_does_not_repeat_database_admission(self):
        from branespace.app.runtime.custody import direct_repair, direct_update
        from branespace.bootstrap.storage.maintenance import capture_settled_binding

        other = self.add_consumer(previous_core=True)
        publish = direct_update.publish_registration_update

        def interrupted(*args, **kwargs):
            publish(*args, **kwargs)
            raise OSError("publication acknowledgement lost")

        with (
            patch.object(direct_update, "publish_registration_update", side_effect=interrupted),
            self.assertRaises(direct_update.DirectUpdateIncomplete),
        ):
            self.apply()
        admitted = capture_settled_binding(other.home)
        self.assertEqual(admitted.selection_revision, 2)
        with patch.object(
            direct_repair,
            "admit_selected_core_update",
            side_effect=AssertionError("admission replay"),
        ):
            self.assertEqual(self.apply()["instances"], 2)
        self.assertEqual(capture_settled_binding(other.home), admitted)

    def repair_database_publication(self, *, lose_reply=False):
        from branespace.app.runtime.custody import direct_update, storage
        from branespace.bootstrap.storage.files import read_bindings
        from branespace.bootstrap.storage.maintenance import read_maintenance

        other = self.add_consumer(previous_core=True)
        before = read_bindings(other.home)[1]
        with (
            patch(
                "branespace.app.runtime.storage.maintenance.publish_maintained_binding",
                side_effect=OSError("interrupted before boot binding publication"),
            ),
            self.assertRaises(direct_update.DirectUpdateIncomplete) as failure,
        ):
            self.apply()
        self.assertEqual(failure.exception.phase, "admitting_storage")
        self.assertEqual(read_bindings(other.home)[1], before)
        pending = read_maintenance(other.home)
        self.assertEqual(pending.before, before)
        with patch.object(
            storage,
            "maintain_selected_core_under_maintenance",
            side_effect=AssertionError("database maintenance replay"),
        ):
            if lose_reply:
                publish = storage.publish_maintained_binding

                def lose_acknowledgement(*args, **kwargs):
                    publish(*args, **kwargs)
                    raise OSError("lost boot publication acknowledgement")

                with (
                    patch.object(
                        storage, "publish_maintained_binding", side_effect=lose_acknowledgement
                    ),
                    self.assertRaises(direct_update.DirectUpdateIncomplete),
                ):
                    self.apply()
                self.assertEqual(read_bindings(other.home)[1], pending.after)
            self.assertEqual(self.apply()["state"], "updated")
        self.assertEqual(read_bindings(other.home)[1], pending.after)

    def test_repair_finishes_admitted_database_binding_without_maintenance_replay(self):
        self.repair_database_publication()

    def test_repair_observes_storage_publication_after_its_acknowledgement_is_lost(self):
        self.repair_database_publication(lose_reply=True)

    def test_completed_native_and_private_receipts_are_read_without_repeating_completion(self):
        from branespace.app.runtime.custody import direct_repair, direct_update

        self.add_consumer()
        complete = direct_update.complete_stopped_registration_update

        def interrupted(*args, **kwargs):
            complete(*args, **kwargs)
            raise OSError("stopped completion acknowledgement lost")

        with (
            patch.object(
                direct_update, "complete_stopped_registration_update", side_effect=interrupted
            ),
            self.assertRaises(direct_update.DirectUpdateIncomplete),
        ):
            self.apply()
        self.assertFalse((self.app.parent / f".{self.app.name}.branespace-update-pending").exists())
        with patch.object(
            direct_repair.NativeApplicationGuard,
            "complete",
            side_effect=AssertionError("native completion replay"),
        ):
            result = self.apply()
        self.assertEqual((result["instances"], result["restarted_instances"]), (2, 0))

    def test_interrupted_running_consumer_cannot_be_completed_as_previously_stopped(self):
        from branespace.app.runtime.custody import direct_update

        self.start_real_service()
        with (
            patch.object(
                direct_update, "publish_registration_update", side_effect=OSError("fixture")
            ),
            self.assertRaises(direct_update.DirectUpdateIncomplete),
        ):
            self.apply()
        with self.assertRaisesRegex(DesktopServiceError, "update_running_repair_required"):
            self.inspect()
        self.assertTrue((self.app.parent / f".{self.app.name}.branespace-update-pending").exists())
        self.assertIsNone(self.service.poll())

    def test_running_core_and_shell_update_at_the_same_origin_and_pid(self):
        import http.client

        from branespace.app.runtime.custody.registration_update import registration_update_pending
        from branespace.bootstrap.home.installed_runtime import load_installed_runtime_metadata

        self.start_real_service()
        control = self.home / "config/installed-runtime.sock"
        before = control.stat()
        expected = self.inspect()
        self.assertEqual(expected["running_instances"], 1)
        try:
            result = self.apply(expected["expected_update"])
        except Exception:
            self.service_log.seek(0)
            print(self.service_log.read().decode(errors="replace")[-3000:])
            raise
        self.assertEqual((result["state"], result["restarted_instances"]), ("updated", 1))
        self.assertEqual(
            json.loads((self.root / "resume-process.json").read_text())["pid"], self.service.pid
        )
        self.assertIsNone(self.service.poll())
        self.assertFalse(registration_update_pending(self.paths))
        self.assertEqual(load_installed_runtime_metadata(self.home), self.metadata)
        after = control.stat()
        self.assertEqual((before.st_dev, before.st_ino), (after.st_dev, after.st_ino))
        self.assertEqual(management._origin(self.paths), self.metadata.shell_origin)
        connection = http.client.HTTPConnection("127.0.0.1", self.metadata.shell_port, timeout=5)
        try:
            connection.request("GET", "/api/v1/status")
            response = connection.getresponse()
            response.read()
            self.assertEqual(response.status, 200)
        finally:
            connection.close()

    @unittest.skipUnless(
        os.environ.get("BRANESPACE_TEST_LAUNCHD") == "1",
        "Opt-in disposable job in the current GUI launchd domain",
    )
    @unittest.skipUnless(sys.platform == "darwin", "Real launchd job ownership")
    def test_launchd_keeps_its_job_and_pid_through_the_normal_update(self):
        import http.client
        import re
        import subprocess
        import time

        from branespace.app.runtime.custody.registration_update import registration_update_pending
        from branespace.bootstrap.home.installed_runtime import load_installed_runtime_metadata

        self.prepare_real_service(capture_logs=True)
        agent = LaunchAgent(self.paths)
        self.assertFalse(agent.registered())
        # A unique temporary-home label; never unload an existing owner job.
        # Install cleanup before bootstrap, including lost bootstrap responses.
        self.addCleanup(agent.stop)
        agent.start()
        deadline = time.monotonic() + 20
        while not management._origin(self.paths):
            if time.monotonic() >= deadline:
                self.service_log.seek(0)
                self.fail(self.service_log.read().decode(errors="replace")[-3000:])
            time.sleep(0.05)

        def job_pid():
            result = subprocess.run(
                ["/bin/launchctl", "print", agent.target],
                capture_output=True,
                text=True,
                timeout=5,
                check=True,
            )
            found = re.findall(r"^\s*pid = ([0-9]+)$", result.stdout, re.MULTILINE)
            self.assertEqual(len(found), 1)
            return int(found[0])

        pid = job_pid()
        self.assertGreater(pid, 1)
        before = (self.home / "config/installed-runtime.sock").stat()
        result = self.apply()
        self.assertEqual((result["state"], result["restarted_instances"]), ("updated", 1))
        self.assertEqual(job_pid(), pid)
        self.assertEqual(json.loads((self.root / "resume-process.json").read_text())["pid"], pid)
        self.assertFalse(registration_update_pending(self.paths))
        self.assertEqual(load_installed_runtime_metadata(self.home), self.metadata)
        after = (self.home / "config/installed-runtime.sock").stat()
        self.assertEqual((after.st_dev, after.st_ino), (before.st_dev, before.st_ino))
        self.assertEqual(management._origin(self.paths), self.metadata.shell_origin)
        connection = http.client.HTTPConnection("127.0.0.1", self.metadata.shell_port, timeout=5)
        try:
            connection.request("GET", "/api/v1/status")
            response = connection.getresponse()
            response.read()
            self.assertEqual(response.status, 200)
        finally:
            connection.close()
        agent.stop()
        self.assertFalse(agent.registered())
        self.assertFalse(management._runner_active(self.paths))

    def test_changed_staging_after_preparation_cancels_the_real_hold(self):
        from uuid import uuid4

        from branespace.app.runtime.custody.handoff import InstanceUpdateGroup
        from branespace.app.runtime.web_shell.control import (
            WebShellUpdateRequest,
            request_installed_runtime_control,
        )

        self.start_real_service()
        original, prepare = bundles.fingerprint(self.app), InstanceUpdateGroup.prepare

        def change_after_ready(group, **kwargs):
            state = prepare(group, **kwargs)
            self.assertEqual(state, "ready")
            staged = next(self.app.parent.glob(".branespace-app-updates/normal-*/Retained.app"))
            (staged / self.relative_resources / "candidate-version.txt").write_text(
                "changed after ready"
            )
            return state

        with (
            patch.object(
                InstanceUpdateGroup, "prepare", autospec=True, side_effect=change_after_ready
            ),
            self.assertRaisesRegex(DesktopServiceError, "replacement_changed"),
        ):
            self.apply()
        self.assertIsNone(self.service.poll())
        self.assertEqual(bundles.fingerprint(self.app), original)
        self.assertEqual(management._origin(self.paths), self.metadata.shell_origin)
        self.assertFalse((self.app.parent / f".{self.app.name}.branespace-update-pending").exists())
        state = request_installed_runtime_control(
            self.home, WebShellUpdateRequest(str(uuid4()), "inspect_update")
        )
        self.assertEqual(state.state, "idle")

    def test_native_installer_commands_run_the_composed_update(self):
        from branespace.app.cli.commands.desktop import application as command

        prefix = ["shell", "desktop"]
        arguments = [
            "--resources",
            str(self.candidate / self.relative_resources),
            "--home",
            str(self.home),
        ]
        planned, applied = io.StringIO(), io.StringIO()
        with patch.object(command, "paths_for", return_value=self.paths):
            with contextlib.redirect_stdout(planned):
                self.assertEqual(main([*prefix, "normal-update-plan", *arguments]), 0)
            expected = json.loads(planned.getvalue())["expected_update"]
            with contextlib.redirect_stdout(applied):
                self.assertEqual(
                    main([*prefix, "normal-update", *arguments, "--expected-update", expected]), 0
                )
        self.assertEqual(json.loads(applied.getvalue())["state"], "updated")

    def test_two_consumers_include_code_only_database_admission_and_stopped_state(self):
        from branespace.app.runtime.custody.registration_update import registration_update_pending
        from branespace.bootstrap.storage.maintenance import capture_settled_binding
        from branespace.data_layer.sqlite.database.manager import (
            connect_readonly_database,
            database_path,
        )

        other = self.add_consumer(previous_core=True)
        before, state = capture_settled_binding(other.home), other.state.read_bytes()
        result = self.apply()
        self.assertEqual((result["instances"], result["restarted_instances"]), (2, 0))
        after = capture_settled_binding(other.home)
        self.assertEqual(after.identity, before.identity)
        self.assertEqual(after.selection_revision, before.selection_revision + 1)
        self.assertNotEqual(after.artifact_digest, before.artifact_digest)
        self.assertEqual(other.state.read_bytes(), state)
        for paths in (self.paths, other):
            self.assertFalse(registration_update_pending(paths))
            self.assertEqual(
                load(paths).spec.expected_compatibility_record_sha256, "sha256:" + "b" * 64
            )
        with contextlib.closing(connect_readonly_database(database_path(other.home))) as database:
            self.assertEqual(
                database.execute(
                    "SELECT count(*) FROM events WHERE event_type='kernel.storage.provider_admitted.v1'"
                ).fetchone()[0],
                1,
            )

    def test_normal_update_admits_remembered_stopped_workspace_and_keeps_login_off(self):
        from branespace.app.runtime.custody.registration_update import registration_update_pending
        from branespace.app.runtime.desktop.systemd import SystemdUserService
        from branespace.bootstrap.storage.maintenance import capture_settled_binding
        from branespace.data_layer.sqlite.database.manager import (
            connect_readonly_database,
            database_path,
        )

        paths = self.add_consumer(previous_core=True)
        selected = load(paths)
        startup = paths.unit if paths.platform == "linux" else paths.plist
        startup.unlink()
        paths.selection.unlink()
        before = capture_settled_binding(paths.home)
        database = database_path(paths.home)
        inode = database.stat().st_ino
        with contextlib.closing(connect_readonly_database(database)) as connection:
            events = connection.execute("SELECT * FROM events ORDER BY rowid").fetchall()
        with (
            # The fixture release and native interpreter are synthetic. The
            # participant, compiled file guard, SQLite and update journal are real.
            patch.object(management, "select", return_value=selected),
            patch.object(LaunchAgent, "registered", return_value=False),
            patch.object(SystemdUserService, "require_absent"),
            patch.object(management, "_start", side_effect=AssertionError("unexpected restart")),
        ):
            management.remember(paths, selected.spec)
            management.remember(paths, selected.spec)
            with (
                patch.object(management, "_origin", return_value="http://127.0.0.1:49153"),
                self.assertRaisesRegex(DesktopServiceError, "foreground_runtime_active"),
            ):
                self.inspect()
            expected = self.inspect()
            self.assertEqual((expected["instances"], expected["running_instances"]), (2, 0))
            result = self.apply(expected["expected_update"])
            self.assertEqual((result["state"], result["restarted_instances"]), ("updated", 0))
            after = capture_settled_binding(paths.home)
            self.assertEqual(
                (after.identity, after.selection_revision),
                (before.identity, before.selection_revision + 1),
            )
            self.assertNotEqual(after.artifact_digest, before.artifact_digest)
            self.assertTrue(application.update_only(paths, load(paths)))
            self.assertFalse(startup.exists())
            self.assertFalse(registration_update_pending(paths))
            self.assertEqual(database.stat().st_ino, inode)
            with contextlib.closing(connect_readonly_database(database)) as connection:
                final = connection.execute("SELECT * FROM events ORDER BY rowid").fetchall()
            self.assertEqual(final[: len(events)], events)
            self.assertEqual(len(final), len(events) + 1)

    def test_running_and_stopped_consumers_complete_in_one_operation(self):
        from branespace.app.runtime.custody.registration_update import registration_update_pending
        from branespace.bootstrap.storage.maintenance import capture_settled_binding

        self.start_real_service()
        other = self.add_consumer(previous_core=True)
        state = other.state.read_bytes()
        result = self.apply()
        self.assertEqual((result["instances"], result["restarted_instances"]), (2, 1))
        self.assertFalse(registration_update_pending(self.paths))
        self.assertFalse(registration_update_pending(other))
        self.assertEqual(capture_settled_binding(other.home).selection_revision, 2)
        self.assertEqual(other.state.read_bytes(), state)
        self.assertIsNone(self.service.poll())
        self.assertEqual(management._origin(self.paths), self.metadata.shell_origin)

    def test_undeclared_schema_recovery_blocks_before_staging_or_stop(self):
        from branespace.app.runtime.custody import direct_update
        from branespace.bootstrap.storage.maintenance import capture_settled_binding
        from branespace.plugin_api.infrastructure.maintenance_v1 import CoreStorageMigration

        other = self.add_consumer(previous_core=True)
        before = capture_settled_binding(other.home)
        inspect = direct_update.inspect_selected_core_update

        def requires_backup(*args, **kwargs):
            scope = inspect(*args, **kwargs)
            migration = CoreStorageMigration("999_fixture", "fixture.sql", "a" * 64)
            storage = replace(
                scope.storage,
                migrations=(*scope.storage.migrations, migration),
                approved_forward_migrations=(*scope.storage.approved_forward_migrations, migration),
            )
            return replace(
                scope,
                storage=storage,
                intent=replace(scope.intent, migration_digest=storage.migration_digest),
            )

        with (
            patch.object(
                direct_update, "inspect_selected_core_update", side_effect=requires_backup
            ),
            self.assertRaisesRegex(
                CoreStorageUnavailable, "Storage update scope changed before backup inspection"
            ),
        ):
            self.inspect()
        self.assertEqual(capture_settled_binding(other.home), before)
        self.assertFalse((self.app.parent / ".branespace-app-updates").exists())

    def test_busy_stopped_consumer_postpones_before_file_replacement(self):
        other = self.add_consumer()
        before = bundles.fingerprint(self.app)
        with (
            _acquire_installed_runtime_lock(other.home),
            self.assertRaises(WebShellRuntimeAlreadyActiveError),
        ):
            self.apply()
        self.assertEqual(bundles.fingerprint(self.app), before)
        self.assertFalse((self.app.parent / f".{self.app.name}.branespace-update-pending").exists())


class NativeCustodyObservationTests(unittest.TestCase):
    def test_unavailable_native_holder_cannot_trigger_handle_transfer(self):
        from branespace.app.runtime.custody import direct_update
        from branespace.app.runtime.web_shell.control import WebShellControlError

        with (
            patch.object(
                direct_update,
                "inspect_native_update_custody",
                side_effect=WebShellControlError("native handoff unavailable"),
            ),
            patch.object(direct_update.time, "monotonic", side_effect=[0, 31]),
            patch.object(direct_update, "receive_native_update_custody") as receive,
            self.assertRaisesRegex(DesktopServiceError, "update_incomplete"),
        ):
            direct_update._receive(object())
        receive.assert_not_called()

    def test_lost_transfer_reply_is_never_retried_by_observation_loop(self):
        from branespace.app.runtime.custody import direct_update
        from branespace.app.runtime.web_shell.control import WebShellControlError

        with (
            patch.object(direct_update, "inspect_native_update_custody", return_value="retained"),
            patch.object(
                direct_update,
                "receive_native_update_custody",
                side_effect=WebShellControlError("lost transfer acknowledgement"),
            ) as receive,
            self.assertRaises(WebShellControlError),
        ):
            direct_update._receive(object())
        receive.assert_called_once()


class AppReplacementTests(unittest.TestCase):
    def setUp(self):
        self.paths, original = prepared(self)
        self.target = replacement.destination(self.paths)
        self.target.parent.mkdir(mode=0o700)
        self.source = self.paths.user_home / "Candidate.app"
        self._bundle(self.target, "a")
        self._bundle(self.source, "b")
        self.old_spec = self._spec(original.spec, self.target, "a")
        self.spec = self._spec(original.spec, self.source, "b")
        self.selected = replace(
            original,
            spec=self.old_spec,
            interpreter=self.target / "Contents/Resources/runtime/bin/python3.14",
        )
        write_bytes(self.paths.selection, json_bytes(self.selected.payload()), replace=True)
        LaunchAgent(self.paths).publish(self.selected)
        self.verify = self.enterContext(patch.object(bundles, "verify"))
        self.copy = self.enterContext(
            patch.object(
                bundles,
                "copy",
                side_effect=lambda source, target, **_kw: shutil.copytree(source, target),
            )
        )
        self.stop = self.enterContext(patch.object(management, "_stop"))
        self.foreground = self.enterContext(patch.object(application, "stop_foreground"))
        self.unused = self.enterContext(patch.object(bundles, "require_unused"))
        self.swap = self.enterContext(patch.object(bundles, "swap", side_effect=self.exchange))

    @staticmethod
    def _bundle(root, marker):
        resources = root / "Contents/Resources"
        resources.mkdir(parents=True, mode=0o700)
        native = root / "Contents/MacOS/BranespaceCLI"
        native.parent.mkdir(mode=0o700)
        # Inert native-entry metadata for unit publication; never executed.
        # Actual compiled image custody is exercised by native guard tests.
        native.write_bytes(bytes.fromhex("cffaedfe"))
        native.chmod(0o700)
        (root / "Contents/Info.plist").write_bytes(
            plistlib.dumps(
                {
                    "CFBundleIdentifier": "ai.branespace.desktop",
                    "CFBundleExecutable": "Branespace",
                    "CFBundlePackageType": "APPL",
                }
            )
        )
        manifest = resources / "desktop.json"
        manifest.write_bytes(
            json_bytes(
                {
                    "schema": application.APP_SCHEMA,
                    "compatibility_sha256": "sha256:" + marker * 64,
                }
            )
        )
        manifest.chmod(0o600)
        (resources / "content").write_text(marker)

    @staticmethod
    def _spec(spec, app, marker):
        resources = app / "Contents/Resources"
        return replace(
            spec,
            **{
                key: resources / "release" / name for key, name in application.RELEASE_FILES.items()
            },
            plugin_source_roots=(resources / "plugins",),
            expected_compatibility_record_sha256="sha256:" + marker * 64,
        )

    @staticmethod
    def exchange(target, staged):
        # Model a completed exchange. Native atomicity is tested separately on macOS.
        temporary = staged.parent / "exchange"
        target.rename(temporary)
        staged.rename(target)
        temporary.rename(staged)

    def confirm(self):
        return replacement.inspect(self.paths, self.spec)["expected_update"]

    def apply(self, expected=None):
        return replacement.apply(self.paths, self.spec, expected_update=expected or self.confirm())

    def test_inspection_is_inert_and_confirmation_binds_both_bundles_and_registration(self):
        token = self.confirm()
        self.assertEqual(token, self.confirm())
        self.assertFalse(replacement.workspace(self.paths).exists())
        self.stop.assert_not_called()
        self.copy.assert_not_called()
        self.assertEqual(load(self.paths), self.selected)
        (self.source / "Contents/Resources/content").write_text("changed")
        with self.assertRaisesRegex(DesktopServiceError, "replacement_changed"):
            self.apply(token)
        self.stop.assert_not_called()

    def test_missing_confirmation_cannot_copy_or_stop(self):
        with self.assertRaisesRegex(DesktopServiceError, "replacement_changed"):
            replacement.apply(self.paths, self.spec, expected_update=None)
        self.copy.assert_not_called()
        self.stop.assert_not_called()

    def test_native_only_update_with_unchanged_core_release_still_requires_review(self):
        self.spec = replace(self.spec, expected_compatibility_record_sha256="sha256:" + "a" * 64)
        write_bytes(
            self.source / "Contents/Resources/desktop.json",
            json_bytes(
                {
                    "schema": application.APP_SCHEMA,
                    "compatibility_sha256": "sha256:" + "a" * 64,
                }
            ),
            replace=True,
        )
        self.assertEqual(self.apply(), {"state": "replaced"})
        self.assertEqual(load(self.paths), self.selected)
        self.assertEqual(runner.read_state(self.paths)["reason"], runner.UPDATE_REVIEW_PENDING)

    def test_unregistered_or_unfinished_update_requires_its_existing_workflow(self):
        runner.record(
            self.paths, "needs_attention", attempts=[], reason=runner.UPDATE_REVIEW_PENDING
        )
        with self.assertRaisesRegex(DesktopServiceError, "update_review_required"):
            self.confirm()
        self.paths.selection.unlink()
        with self.assertRaisesRegex(DesktopServiceError, "service_registration_required"):
            self.confirm()
        self.copy.assert_not_called()
        self.stop.assert_not_called()

    def test_success_retains_old_files_and_registration_with_startup_held(self):
        old = bundles.fingerprint(self.target)
        new = bundles.fingerprint(self.source)
        token = self.confirm()

        def exchange_with_custody(target, staged):
            self.assertEqual(runner.read_state(self.paths)["reason"], runner.UPDATE_REVIEW_PENDING)
            with self.assertRaises(WebShellRuntimeAlreadyActiveError):
                _acquire_installed_runtime_lock(self.paths.home)
            self.exchange(target, staged)

        self.swap.side_effect = exchange_with_custody
        self.assertEqual(self.apply(token), {"state": "replaced"})
        self.assertEqual(bundles.fingerprint(self.target), new)
        root = replacement.workspace(self.paths)
        receipts = list(root.glob("attempt-*/receipt.json"))
        self.assertEqual(len(receipts), 1)
        self.assertEqual(bundles.fingerprint(receipts[0].parent / "Retained.app"), old)
        self.assertEqual(load(self.paths), self.selected)
        self.assertEqual(runner.read_state(self.paths)["reason"], runner.UPDATE_REVIEW_PENDING)
        self.assertFalse((root / "pending.json").exists())
        self.assertEqual(list((self.paths.home / "data").iterdir()), [])
        self.assertEqual(replacement.inspect(self.paths, self.spec), {"state": "already_installed"})
        self.swap.assert_called_once()

    def test_staged_verification_failure_leaves_running_app_untouched(self):
        token = self.confirm()
        self.verify.side_effect = lambda app, **_kw: (
            (_ for _ in ()).throw(DesktopServiceError("invalid_app_bundle"))
            if app.name == "Retained.app"
            else None
        )
        with self.assertRaisesRegex(DesktopServiceError, "invalid_app_bundle"):
            self.apply(token)
        self.stop.assert_not_called()
        self.swap.assert_not_called()
        self.assertFalse((replacement.workspace(self.paths) / "pending.json").exists())

    def test_changed_copy_cannot_gain_the_original_confirmation(self):
        token = self.confirm()

        def changed_copy(source, target, **_kw):
            shutil.copytree(source, target)
            (target / "Contents/Resources/content").write_text("changed during staging")

        self.copy.side_effect = changed_copy
        with self.assertRaisesRegex(DesktopServiceError, "replacement_changed"):
            self.apply(token)
        self.stop.assert_not_called()

    def test_unknown_shutdown_or_remaining_consumers_cannot_replace(self):
        for phase, reason in ((self.stop, "service_stop_unverified"), (self.unused, "app_in_use")):
            with self.subTest(reason=reason):
                phase.side_effect = DesktopServiceError(reason)
                with self.assertRaisesRegex(DesktopServiceError, reason):
                    self.apply()
                phase.side_effect = None
                self.assertEqual(
                    bundles.fingerprint(self.target),
                    json.loads((replacement.workspace(self.paths) / "pending.json").read_text())[
                        "previous"
                    ],
                )
                self.swap.assert_not_called()

    def test_changed_registration_after_shutdown_is_not_overwritten(self):
        def change(_paths):
            payload = self.selected.payload()
            payload["release"]["expected_compatibility_record_sha256"] = "sha256:" + "c" * 64
            write_bytes(self.paths.selection, json_bytes(payload), replace=True)

        self.stop.side_effect = change
        with self.assertRaisesRegex(DesktopServiceError, "replacement_changed"):
            self.apply()
        self.swap.assert_not_called()
        self.assertEqual(
            load(self.paths).spec.expected_compatibility_record_sha256, "sha256:" + "c" * 64
        )

    def test_other_registration_using_this_app_refuses_before_staging(self):
        other = ServicePaths(self.paths.home.parent / "other", self.paths.user_home)
        other.prepare()
        write_bytes(
            other.selection,
            json_bytes(
                replace(
                    self.selected, spec=replace(self.selected.spec, app_home=other.home)
                ).payload()
            ),
        )
        with self.assertRaisesRegex(DesktopServiceError, "replacement_shared_app"):
            self.confirm()
        self.copy.assert_not_called()
        self.stop.assert_not_called()

    def test_interrupted_before_exchange_keeps_old_app_and_resumes_exact_pending_intent(self):
        self.swap.side_effect = DesktopServiceError("replacement_unverified")
        with self.assertRaisesRegex(DesktopServiceError, "replacement_unverified"):
            self.apply()
        self.assertEqual(runner.read_state(self.paths)["reason"], runner.UPDATE_REVIEW_PENDING)
        shown = replacement.inspect(self.paths, self.spec)
        self.assertEqual(shown["state"], "replacement_ready")
        self.swap.side_effect = self.exchange
        self.assertEqual(self.apply(shown["expected_update"]), {"state": "replaced"})
        self.copy.assert_called_once()

    def test_uncertain_completed_exchange_is_reconciled_without_repeat_or_restart(self):
        def exchange_then_interrupt(target, staged):
            self.exchange(target, staged)
            raise KeyboardInterrupt

        self.swap.side_effect = exchange_then_interrupt
        with self.assertRaises(KeyboardInterrupt):
            self.apply()
        shown = replacement.inspect(self.paths, self.spec)
        self.assertEqual(shown["state"], "replacement_replaced")
        self.stop.reset_mock()
        self.foreground.reset_mock()
        self.assertEqual(self.apply(shown["expected_update"]), {"state": "replaced"})
        self.stop.assert_not_called()
        self.foreground.assert_not_called()
        self.swap.assert_called_once()
        self.assertEqual(runner.read_state(self.paths)["reason"], runner.UPDATE_REVIEW_PENDING)

    def test_uncertain_retained_bytes_cannot_be_reported_as_completed(self):
        def changed_exchange(target, staged):
            self.exchange(target, staged)
            (staged / "Contents/Resources/content").write_text("changed retained bytes")

        self.swap.side_effect = changed_exchange
        with self.assertRaisesRegex(DesktopServiceError, "replacement_changed"):
            self.apply()
        self.assertTrue((replacement.workspace(self.paths) / "pending.json").exists())
        self.assertFalse(list(replacement.workspace(self.paths).glob("attempt-*/receipt.json")))

    def test_real_cli_routes_replacement_without_storage_initialization_or_private_errors(self):
        output = io.StringIO()
        with (
            patch(
                "branespace.app.cli.commands.desktop.application.paths_for", return_value=self.paths
            ),
            patch.object(application, "app_spec", return_value=self.spec),
            patch("branespace.bootstrap.storage.runtime.personal_storage_runtime") as storage,
            contextlib.redirect_stdout(output),
        ):
            self.assertEqual(
                main(
                    [
                        "shell",
                        "desktop",
                        "replacement-plan",
                        "--resources",
                        str(self.source / "Contents/Resources"),
                        "--home",
                        str(self.paths.home),
                    ]
                ),
                0,
            )
        storage.assert_not_called()
        self.assertEqual(json.loads(output.getvalue())["state"], "replacement_ready")
        output = io.StringIO()
        with (
            patch(
                "branespace.app.cli.commands.desktop.application.paths_for", return_value=self.paths
            ),
            patch.object(application, "app_spec", return_value=self.spec),
            patch.object(replacement, "apply", side_effect=OSError("private-canary")),
            contextlib.redirect_stdout(output),
        ):
            self.assertEqual(
                main(
                    [
                        "shell",
                        "desktop",
                        "replace-app",
                        "--resources",
                        str(self.source / "Contents/Resources"),
                        "--expected-update",
                        "f" * 64,
                    ]
                ),
                1,
            )
        self.assertNotIn("canary", output.getvalue())


if __name__ == "__main__":
    unittest.main()
