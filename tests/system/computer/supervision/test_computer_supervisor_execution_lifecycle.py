from __future__ import annotations

import copy
import os
import pickle
import signal
import threading
import time
import unittest
from unittest.mock import patch

import branespace.app.runtime.computer_supervisor as supervisor_module
import branespace.app.runtime.computer_supervisor_proxy as _proxy
from branespace.app.runtime.computer_supervisor import (
    ComputerProviderSupervisorManager,
    ComputerProviderSupervisorOutcomeUnknownError,
    ComputerProviderSupervisorUnavailableError,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_REQUEST_SCHEMA_VERSION,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    ComputerExecutionRequest,
)
from tests.support.computer.supervision.lifecycle import (
    _exact_custody,
    _wait_for_exact_custody_terminal,
)
from tests.support.computer.supervision.supervisor import (
    _OPERATION_ID,
    _PROVIDER_ID,
    _request,
    _SupervisorFixture,
)


class ComputerProviderSupervisorTests(unittest.TestCase):
    def test_readiness_custody_observation_failure_is_false_or_unavailable_never_raw(
        self,
    ) -> None:
        fixture = _SupervisorFixture()
        sentinel = "raw-readiness-poll-sentinel"
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            custody = _exact_custody(proxy)
            with patch.object(
                type(custody),
                "observe_nohang",
                side_effect=RuntimeError(sentinel),
            ):
                self.assertFalse(
                    manager.recognizes_exact_ready_proxy(
                        proxy,
                        recipe=fixture.recipe,
                        mounted_resource=fixture.mounted,
                        binding=fixture.binding,
                        declaration=fixture.declaration,
                    )
                )
                with self.assertRaises(ComputerProviderSupervisorUnavailableError) as raised:
                    proxy.freeze_for_operation(_OPERATION_ID)
                self.assertNotIn(sentinel, str(raised.exception))
                self.assertIsNone(raised.exception.__cause__)
                self.assertIsNone(raised.exception.__context__)
            manager.close()
        finally:
            fixture.close()

    def test_provider_failure_after_dispatch_is_unknown_and_never_retryable(self) -> None:
        fixture = _SupervisorFixture(handler_raises=True)
        sentinel = "private-dispatched-request-sentinel"
        transient_request = ComputerExecutionRequest.from_payload(
            {
                "schema_version": COMPUTER_EXECUTE_REQUEST_SCHEMA_VERSION,
                "executable": "/bin/echo",
                "arguments": [sentinel],
                "cwd": "/tmp",
            },
            contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
        )
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            lease = proxy.freeze_for_operation(_OPERATION_ID)
            with self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError) as raised:
                lease.invoke(
                    request=transient_request,
                    deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
                    limits=fixture.declaration.limits,
                )
            self.assertIsNone(raised.exception.__cause__)
            self.assertIsNone(raised.exception.__context__)
            traceback = raised.exception.__traceback__
            while traceback is not None:
                if (
                    traceback.tb_frame.f_globals.get("__name__")
                    == "branespace.app.runtime.computer_supervisor_proxy"
                ):
                    for value in traceback.tb_frame.f_locals.values():
                        self.assertNotIn(sentinel, repr(value))
                traceback = traceback.tb_next
            with self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError):
                lease.invoke(
                    request=_request(),
                    deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
                    limits=fixture.declaration.limits,
                )
            manager.close()
        finally:
            transient_request = None  # type: ignore[assignment]
            fixture.close()

    def test_known_deadline_response_uses_private_cleanup_transport_grace(self) -> None:
        fixture = _SupervisorFixture(late_deadline=True)
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            lease = proxy.freeze_for_operation(_OPERATION_ID)

            response = lease.invoke(
                request=_request(),
                deadline_monotonic_ns=time.monotonic_ns() + 50_000_000,
                limits=fixture.declaration.limits,
            )

            self.assertEqual(response.outcome, "deadline_exceeded")
            manager.close()
        finally:
            fixture.close()

    def test_post_deadline_completed_response_is_never_accepted(self) -> None:
        fixture = _SupervisorFixture(late_completed=True)
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            lease = proxy.freeze_for_operation(_OPERATION_ID)

            with self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError):
                lease.invoke(
                    request=_request(),
                    deadline_monotonic_ns=time.monotonic_ns() + 50_000_000,
                    limits=fixture.declaration.limits,
                )
            manager.close()
        finally:
            fixture.close()

    def test_valid_response_with_nonzero_worker_teardown_is_unknown(self) -> None:
        fixture = _SupervisorFixture(teardown_mode="nonzero")
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            lease = proxy.freeze_for_operation(_OPERATION_ID)

            with self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError):
                lease.invoke(
                    request=_request(),
                    deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
                    limits=fixture.declaration.limits,
                )
            manager.close()
        finally:
            fixture.close()

    def test_competing_reaper_after_response_is_custody_loss_never_success(self) -> None:
        fixture = _SupervisorFixture(teardown_mode="nonzero")
        reaped_statuses: list[int] = []
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            lease = proxy.freeze_for_operation(_OPERATION_ID)

            exact_clean_wait = _proxy._wait_for_exact_clean_exit

            def reap_before_supervisor_observation(custody, **kwargs):
                observed_pid, raw_status = os.waitpid(custody.exact_pid, 0)
                self.assertEqual(observed_pid, custody.exact_pid)
                reaped_statuses.append(raw_status)
                return exact_clean_wait(custody, **kwargs)

            with (
                patch.object(
                    _proxy,
                    "_wait_for_exact_clean_exit",
                    side_effect=reap_before_supervisor_observation,
                ),
                self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError),
            ):
                lease.invoke(
                    request=_request(),
                    deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
                    limits=fixture.declaration.limits,
                )

            self.assertEqual(len(reaped_statuses), 1)
            self.assertTrue(os.WIFEXITED(reaped_statuses[0]))
            self.assertEqual(os.WEXITSTATUS(reaped_statuses[0]), 9)
            self.assertEqual(_exact_custody(proxy).snapshot().state, "LOST")
            manager.close()
        finally:
            fixture.close()

    def test_plugin_atexit_cannot_change_clean_worker_teardown(self) -> None:
        fixture = _SupervisorFixture(teardown_mode="plugin_atexit_nonzero")
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            response = proxy.freeze_for_operation(_OPERATION_ID).invoke(
                request=_request(),
                deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
                limits=fixture.declaration.limits,
            )

            self.assertEqual(response.outcome, "completed")
            manager.close()
        finally:
            fixture.close()

    def test_valid_response_with_forced_worker_teardown_is_unknown(self) -> None:
        fixture = _SupervisorFixture(teardown_mode="hang")
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            lease = proxy.freeze_for_operation(_OPERATION_ID)

            with (
                patch.object(_proxy, "_WORKER_GRACEFUL_EXIT_SECONDS", 0.05),
                patch.object(supervisor_module._process, "_WORKER_TERMINATE_SECONDS", 0.05),
                patch.object(supervisor_module._process, "_WORKER_KILL_SECONDS", 0.05),
                self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError),
            ):
                lease.invoke(
                    request=_request(),
                    deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
                    limits=fixture.declaration.limits,
                )
            manager.close()
        finally:
            fixture.close()

    def test_frozen_worker_loss_is_unknown_without_replacement(self) -> None:
        fixture = _SupervisorFixture()
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            lease = proxy.freeze_for_operation(_OPERATION_ID)
            custody = _exact_custody(proxy)
            os.kill(custody.exact_pid, signal.SIGTERM)
            self.assertTrue(_wait_for_exact_custody_terminal(proxy).was_host_reaped)

            with self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError):
                lease.invoke(
                    request=_request(),
                    deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
                    limits=fixture.declaration.limits,
                )
            with self.assertRaises(ComputerProviderSupervisorUnavailableError):
                manager.restart_readiness(proxy)
            manager.close()
        finally:
            fixture.close()

    def test_dead_ready_worker_can_restart_before_operation_freeze(self) -> None:
        fixture = _SupervisorFixture()
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            custody = _exact_custody(proxy)
            os.kill(custody.exact_pid, signal.SIGTERM)
            self.assertTrue(_wait_for_exact_custody_terminal(proxy).was_host_reaped)

            replacement = manager.restart_readiness(proxy)

            self.assertTrue(
                manager.recognizes_exact_ready_proxy(
                    replacement,
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )
            )
            manager.close()
        finally:
            fixture.close()

    def test_parent_channel_close_cancels_callback_and_reaps_worker_boundedly(self) -> None:
        fixture = _SupervisorFixture(cancellation_loop=True)
        result: list[BaseException] = []
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            lease = proxy.freeze_for_operation(_OPERATION_ID)

            def invoke() -> None:
                try:
                    lease.invoke(
                        request=_request(),
                        deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
                        limits=fixture.declaration.limits,
                    )
                except BaseException as exc:
                    result.append(exc)

            invocation_thread = threading.Thread(target=invoke)
            invocation_thread.start()
            deadline = time.monotonic() + 1
            while object.__getattribute__(proxy, "_state") != "dispatched":
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.002)
            time.sleep(0.02)
            started = time.monotonic()
            manager.close()
            invocation_thread.join(3)

            self.assertLess(time.monotonic() - started, 3)
            self.assertFalse(invocation_thread.is_alive())
            self.assertTrue(_wait_for_exact_custody_terminal(proxy).was_host_reaped)
            self.assertEqual(len(result), 1)
            self.assertIsInstance(
                result[0],
                ComputerProviderSupervisorOutcomeUnknownError,
            )
        finally:
            fixture.close()

    @unittest.skipUnless(
        _proxy._OPERATION_CANCELLATION_SIGNAL is not None,
        "operation cancellation signaling requires POSIX SIGUSR1",
    )
    def test_exact_operation_cancellation_signals_once_and_returns_known_response(
        self,
    ) -> None:
        fixture = _SupervisorFixture(cancellation_loop=True)
        manager = None
        invocation_thread = None
        responses = []
        errors: list[BaseException] = []
        signalled: list[int] = []
        other_operation_id = "00000000-0000-4000-8000-000000000014"
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            lease = proxy.freeze_for_operation(_OPERATION_ID)
            custody = _exact_custody(proxy)
            exact_signal = type(custody).signal_exact

            def invoke() -> None:
                try:
                    responses.append(
                        lease.invoke(
                            request=_request(),
                            deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
                            limits=fixture.declaration.limits,
                        )
                    )
                except BaseException as exception:
                    errors.append(exception)

            def signal_exact(exact_custody, signal_number: int):
                self.assertIs(exact_custody, custody)
                signalled.append(signal_number)
                return exact_signal(exact_custody, signal_number)

            invocation_thread = threading.Thread(target=invoke)
            invocation_thread.start()
            deadline = time.monotonic() + 1
            while object.__getattribute__(proxy, "_state") != "dispatched":
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.002)

            with patch.object(type(custody), "signal_exact", new=signal_exact):
                self.assertFalse(lease.request_cancellation(other_operation_id))
                self.assertEqual(signalled, [])
                self.assertTrue(lease.request_cancellation(_OPERATION_ID))
                self.assertTrue(lease.request_cancellation(_OPERATION_ID))

            invocation_thread.join(3)
            self.assertFalse(invocation_thread.is_alive())
            self.assertEqual(errors, [])
            self.assertEqual([response.outcome for response in responses], ["cancelled"])
            self.assertEqual(signalled, [int(signal.SIGUSR1)])
        finally:
            if manager is not None:
                manager.close()
            if invocation_thread is not None:
                invocation_thread.join(3)
            fixture.close()

    def test_unsupported_operation_cancellation_is_false_without_losing_response(
        self,
    ) -> None:
        fixture = _SupervisorFixture()
        manager = None
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            lease = proxy.freeze_for_operation(_OPERATION_ID)
            custody = _exact_custody(proxy)

            with patch.object(_proxy, "_OPERATION_CANCELLATION_SIGNAL", None):
                self.assertFalse(lease.request_cancellation(_OPERATION_ID))
                self.assertFalse(lease.request_cancellation(_OPERATION_ID))

            self.assertEqual(object.__getattribute__(proxy, "_state"), "frozen")
            self.assertTrue(custody.observe_nohang().is_observed_alive)
            response = lease.invoke(
                request=_request(),
                deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
                limits=fixture.declaration.limits,
            )
            self.assertEqual(response.outcome, "completed")
        finally:
            if manager is not None:
                manager.close()
            fixture.close()

    def test_operation_cancellation_signal_failure_retains_known_response_path(
        self,
    ) -> None:
        fixture = _SupervisorFixture()
        manager = None
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            lease = proxy.freeze_for_operation(_OPERATION_ID)
            custody = _exact_custody(proxy)

            with patch.object(
                type(custody),
                "signal_exact",
                side_effect=OSError("injected operation cancellation signal failure"),
            ):
                self.assertFalse(lease.request_cancellation(_OPERATION_ID))

            self.assertEqual(object.__getattribute__(proxy, "_state"), "frozen")
            self.assertTrue(custody.observe_nohang().is_observed_alive)
            response = lease.invoke(
                request=_request(),
                deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
                limits=fixture.declaration.limits,
            )
            self.assertEqual(response.outcome, "completed")
        finally:
            if manager is not None:
                manager.close()
            fixture.close()

    def test_post_freeze_validation_failure_consumes_and_scrubs_transient_request(self) -> None:
        fixture = _SupervisorFixture()
        sentinel = "private-transient-command-sentinel"
        request = ComputerExecutionRequest.from_payload(
            {
                "schema_version": COMPUTER_EXECUTE_REQUEST_SCHEMA_VERSION,
                "executable": "/bin/echo",
                "arguments": [sentinel],
                "cwd": "/tmp",
            },
            contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
        )
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            lease = proxy.freeze_for_operation(_OPERATION_ID)

            with self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError) as raised:
                lease.invoke(
                    request=request,
                    deadline_monotonic_ns=time.monotonic_ns() - 1,
                    limits=fixture.declaration.limits,
                )

            self.assertIsNone(raised.exception.__cause__)
            self.assertIsNone(raised.exception.__context__)
            traceback = raised.exception.__traceback__
            while traceback is not None:
                if (
                    traceback.tb_frame.f_globals.get("__name__")
                    == "branespace.app.runtime.computer_supervisor_proxy"
                ):
                    for value in traceback.tb_frame.f_locals.values():
                        self.assertNotIn(sentinel, repr(value))
                traceback = traceback.tb_next
            with self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError):
                lease.invoke(
                    request=_request(),
                    deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
                    limits=fixture.declaration.limits,
                )
            manager.close()
        finally:
            request = None  # type: ignore[assignment]
            fixture.close()

    def test_teardown_failure_cannot_replace_the_fixed_post_dispatch_error(self) -> None:
        fixture = _SupervisorFixture()
        sentinel = "raw-reap-sentinel"
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            lease = proxy.freeze_for_operation(_OPERATION_ID)

            exact_reap = _proxy._bounded_reap_exact_process

            def reap_then_fail(process):
                exact_reap(process)
                raise OSError(sentinel)

            with (
                patch.object(
                    _proxy,
                    "_bounded_reap_exact_process",
                    side_effect=reap_then_fail,
                ),
                self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError) as raised,
            ):
                lease.invoke(
                    request=_request(),
                    deadline_monotonic_ns=time.monotonic_ns() - 1,
                    limits=fixture.declaration.limits,
                )
            self.assertNotIn(sentinel, str(raised.exception))
            self.assertIsNone(raised.exception.__cause__)
            self.assertIsNone(raised.exception.__context__)
            manager.close()
        finally:
            fixture.close()

    def test_socket_and_close_callback_failures_are_total_and_sanitized(self) -> None:
        fixture = _SupervisorFixture()
        sentinel = "raw-close-sentinel"

        class FailingControl:
            def shutdown(self, how: object) -> None:
                del how
                raise RuntimeError(sentinel)

            def close(self) -> None:
                raise RuntimeError(sentinel)

        exact_control = None
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            lease = proxy.freeze_for_operation(_OPERATION_ID)
            exact_control = object.__getattribute__(proxy, "_control")
            object.__setattr__(proxy, "_control", FailingControl())

            def fail_on_closed(value: object) -> None:
                del value
                raise RuntimeError(sentinel)

            object.__setattr__(proxy, "_on_closed", fail_on_closed)
            with self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError) as raised:
                lease.invoke(
                    request=_request(),
                    deadline_monotonic_ns=time.monotonic_ns() - 1,
                    limits=fixture.declaration.limits,
                )
            self.assertNotIn(sentinel, str(raised.exception))
            self.assertIsNone(raised.exception.__cause__)
            self.assertIsNone(raised.exception.__context__)
            manager.close()
        finally:
            if exact_control is not None:
                exact_control.close()
            fixture.close()

    def test_exact_custody_observation_failure_cannot_escape_teardown(self) -> None:
        fixture = _SupervisorFixture()
        sentinel = "raw-process-sentinel"
        manager = None
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            lease = proxy.freeze_for_operation(_OPERATION_ID)

            with (
                patch.object(
                    supervisor_module._process,
                    "_WAITPID",
                    side_effect=RuntimeError(sentinel),
                ),
                self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError) as raised,
            ):
                lease.invoke(
                    request=_request(),
                    deadline_monotonic_ns=time.monotonic_ns() - 1,
                    limits=fixture.declaration.limits,
                )
            self.assertNotIn(sentinel, str(raised.exception))
            self.assertIsNone(raised.exception.__cause__)
            self.assertIsNone(raised.exception.__context__)
            self.assertEqual(_exact_custody(proxy).snapshot().state, "OWNED_RUNNING")
            self.assertFalse(object.__getattribute__(proxy, "_cleanup_complete").is_set())
            self.assertIs(
                object.__getattribute__(manager, "_proxies").get(id(proxy)),
                proxy,
            )
            manager.close()
            self.assertTrue(_wait_for_exact_custody_terminal(proxy).was_host_reaped)
        finally:
            if manager is not None:
                manager.close()
            fixture.close()

    def test_manager_and_proxy_are_redacted_process_local_and_bounded_on_close(self) -> None:
        fixture = _SupervisorFixture()
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            lease = proxy.freeze_for_operation(_OPERATION_ID)
            self.assertNotIn(_PROVIDER_ID, repr(manager))
            self.assertNotIn(_PROVIDER_ID, repr(proxy))
            for value in (manager, proxy, lease):
                for operation in (
                    lambda value=value: copy.copy(value),
                    lambda value=value: copy.deepcopy(value),
                    lambda value=value: pickle.dumps(value),
                ):
                    with (
                        self.subTest(value=value, operation=operation),
                        self.assertRaises(TypeError),
                    ):
                        operation()
            manager.close()
            self.assertTrue(_wait_for_exact_custody_terminal(proxy).was_host_reaped)
        finally:
            fixture.close()

    def test_manager_close_signals_thirteen_workers_before_one_aggregate_reap_bound(self) -> None:
        fixture = _SupervisorFixture(teardown_mode="hang")
        manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
        proxies = []
        threads: list[threading.Thread] = []
        results: list[BaseException] = []

        try:
            for _ in range(13):
                proxies.append(
                    manager.launch(
                        recipe=fixture.recipe,
                        mounted_resource=fixture.mounted,
                        binding=fixture.binding,
                        declaration=fixture.declaration,
                    )
                )
            leases = tuple(proxy.freeze_for_operation(_OPERATION_ID) for proxy in proxies)

            def invoke(lease) -> None:
                try:
                    lease.invoke(
                        request=_request(),
                        deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
                        limits=fixture.declaration.limits,
                    )
                except BaseException as exc:
                    results.append(exc)

            with (
                patch.object(_proxy, "_WORKER_GRACEFUL_EXIT_SECONDS", 2.0),
                patch.object(supervisor_module._process, "_WORKER_TERMINATE_SECONDS", 0.1),
                patch.object(supervisor_module._process, "_WORKER_KILL_SECONDS", 0.1),
            ):
                threads = [threading.Thread(target=invoke, args=(lease,)) for lease in leases]
                for thread in threads:
                    thread.start()
                deadline = time.monotonic() + 2
                while any(
                    object.__getattribute__(proxy, "_state") != "verifying_response"
                    for proxy in proxies
                ):
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(0.002)
                started = time.monotonic()
                manager.close()
                elapsed = time.monotonic() - started
                for thread in threads:
                    thread.join(3)

            self.assertLess(elapsed, 3)
            self.assertTrue(all(not thread.is_alive() for thread in threads))
            self.assertEqual(len(results), 13)
            self.assertTrue(
                all(
                    isinstance(error, ComputerProviderSupervisorOutcomeUnknownError)
                    for error in results
                )
            )
        finally:
            manager.close()
            for thread in threads:
                thread.join(3)
            fixture.close()


if __name__ == "__main__":
    unittest.main()
