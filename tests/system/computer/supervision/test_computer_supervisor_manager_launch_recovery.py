from __future__ import annotations

import errno
import threading
import unittest
from typing import Any
from unittest.mock import patch

import branespace.app.runtime.computer_supervisor as supervisor_module
import branespace.app.runtime.computer_supervisor_proxy as _proxy
from branespace.app.runtime.computer_supervisor import ComputerProviderSupervisorManager
from tests.support.computer.supervisor import _SupervisorFixture
from tests.support.computer.supervisor_lifecycle import (
    ComputerProviderSupervisorUnavailableError,
)


class ComputerSupervisorManagerLifecycleTests(unittest.TestCase):
    def test_post_start_interruption_aborts_helper_before_popen(self) -> None:
        fixture = _SupervisorFixture()
        manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
        exact_start = threading.Thread.start
        exact_popen = supervisor_module.subprocess.Popen

        def start_then_interrupt(thread: threading.Thread) -> None:
            exact_start(thread)
            raise KeyboardInterrupt("injected post-start interruption")

        try:
            with (
                patch.object(
                    supervisor_module.threading.Thread,
                    "start",
                    autospec=True,
                    side_effect=start_then_interrupt,
                ),
                patch.object(
                    supervisor_module.subprocess,
                    "Popen",
                    wraps=exact_popen,
                ) as popen,
                self.assertRaises(ComputerProviderSupervisorUnavailableError),
            ):
                manager.launch(
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )

            popen.assert_not_called()
            self.assertEqual(object.__getattribute__(manager, "_inflight_launches"), {})
            self.assertEqual(object.__getattribute__(manager, "_proxies"), {})
        finally:
            manager.close()
            fixture.close()

    def test_pre_spawn_custody_construction_failure_releases_empty_ticket(self) -> None:
        fixture = _SupervisorFixture()
        manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
        try:
            with (
                patch.object(
                    supervisor_module,
                    "_ExactChildCustody",
                    side_effect=MemoryError("injected pre-spawn custody failure"),
                ),
                self.assertRaises(ComputerProviderSupervisorUnavailableError),
            ):
                manager.launch(
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )

            self.assertEqual(object.__getattribute__(manager, "_inflight_launches"), {})
            self.assertEqual(object.__getattribute__(manager, "_proxies"), {})
            self.assertFalse(
                any(
                    type(value) is _proxy._ComputerSupervisorInFlightLaunchControl
                    for value in supervisor_module._process._FORK_SENSITIVE_PROXIES.values()
                )
            )
        finally:
            manager.close()
            fixture.close()

    def test_preproxy_failure_retains_raw_custody_for_manager_takeover(self) -> None:
        fixture = _SupervisorFixture()
        manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
        try:
            with (
                patch.object(
                    supervisor_module,
                    "_new_launching_supervisor_proxy",
                    side_effect=MemoryError("injected proxy construction failure"),
                ),
                patch.object(supervisor_module._process, "_WAITPID", return_value=(0, 0)),
                patch.object(
                    supervisor_module._process,
                    "_KILL_EXACT_PROCESS",
                    side_effect=OSError(errno.EPERM, "injected exact signal denial"),
                ),
                patch.object(supervisor_module._process, "_WORKER_GRACEFUL_EXIT_SECONDS", 0.0),
                patch.object(supervisor_module._process, "_WORKER_TERMINATE_SECONDS", 0.0),
                patch.object(supervisor_module._process, "_WORKER_KILL_SECONDS", 0.0),
                self.assertRaises(ComputerProviderSupervisorUnavailableError),
            ):
                manager.launch(
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )

            inflight = tuple(object.__getattribute__(manager, "_inflight_launches").values())
            self.assertEqual(len(inflight), 1)
            control = inflight[0]
            self.assertIsNone(control.snapshot_proxy())
            custody = control.snapshot_custody()
            self.assertIsNotNone(custody)
            self.assertEqual(custody.snapshot().state, "OWNED_RUNNING")
            self.assertFalse(control.is_complete())
            self.assertIs(
                supervisor_module._process._FORK_SENSITIVE_PROXIES.get(id(control)),
                control,
            )
            control.mark_complete()
            self.assertTrue(control.is_complete())
            with (
                patch.object(supervisor_module, "_spawn_and_adopt_exact_process") as spawn,
                self.assertRaises(ComputerProviderSupervisorUnavailableError),
            ):
                manager.launch(
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )
            spawn.assert_not_called()

            with (
                patch.object(supervisor_module._process, "_WORKER_GRACEFUL_EXIT_SECONDS", 0.01),
                patch.object(supervisor_module._process, "_WORKER_TERMINATE_SECONDS", 0.01),
                patch.object(supervisor_module._process, "_WORKER_KILL_SECONDS", 0.01),
            ):
                manager.close()

            self.assertTrue(custody.snapshot().was_host_reaped)
            self.assertEqual(object.__getattribute__(manager, "_inflight_launches"), {})
            self.assertNotIn(id(control), supervisor_module._process._FORK_SENSITIVE_PROXIES)
            self.assertTrue(object.__getattribute__(manager, "_close_complete").is_set())
        finally:
            manager.close()
            fixture.close()

    def test_unpublished_attached_proxy_fences_same_seal_until_exact_cleanup(
        self,
    ) -> None:
        fixture = _SupervisorFixture()
        manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
        try:
            with (
                patch.object(
                    supervisor_module,
                    "_send_launch",
                    side_effect=KeyboardInterrupt("injected post-attachment failure"),
                ),
                patch.object(supervisor_module._process, "_WAITPID", return_value=(0, 0)),
                patch.object(
                    supervisor_module._process,
                    "_KILL_EXACT_PROCESS",
                    side_effect=OSError(errno.EPERM, "injected exact signal denial"),
                ),
                patch.object(supervisor_module._process, "_WORKER_GRACEFUL_EXIT_SECONDS", 0.0),
                patch.object(supervisor_module._process, "_WORKER_TERMINATE_SECONDS", 0.0),
                patch.object(supervisor_module._process, "_WORKER_KILL_SECONDS", 0.0),
                self.assertRaises(ComputerProviderSupervisorUnavailableError),
            ):
                manager.launch(
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )

            inflight = tuple(object.__getattribute__(manager, "_inflight_launches").values())
            self.assertEqual(len(inflight), 1)
            control = inflight[0]
            proxy = control.snapshot_proxy()
            self.assertIsNotNone(proxy)
            custody = object.__getattribute__(proxy, "_custody")
            self.assertFalse(control.is_published())
            self.assertEqual(custody.snapshot().state, "OWNED_RUNNING")
            with (
                patch.object(supervisor_module, "_spawn_and_adopt_exact_process") as spawn,
                self.assertRaises(ComputerProviderSupervisorUnavailableError),
            ):
                manager.launch(
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )
            spawn.assert_not_called()

            proxy.close()
            self.assertTrue(custody.snapshot().was_host_reaped)
            replacement = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            self.assertIsNot(replacement, proxy)
        finally:
            manager.close()
            fixture.close()

    def test_failed_restart_fences_same_seal_until_predecessor_exact_cleanup(
        self,
    ) -> None:
        fixture = _SupervisorFixture()
        manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
        try:
            original = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            custody = object.__getattribute__(original, "_custody")
            with (
                patch.object(
                    type(original),
                    "_close_process",
                    autospec=True,
                    return_value=False,
                ),
                self.assertRaises(ComputerProviderSupervisorUnavailableError),
            ):
                manager.restart_readiness(original)

            inflight = tuple(object.__getattribute__(manager, "_inflight_launches").values())
            self.assertEqual(len(inflight), 1)
            control = inflight[0]
            self.assertIs(control.snapshot_predecessor_proxy(), original)
            self.assertIsNone(control.snapshot_proxy())
            self.assertIsNone(control.snapshot_custody())
            self.assertTrue(custody.snapshot().is_observed_alive)
            with (
                patch.object(supervisor_module, "_spawn_and_adopt_exact_process") as spawn,
                self.assertRaises(ComputerProviderSupervisorUnavailableError),
            ):
                manager.launch(
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )
            spawn.assert_not_called()

            original.close()
            self.assertTrue(custody.snapshot().was_host_reaped)
            replacement = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            self.assertIsNot(replacement, original)
        finally:
            manager.close()
            fixture.close()

    def test_preclaim_restart_failure_does_not_fence_ready_predecessor(self) -> None:
        fixture = _SupervisorFixture()
        manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
        try:
            original = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            with (
                patch.object(
                    type(original),
                    "_claim_readiness_restart",
                    autospec=True,
                    side_effect=KeyboardInterrupt("injected pre-claim failure"),
                ),
                self.assertRaises(ComputerProviderSupervisorUnavailableError),
            ):
                manager.restart_readiness(original)

            self.assertEqual(object.__getattribute__(manager, "_inflight_launches"), {})
            self.assertTrue(
                manager.recognizes_exact_ready_proxy(
                    original,
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )
            )
            replacement = manager.restart_readiness(original)
            self.assertIsNot(replacement, original)
        finally:
            manager.close()
            fixture.close()

    def test_adoption_failure_retains_detached_spawn_handle_until_takeover(self) -> None:
        fixture = _SupervisorFixture()
        manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
        try:
            with (
                patch.object(
                    supervisor_module._process._ExactChildCustody,
                    "_resume_pending_adoption_locked",
                    side_effect=OSError(errno.EIO, "injected custody adoption failure"),
                ),
                self.assertRaises(ComputerProviderSupervisorUnavailableError),
            ):
                manager.launch(
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )

            inflight = tuple(object.__getattribute__(manager, "_inflight_launches").values())
            self.assertEqual(len(inflight), 1)
            control = inflight[0]
            retained_process = object.__getattribute__(control, "_spawn_process")
            custody = control.snapshot_custody()
            self.assertIsNotNone(retained_process)
            self.assertFalse(retained_process._child_created)
            self.assertIsNotNone(custody)
            self.assertEqual(object.__getattribute__(custody, "_state"), "PENDING_SPAWN")
            self.assertFalse(control.is_complete())

            with (
                patch.object(supervisor_module._process, "_WORKER_GRACEFUL_EXIT_SECONDS", 0.01),
                patch.object(supervisor_module._process, "_WORKER_TERMINATE_SECONDS", 0.01),
                patch.object(supervisor_module._process, "_WORKER_KILL_SECONDS", 0.01),
            ):
                manager.close()

            self.assertTrue(custody.snapshot().was_host_reaped)
            self.assertEqual(object.__getattribute__(manager, "_inflight_launches"), {})
            self.assertTrue(object.__getattribute__(manager, "_close_complete").is_set())
        finally:
            manager.close()
            fixture.close()

    def test_factory_return_interruption_recovers_attached_registered_proxy(self) -> None:
        fixture = _SupervisorFixture()
        manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
        exact_factory = supervisor_module._new_launching_supervisor_proxy
        captured: list[Any] = []

        def construct_then_interrupt(*args: object, **kwargs: object):
            exact_factory(*args, **kwargs)
            launch_control = kwargs["launch_control"]
            proxy = launch_control.snapshot_proxy()
            captured.append(proxy)
            raise KeyboardInterrupt("injected factory return interruption")

        try:
            with (
                patch.object(
                    supervisor_module,
                    "_new_launching_supervisor_proxy",
                    side_effect=construct_then_interrupt,
                ),
                self.assertRaises(ComputerProviderSupervisorUnavailableError),
            ):
                manager.launch(
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )

            self.assertEqual(len(captured), 1)
            proxy = captured[0]
            custody = object.__getattribute__(proxy, "_custody")
            self.assertTrue(custody.snapshot().was_host_reaped)
            self.assertTrue(object.__getattribute__(proxy, "_cleanup_complete").is_set())
            self.assertNotIn(id(proxy), supervisor_module._process._FORK_SENSITIVE_PROXIES)
            self.assertEqual(object.__getattribute__(manager, "_inflight_launches"), {})
            self.assertEqual(object.__getattribute__(manager, "_proxies"), {})
        finally:
            manager.close()
            fixture.close()


if __name__ == "__main__":
    unittest.main()
