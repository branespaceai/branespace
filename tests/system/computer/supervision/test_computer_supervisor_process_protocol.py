from __future__ import annotations

import os
import select
import signal
import sys
import threading
import time
import unittest
from contextlib import suppress
from unittest.mock import patch

import branespace.app.runtime.computer_supervisor as supervisor_module
import branespace.app.runtime.computer_supervisor_protocol as _protocol
import branespace.app.runtime.computer_supervisor_proxy as _proxy
from branespace.app.runtime.computer_supervisor import (
    ComputerProviderSupervisorManager,
    ComputerProviderSupervisorOutcomeUnknownError,
    ComputerProviderSupervisorUnavailableError,
)
from tests.support.computer.supervision.lifecycle import (
    _wait_for_exact_custody_terminal,
)
from tests.support.computer.supervision.supervisor import (
    _OPERATION_ID,
    _declaration,
    _request,
    _SupervisorFixture,
)


def _read_fork_child_result(process_id: int, descriptor: int) -> bytes:
    readable, _, _ = select.select((descriptor,), (), (), 2)
    if not readable:
        os.kill(process_id, signal.SIGKILL)
        os.waitpid(process_id, 0)
        raise AssertionError("fork child did not reject copied supervisor state promptly")
    result = os.read(descriptor, 128)
    _, status = os.waitpid(process_id, 0)
    if status != 0:
        raise AssertionError("fork child did not exit cleanly after supervisor rejection")
    return result


