from __future__ import annotations

import sys
import threading
import time
import unittest
from unittest.mock import patch

from branespace.app.runtime.computer import supervisor
from branespace.app.runtime.computer.supervisor import (
    ComputerProviderSupervisorManager,
    ComputerProviderSupervisorOutcomeUnknownError,
    ComputerProviderSupervisorUnavailableError,
)
from tests.system.computer.windows.support import OPERATION, WindowsSupervisorFixture


@unittest.skipUnless(sys.platform == "win32", "requires native Windows supervision")
class WindowsSupervisorTests(unittest.TestCase):
    def test_slow_start_reaches_verified_readiness_without_dispatch(self):
        fixture = WindowsSupervisorFixture(mode="wait_for_registration")
        self.addCleanup(fixture.close)
        manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
        self.addCleanup(manager.close)
        send_launch = supervisor._send_launch
        release = threading.Timer(5.25, fixture.allow_registration.touch)

        def send_and_start_timer(*args, **kwargs):
            send_launch(*args, **kwargs)
            release.start()

        try:
            with patch.object(supervisor, "_send_launch", send_and_start_timer):
                proxy = fixture.launch(manager)
        finally:
            release.cancel()
            if release.ident is not None:
                release.join()
        self.assertTrue(fixture.allow_registration.exists())
        self.assertEqual(fixture.startup_checkpoint.read_bytes(), b"waiting")
        self.assertTrue(
            manager.recognizes_exact_ready_proxy(
                proxy,
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
        )
        self.assertFalse(fixture.invocations.exists())

    def test_missing_and_malformed_startup_identity_never_dispatch(self):
        for mode, checkpoint in (
            ("wait_for_registration", b"waiting"),
            ("malformed_handshake", b"malformed"),
        ):
            with self.subTest(mode=mode):
                fixture = WindowsSupervisorFixture(mode=mode)
                try:
                    with (
                        ComputerProviderSupervisorManager(app_home=fixture.app_home) as manager,
                        self.assertRaises(ComputerProviderSupervisorUnavailableError),
                    ):
                        fixture.launch(manager)
                    self.assertEqual(fixture.startup_checkpoint.read_bytes(), checkpoint)
                    self.assertFalse(fixture.invocations.exists())
                finally:
                    fixture.close()

    def test_owner_death_terminates_exact_core_worker(self):
        from tests.system.computer.windows.parent_death import exercise_parent_death

        exercise_parent_death()

    def test_registration_crash_and_competing_thread_are_unavailable(self):
        for mode in ("register_crash", "competing_thread"):
            with self.subTest(mode=mode):
                fixture = WindowsSupervisorFixture(mode=mode)
                try:
                    with (
                        ComputerProviderSupervisorManager(app_home=fixture.app_home) as manager,
                        self.assertRaises(ComputerProviderSupervisorUnavailableError),
                    ):
                        fixture.launch(manager)
                finally:
                    fixture.close()

    def test_duplicate_response_and_nonzero_teardown_are_unknown(self):
        self._assert_unknown_without_replay(("duplicate", "nonzero"))

    def test_partial_response_and_reset_after_valid_response_are_unknown(self):
        self._assert_unknown_without_replay(("partial", "reset"))

    def _assert_unknown_without_replay(self, modes):
        for mode in modes:
            with self.subTest(mode=mode):
                fixture = WindowsSupervisorFixture(mode=mode)
                try:
                    with ComputerProviderSupervisorManager(app_home=fixture.app_home) as manager:
                        proxy = fixture.launch(manager)
                        lease = proxy.freeze_for_operation(OPERATION)
                        request = fixture.request()
                        deadline = time.monotonic_ns() + 2_000_000_000
                        for _ in range(2):
                            with self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError):
                                lease.invoke(
                                    request=request,
                                    deadline_monotonic_ns=deadline,
                                    limits=fixture.declaration.limits,
                                )
                        with self.assertRaises(ComputerProviderSupervisorUnavailableError):
                            manager.restart_readiness(proxy)
                finally:
                    fixture.close()

    def test_readiness_restart_changes_only_worker_generation(self):
        fixture = WindowsSupervisorFixture()
        try:
            with ComputerProviderSupervisorManager(app_home=fixture.app_home) as manager:
                first = fixture.launch(manager)
                replacement = manager.restart_readiness(first)
                self.assertEqual(first._custody.snapshot().state, "EXACT_EXITED")
                self.assertNotEqual(
                    first._identity.worker_generation_id, replacement._identity.worker_generation_id
                )
                self.assertEqual(
                    first._identity.resource_descriptor_revision,
                    replacement._identity.resource_descriptor_revision,
                )
                self.assertEqual(
                    first._identity.runtime_artifact_revision,
                    replacement._identity.runtime_artifact_revision,
                )
                response = replacement.freeze_for_operation(OPERATION).invoke(
                    request=fixture.request(),
                    deadline_monotonic_ns=time.monotonic_ns() + 2_000_000_000,
                    limits=fixture.declaration.limits,
                )
                self.assertEqual(response.outcome, "completed")
        finally:
            fixture.close()

    def test_verified_worker_handshake_response_and_exact_exit(self):
        fixture = WindowsSupervisorFixture()
        try:
            with ComputerProviderSupervisorManager(app_home=fixture.app_home) as manager:
                proxy = fixture.launch(manager)
                lease = proxy.freeze_for_operation(OPERATION)
                response = lease.invoke(
                    request=fixture.request(),
                    deadline_monotonic_ns=time.monotonic_ns() + 2_000_000_000,
                    limits=fixture.declaration.limits,
                )
                self.assertEqual(response.outcome, "completed")
                self.assertEqual(fixture.invocations.read_bytes(), b"x")
                observation = proxy._custody.snapshot()
                self.assertTrue(observation.is_clean_exit)
                self.assertEqual(observation.windows_exit_code, 0)
                self.assertIsNone(observation.raw_wait_status)
        finally:
            fixture.close()

    def test_private_cancellation_channel_reaches_callback(self):
        fixture = WindowsSupervisorFixture(mode="cancel")
        try:
            with ComputerProviderSupervisorManager(app_home=fixture.app_home) as manager:
                proxy = fixture.launch(manager)
                lease = proxy.freeze_for_operation(OPERATION)
                results = []
                thread = threading.Thread(
                    target=lambda: results.append(
                        lease.invoke(
                            request=fixture.request(),
                            deadline_monotonic_ns=time.monotonic_ns() + 3_000_000_000,
                            limits=fixture.declaration.limits,
                        )
                    )
                )
                thread.start()
                time.sleep(0.1)
                self.assertTrue(lease.request_cancellation(OPERATION))
                thread.join(4)
                self.assertFalse(thread.is_alive())
                self.assertEqual(len(results), 1)
                self.assertEqual(results[0].outcome, "cancelled")
        finally:
            fixture.close()

    def test_crash_after_freeze_is_unknown_and_cannot_restart(self):
        fixture = WindowsSupervisorFixture(mode="crash")
        try:
            with ComputerProviderSupervisorManager(app_home=fixture.app_home) as manager:
                proxy = fixture.launch(manager)
                lease = proxy.freeze_for_operation(OPERATION)
                for _ in range(2):
                    with self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError):
                        lease.invoke(
                            request=fixture.request(),
                            deadline_monotonic_ns=time.monotonic_ns() + 2_000_000_000,
                            limits=fixture.declaration.limits,
                        )
                with self.assertRaises(ComputerProviderSupervisorUnavailableError):
                    manager.restart_readiness(proxy)
        finally:
            fixture.close()