class ComputerProviderSupervisorTests(unittest.TestCase):
    @unittest.skipUnless(hasattr(os, "fork"), "requires POSIX fork")
    def test_ready_fork_copy_rejects_before_inherited_lock_and_parent_invokes_once(self) -> None:
        fixture = _SupervisorFixture()
        lock_acquired = threading.Event()
        release_lock = threading.Event()
        holder = None
        manager = None
        process_id = None
        reader = None
        writer = None
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            proxy_lock = object.__getattribute__(proxy, "_lock")

            def hold_proxy_lock() -> None:
                with proxy_lock:
                    lock_acquired.set()
                    release_lock.wait(2)

            holder = threading.Thread(target=hold_proxy_lock)
            holder.start()
            self.assertTrue(lock_acquired.wait(1))
            reader, writer = os.pipe()
            process_id = os.fork()
            if process_id == 0:
                os.close(reader)
                result = b"raw-child-failure"
                try:
                    proxy.freeze_for_operation(_OPERATION_ID)
                except ComputerProviderSupervisorUnavailableError:
                    result = b"rejected"
                os.write(writer, result)
                os.close(writer)
                os._exit(0)
            os.close(writer)
            writer = None
            try:
                self.assertEqual(_read_fork_child_result(process_id, reader), b"rejected")
                process_id = None
            finally:
                os.close(reader)
                reader = None
            release_lock.set()
            holder.join(2)
            self.assertFalse(holder.is_alive())
            lease = proxy.freeze_for_operation(_OPERATION_ID)
            response = lease.invoke(
                request=_request(),
                deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
                limits=fixture.declaration.limits,
            )
            self.assertEqual(response.outcome, "completed")
        finally:
            release_lock.set()
            if holder is not None:
                holder.join(2)
            if process_id is not None:
                with suppress(ProcessLookupError):
                    os.kill(process_id, signal.SIGKILL)
                with suppress(ChildProcessError):
                    os.waitpid(process_id, 0)
            for descriptor in (reader, writer):
                if descriptor is not None:
                    with suppress(OSError):
                        os.close(descriptor)
            if manager is not None:
                manager.close()
            fixture.close()

    @unittest.skipUnless(hasattr(os, "fork"), "requires POSIX fork")
    def test_frozen_fork_copy_is_unknown_while_parent_lease_remains_single_use(self) -> None:
        fixture = _SupervisorFixture()
        manager = None
        process_id = None
        reader = None
        writer = None
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            lease = proxy.freeze_for_operation(_OPERATION_ID)
            reader, writer = os.pipe()
            process_id = os.fork()
            if process_id == 0:
                os.close(reader)
                result = b"raw-child-failure"
                try:
                    lease.invoke(
                        request=_request(),
                        deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
                        limits=fixture.declaration.limits,
                    )
                except ComputerProviderSupervisorOutcomeUnknownError:
                    result = b"rejected"
                os.write(writer, result)
                os.close(writer)
                os._exit(0)
            os.close(writer)
            writer = None
            try:
                self.assertEqual(_read_fork_child_result(process_id, reader), b"rejected")
                process_id = None
            finally:
                os.close(reader)
                reader = None
            response = lease.invoke(
                request=_request(),
                deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
                limits=fixture.declaration.limits,
            )
            self.assertEqual(response.outcome, "completed")
        finally:
            if process_id is not None:
                with suppress(ProcessLookupError):
                    os.kill(process_id, signal.SIGKILL)
                with suppress(ChildProcessError):
                    os.waitpid(process_id, 0)
            for descriptor in (reader, writer):
                if descriptor is not None:
                    with suppress(OSError):
                        os.close(descriptor)
            if manager is not None:
                manager.close()
            fixture.close()

    @unittest.skipUnless(hasattr(os, "fork"), "requires POSIX fork")
    def test_sleeping_fork_child_cannot_retain_endpoints_or_delay_parent_close(self) -> None:
        fixture = _SupervisorFixture()
        manager = None
        process_id = None
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            process_id = os.fork()
            if process_id == 0:
                time.sleep(2)
                os._exit(0)
            started = time.monotonic()
            manager.close()
            self.assertLess(time.monotonic() - started, 1)
            self.assertTrue(_wait_for_exact_custody_terminal(proxy).was_host_reaped)
            observed, _ = os.waitpid(process_id, os.WNOHANG)
            self.assertEqual(observed, 0)
            os.kill(process_id, signal.SIGKILL)
            os.waitpid(process_id, 0)
            process_id = None
        finally:
            if process_id is not None:
                with suppress(ProcessLookupError):
                    os.kill(process_id, signal.SIGKILL)
                with suppress(ChildProcessError):
                    os.waitpid(process_id, 0)
            if manager is not None:
                manager.close()
            fixture.close()

    @unittest.skipUnless(hasattr(os, "fork"), "requires POSIX fork")
    def test_launch_through_registration_is_serialized_against_fork_snapshot(self) -> None:
        fixture = _SupervisorFixture()
        manager = None
        entered_launch = threading.Event()
        permit_launch = threading.Event()
        proxies: list[object] = []
        failures: list[BaseException] = []
        process_id = None
        exact_inner_launch = supervisor_module._launch_worker_with_fork_gate_held

        def delayed_inner_launch(*args, **kwargs):
            entered_launch.set()
            if not permit_launch.wait(2):
                raise RuntimeError("launch serialization test timed out")
            return exact_inner_launch(*args, **kwargs)

        def launch() -> None:
            try:
                if manager is None:
                    raise RuntimeError("launch manager is unavailable")
                proxies.append(
                    manager.launch(
                        recipe=fixture.recipe,
                        mounted_resource=fixture.mounted,
                        binding=fixture.binding,
                        declaration=fixture.declaration,
                    )
                )
            except BaseException as exc:
                failures.append(exc)

        launch_thread = threading.Thread(target=launch)
        release_thread = threading.Thread(
            target=lambda: (time.sleep(0.1), permit_launch.set()),
        )
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            with patch.object(
                supervisor_module,
                "_launch_worker_with_fork_gate_held",
                side_effect=delayed_inner_launch,
            ):
                launch_thread.start()
                self.assertTrue(entered_launch.wait(1))
                release_thread.start()
                started = time.monotonic()
                process_id = os.fork()
                if process_id == 0:
                    os._exit(0)
                os.waitpid(process_id, 0)
                process_id = None
                elapsed = time.monotonic() - started
                launch_thread.join(2)
                release_thread.join(2)
            self.assertGreater(elapsed, 0.08)
            self.assertFalse(launch_thread.is_alive())
            self.assertEqual(failures, [])
            self.assertEqual(len(proxies), 1)
        finally:
            permit_launch.set()
            if process_id is not None:
                with suppress(ProcessLookupError):
                    os.kill(process_id, signal.SIGKILL)
                with suppress(ChildProcessError):
                    os.waitpid(process_id, 0)
            launch_thread.join(2)
            release_thread.join(2)
            if manager is not None:
                manager.close()
            fixture.close()

    def test_clean_exec_handshake_and_single_use_round_trip(self) -> None:
        fixture = _SupervisorFixture()
        launched_arguments: list[tuple[str, ...]] = []
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            exact_popen = supervisor_module.subprocess.Popen

            def record_clean_exec(arguments, *args, **kwargs):
                launched_arguments.append(tuple(arguments))
                return exact_popen(arguments, *args, **kwargs)

            with patch.object(
                supervisor_module.subprocess,
                "Popen",
                side_effect=record_clean_exec,
            ):
                proxy = manager.launch(
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )
            self.assertEqual(
                launched_arguments[0][:5],
                (
                    sys.executable,
                    "-I",
                    "-B",
                    "-m",
                    "branespace.app.runtime.computer_supervisor_worker",
                ),
            )
            self.assertFalse(hasattr(proxy, "_process"))
            self.assertTrue(
                manager.recognizes_exact_ready_proxy(
                    proxy,
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )
            )
            lease = proxy.freeze_for_operation(_OPERATION_ID)
            self.assertTrue(
                manager.recognizes_exact_frozen_lease(
                    lease,
                    operation_id=_OPERATION_ID,
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )
            )
            exact_request_revalidator = (
                _protocol.revalidate_computer_execution_request_against_limits
            )
            with patch.object(
                _protocol,
                "revalidate_computer_execution_request_against_limits",
                wraps=exact_request_revalidator,
            ) as request_revalidator:
                response = lease.invoke(
                    request=_request(),
                    deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
                    limits=fixture.declaration.limits,
                )
            self.assertEqual(request_revalidator.call_count, 1)
            self.assertEqual(response.outcome, "completed")
            self.assertEqual(response.stdout_bytes, b"ok")
            self.assertTrue(_wait_for_exact_custody_terminal(proxy).is_clean_exit)
            with self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError):
                lease.invoke(
                    request=_request(),
                    deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
                    limits=fixture.declaration.limits,
                )
            manager.close()
        finally:
            fixture.close()

    def test_worker_receive_revalidates_request_against_exact_sealed_limits(self) -> None:
        fixture = _SupervisorFixture()
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            identity = object.__getattribute__(proxy, "_identity")
            request = _request()
            deadline_monotonic_ns = time.monotonic_ns() + 5_000_000_000
            body = _protocol._execution_request_body(
                identity=identity,
                operation_id=_OPERATION_ID,
                request=request,
                deadline_monotonic_ns=deadline_monotonic_ns,
                limits=fixture.declaration.limits,
            )
            exact_request_revalidator = (
                _protocol.revalidate_computer_execution_request_against_limits
            )
            with (
                patch.object(
                    _protocol,
                    "_receive_envelope",
                    return_value=body,
                ),
                patch.object(
                    _protocol,
                    "revalidate_computer_execution_request_against_limits",
                    wraps=exact_request_revalidator,
                ) as request_revalidator,
            ):
                operation_id, request_snapshot, deadline, limits = (
                    _protocol._receive_execution_request(
                        object(),
                        identity=identity,
                        expected_limits=fixture.declaration.limits,
                        deadline_monotonic_ns=deadline_monotonic_ns,
                    )
                )
            self.assertEqual(request_revalidator.call_count, 1)
            self.assertEqual(operation_id, _OPERATION_ID)
            self.assertEqual(request_snapshot, request)
            self.assertIsNot(request_snapshot, request)
            self.assertEqual(deadline, deadline_monotonic_ns)
            self.assertEqual(limits, fixture.declaration.limits)
            manager.close()
        finally:
            fixture.close()

    def test_valid_response_plus_duplicate_frame_is_outcome_unknown(self) -> None:
        fixture = _SupervisorFixture(duplicate_response=True)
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

    def test_response_verification_baseexception_cannot_strand_claimed_reaper(self) -> None:

        for helper_name in ("_wait_for_exact_clean_exit", "_require_exact_control_eof"):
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
                cleanup_complete = object.__getattribute__(proxy, "_cleanup_complete")
                lease = proxy.freeze_for_operation(_OPERATION_ID)
                with (
                    self.subTest(helper_name=helper_name),
                    patch.object(
                        _proxy,
                        helper_name,
                        side_effect=KeyboardInterrupt("private-verification-interrupt"),
                    ),
                    self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError),
                ):
                    lease.invoke(
                        request=_request(),
                        deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
                        limits=fixture.declaration.limits,
                    )
                self.assertTrue(cleanup_complete.is_set())
                self.assertTrue(_wait_for_exact_custody_terminal(proxy).was_host_reaped)
                started = time.monotonic()
                manager.close()
                self.assertLess(time.monotonic() - started, 0.5)
            finally:
                if manager is not None:
                    manager.close()
                fixture.close()

    def test_ready_worker_can_restart_only_from_its_identical_owned_seal(self) -> None:
        fixture = _SupervisorFixture()
        try:
            first_manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            second_manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            first = first_manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            self.assertFalse(
                second_manager.recognizes_exact_ready_proxy(
                    first,
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )
            )
            replacement = first_manager.restart_readiness(first)
            self.assertTrue(
                first_manager.recognizes_exact_ready_proxy(
                    replacement,
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )
            )
            with self.assertRaises(ComputerProviderSupervisorUnavailableError):
                first_manager.restart_readiness(first)
            lease = replacement.freeze_for_operation(_OPERATION_ID)
            with self.assertRaises(ComputerProviderSupervisorUnavailableError):
                replacement.freeze_for_operation(_OPERATION_ID)
            self.assertFalse(
                second_manager.recognizes_exact_frozen_lease(
                    lease,
                    operation_id=_OPERATION_ID,
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )
            )
            first_manager.close()
            second_manager.close()
        finally:
            fixture.close()

    def test_restart_claim_blocks_an_interleaving_operation_freeze(self) -> None:
        fixture = _SupervisorFixture()
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            restart_claimed = threading.Event()
            permit_relaunch = threading.Event()
            replacement: list[object] = []

            exact_launcher = supervisor_module._launch_worker

            def delayed_launcher(*args, **kwargs):
                restart_claimed.set()
                if not permit_relaunch.wait(2):
                    raise RuntimeError("test relaunch gate timed out")
                return exact_launcher(*args, **kwargs)

            def restart() -> None:
                replacement.append(manager.restart_readiness(proxy))

            with patch.object(supervisor_module, "_launch_worker", side_effect=delayed_launcher):
                restart_thread = threading.Thread(target=restart)
                restart_thread.start()
                self.assertTrue(restart_claimed.wait(2))
                with self.assertRaises(ComputerProviderSupervisorUnavailableError):
                    proxy.freeze_for_operation(_OPERATION_ID)
                permit_relaunch.set()
                restart_thread.join(3)

            self.assertFalse(restart_thread.is_alive())
            self.assertEqual(len(replacement), 1)
            manager.close()
        finally:
            fixture.close()

    def test_worker_resolver_declaration_must_match_the_parent_mounted_value(self) -> None:
        fixture = _SupervisorFixture(resolved_display_label="Drifted label")
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            with self.assertRaises(ComputerProviderSupervisorUnavailableError):
                manager.launch(
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )
            manager.close()
        finally:
            fixture.close()

    def test_parent_launch_rejects_declaration_drift_from_the_mounted_seal(self) -> None:
        fixture = _SupervisorFixture()
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            with self.assertRaises(ComputerProviderSupervisorUnavailableError):
                manager.launch(
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=_declaration(display_label="Drifted label"),
                )
            manager.close()
        finally:
            fixture.close()

    def test_worker_rejects_resolver_mutation_of_the_registered_handler_code(self) -> None:
        fixture = _SupervisorFixture(mutate_handler_code=True)
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            with self.assertRaises(ComputerProviderSupervisorUnavailableError):
                manager.launch(
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )
            manager.close()
        finally:
            fixture.close()

    def test_worker_rejects_a_one_argument_handler_with_forged_signature(self) -> None:
        fixture = _SupervisorFixture(forged_handler_signature=True)
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            with self.assertRaises(ComputerProviderSupervisorUnavailableError):
                manager.launch(
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )
            manager.close()
        finally:
            fixture.close()

    def test_launch_failure_cleanup_never_replaces_fixed_unavailable_error(self) -> None:
        fixture = _SupervisorFixture(forged_handler_signature=True)
        sentinel = "raw-launch-cleanup-sentinel"
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)

            exact_reap = supervisor_module._bounded_reap_exact_process

            def reap_then_fail(process):
                exact_reap(process)
                raise RuntimeError(sentinel)

            with (
                patch.object(
                    supervisor_module,
                    "_bounded_reap_exact_process",
                    side_effect=reap_then_fail,
                ),
                self.assertRaises(ComputerProviderSupervisorUnavailableError) as raised,
            ):
                manager.launch(
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )
            self.assertNotIn(sentinel, str(raised.exception))
            self.assertIsNone(raised.exception.__cause__)
            self.assertIsNone(raised.exception.__context__)
            manager.close()
        finally:
            fixture.close()


if __name__ == "__main__":
    unittest.main()
