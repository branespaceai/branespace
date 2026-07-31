from __future__ import annotations

import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from branespace.app.services.computer_executions import commands
from branespace.app.services.computer_executions.persistence import (
    ComputerExecutionT1PersistenceState,
)
from branespace.app.services.computer_executions.process_gates import (
    ComputerExecutionProcessGates,
    ComputerExecutionProcessGateShutdownState,
    PhysicalResourceGateOperationHandoff,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    ComputerExecutionDirectResultState,
)
from tests.support.computer.execution_service_fixtures import (
    OPERATION_ID,
    OUTPUT_MARKER,
    PROVIDER_EXCEPTION_MARKER,
    REQUEST_PATH_MARKER,
    _fixture,
)
from tests.support.computer.execution_service_harnesses import (
    _Harness,
    _RaiseAfterPhysicalAcquire,
)


class DirectSupervisedComputerExecutionServiceTests(unittest.TestCase):
    def test_real_gate_call_to_store_base_exception_releases_exact_handoff(self) -> None:
        fixture = _fixture(origin="local.cli")
        harness = _Harness(fixture)
        real_gates = ComputerExecutionProcessGates()
        raising_gates = _RaiseAfterPhysicalAcquire(real_gates)

        with harness.installed(fake_physical_handoff=False):
            service = harness.service(process_gates=raising_gates)
            with self.assertRaises(KeyboardInterrupt):
                service.execute_supervised(fixture.command)

        real_gates.begin_shutdown()
        shutdown = real_gates.finish_shutdown(timeout_seconds=0.0)
        self.assertIs(
            shutdown.state,
            ComputerExecutionProcessGateShutdownState.COMPLETE,
        )
        self.assertEqual(shutdown.active_physical_leases, 0)
        self.assertEqual(shutdown.newly_quarantined_physical_resources, 0)
        self.assertNotIn("catalog.prepare", harness.events)

    def test_real_gate_foreign_thread_retained_custody_drains_during_shutdown(
        self,
    ) -> None:
        fixture = _fixture(origin="local.cli")
        harness = _Harness(fixture)
        harness.handoff.invoke_error = RuntimeError("provider outcome is uncertain")
        harness.catalog.retain_error = RuntimeError("fence acknowledgement lost")
        real_gates = ComputerExecutionProcessGates()
        service = harness.service(process_gates=real_gates)
        results: list[Any] = []
        failures: list[BaseException] = []

        def execute_on_worker() -> None:
            try:
                results.append(service.execute_supervised(fixture.command))
            except BaseException as error:
                failures.append(error)

        with harness.installed(fake_physical_handoff=False):
            worker = threading.Thread(target=execute_on_worker)
            worker.start()
            worker.join(timeout=2.0)

        self.assertFalse(worker.is_alive())
        self.assertEqual(failures, [])
        self.assertEqual(len(results), 1)
        self.assertIs(
            results[0].state,
            ComputerExecutionDirectResultState.OUTCOME_UNKNOWN,
        )
        retain_calls_before_zero = harness.events.count("catalog.retain_quarantine")
        started = time.monotonic()
        incomplete = service.finish_shutdown(timeout_seconds=0.0)
        elapsed = time.monotonic() - started

        self.assertLess(elapsed, 0.1)
        self.assertEqual(
            harness.events.count("catalog.retain_quarantine"),
            retain_calls_before_zero,
        )
        self.assertIs(
            incomplete.state,
            ComputerExecutionProcessGateShutdownState.INCOMPLETE,
        )
        self.assertEqual(incomplete.active_physical_leases, 1)

        harness.catalog.retain_error = None
        completed = service.finish_shutdown(timeout_seconds=1.0)

        self.assertIs(
            completed.state,
            ComputerExecutionProcessGateShutdownState.COMPLETE,
        )
        self.assertEqual(completed.active_physical_leases, 0)
        self.assertEqual(service._unfenced_custodies, [])

    def test_real_gate_worker_pre_t1_handoff_failures_remain_safely_drained(
        self,
    ) -> None:
        fixture = _fixture(origin="local.cli")
        for failure_kind in ("one_shot", "persistent"):
            with self.subTest(failure_kind=failure_kind):
                harness = _Harness(fixture)
                harness.t1_result = SimpleNamespace(
                    state=ComputerExecutionT1PersistenceState.EXPIRED,
                    receipt=None,
                    idempotency_record=None,
                )
                if failure_kind == "one_shot":
                    harness.handoff.close_errors = [
                        RuntimeError("one-shot supervisor close failure")
                    ]
                else:
                    harness.handoff.close_error = RuntimeError(
                        "persistent supervisor close failure"
                    )
                real_gates = ComputerExecutionProcessGates()
                service = harness.service(process_gates=real_gates)
                results: list[Any] = []
                failures: list[BaseException] = []

                def execute_on_worker(
                    execution_service: commands.DirectSupervisedComputerExecutionService,
                    result_sink: list[Any],
                    failure_sink: list[BaseException],
                ) -> None:
                    try:
                        result_sink.append(execution_service.execute_supervised(fixture.command))
                    except BaseException as error:
                        failure_sink.append(error)

                with harness.installed(fake_physical_handoff=False):
                    worker = threading.Thread(
                        target=execute_on_worker,
                        args=(service, results, failures),
                    )
                    worker.start()
                    worker.join(timeout=2.0)

                self.assertFalse(worker.is_alive())
                self.assertEqual(failures, [])
                self.assertEqual(len(results), 1)
                self.assertIs(
                    results[0].state,
                    ComputerExecutionDirectResultState.UNAVAILABLE,
                )
                if failure_kind == "one_shot":
                    self.assertEqual(service._unfenced_custodies, [])
                    completed = service.finish_shutdown(timeout_seconds=0.0)
                    self.assertIs(
                        completed.state,
                        ComputerExecutionProcessGateShutdownState.COMPLETE,
                    )
                else:
                    self.assertEqual(len(service._unfenced_custodies), 1)
                    incomplete = service.finish_shutdown(timeout_seconds=0.0)
                    self.assertIs(
                        incomplete.state,
                        ComputerExecutionProcessGateShutdownState.INCOMPLETE,
                    )
                    self.assertEqual(incomplete.active_physical_leases, 1)
                    harness.handoff.close_error = None
                    completed = service.finish_shutdown(timeout_seconds=1.0)
                    self.assertIs(
                        completed.state,
                        ComputerExecutionProcessGateShutdownState.COMPLETE,
                    )
                    self.assertEqual(service._unfenced_custodies, [])

    def test_real_gate_t1_base_exception_quarantines_without_callback(self) -> None:
        fixture = _fixture(origin="local.cli")
        harness = _Harness(fixture)
        harness.persist_t1_error = KeyboardInterrupt()
        real_gates = ComputerExecutionProcessGates()

        with harness.installed(fake_physical_handoff=False):
            service = harness.service(process_gates=real_gates)
            with self.assertRaises(KeyboardInterrupt):
                service.execute_supervised(fixture.command)

        self.assertEqual(harness.handoff.invoke_count, 0)
        self.assertEqual(harness.persist_t2_calls, 0)
        self.assertEqual(
            real_gates.quarantined_operation_id(
                physical_resource_lock_id=fixture.binding.physical_resource_lock_id
            ),
            OPERATION_ID,
        )
        completed = service.finish_shutdown(timeout_seconds=0.0)
        self.assertIs(
            completed.state,
            ComputerExecutionProcessGateShutdownState.COMPLETE,
        )

    def test_real_gate_t2_interruptions_never_disclose_transient_response(self) -> None:
        fixture = _fixture(origin="local.cli")

        confirm_harness = _Harness(fixture)
        confirm_harness.confirm_t2_error = RuntimeError("T2 confirmation interrupted")
        confirm_gates = ComputerExecutionProcessGates()
        with confirm_harness.installed(fake_physical_handoff=False):
            confirm_service = confirm_harness.service(process_gates=confirm_gates)
            confirm_result = confirm_service.execute_supervised(fixture.command)

        self.assertIs(
            confirm_result.state,
            ComputerExecutionDirectResultState.OUTCOME_UNKNOWN,
        )
        self.assertIsNone(confirm_result.provider_response)
        self.assertEqual(
            confirm_gates.quarantined_operation_id(
                physical_resource_lock_id=fixture.binding.physical_resource_lock_id
            ),
            OPERATION_ID,
        )
        self.assertIs(
            confirm_service.finish_shutdown(timeout_seconds=0.0).state,
            ComputerExecutionProcessGateShutdownState.COMPLETE,
        )

        close_harness = _Harness(fixture)
        close_gates = ComputerExecutionProcessGates()

        def interrupted_close(_handoff: PhysicalResourceGateOperationHandoff) -> None:
            raise RuntimeError("confirmed T2 release interrupted")

        with (
            close_harness.installed(fake_physical_handoff=False),
            patch.object(
                PhysicalResourceGateOperationHandoff,
                "close_after_confirmed_t2",
                interrupted_close,
            ),
        ):
            close_service = close_harness.service(process_gates=close_gates)
            close_result = close_service.execute_supervised(fixture.command)

        self.assertIs(
            close_result.state,
            ComputerExecutionDirectResultState.UNAVAILABLE,
        )
        self.assertEqual(close_result.reason_code, "release_unavailable")
        self.assertIsNone(close_result.provider_response)
        self.assertIsNone(
            close_gates.quarantined_operation_id(
                physical_resource_lock_id=fixture.binding.physical_resource_lock_id
            )
        )
        self.assertEqual(len(close_service._unfenced_custodies), 1)
        completed = close_service.finish_shutdown(timeout_seconds=0.0)
        self.assertIs(
            completed.state,
            ComputerExecutionProcessGateShutdownState.COMPLETE,
        )
        self.assertEqual(close_service._unfenced_custodies, [])

    def test_real_gate_failure_results_do_not_leak_sensitive_transient_values(
        self,
    ) -> None:
        fixture = _fixture(origin="local.cli")
        secret_exception = RuntimeError(
            " ".join(
                (
                    PROVIDER_EXCEPTION_MARKER,
                    fixture.token.to_transport_value(),
                    REQUEST_PATH_MARKER,
                    OUTPUT_MARKER.decode("ascii"),
                )
            )
        )
        for phase in ("t1", "provider", "t2"):
            with self.subTest(phase=phase):
                harness = _Harness(fixture)
                if phase == "t1":
                    harness.persist_t1_error = secret_exception
                elif phase == "provider":
                    harness.handoff.invoke_error = secret_exception
                else:
                    harness.persist_t2_error = secret_exception
                real_gates = ComputerExecutionProcessGates()
                with harness.installed(fake_physical_handoff=False):
                    service = harness.service(process_gates=real_gates)
                    result = service.execute_supervised(fixture.command)

                rendered = repr(result) + str(result.to_payload())
                self.assertIs(
                    result.state,
                    ComputerExecutionDirectResultState.OUTCOME_UNKNOWN,
                )
                self.assertIsNone(result.provider_response)
                for marker in (
                    PROVIDER_EXCEPTION_MARKER,
                    fixture.token.to_transport_value(),
                    REQUEST_PATH_MARKER,
                    OUTPUT_MARKER.decode("ascii"),
                ):
                    self.assertNotIn(marker, rendered)
                    self.assertNotIn(marker, " ".join(harness.events))
                self.assertIs(
                    service.finish_shutdown(timeout_seconds=0.0).state,
                    ComputerExecutionProcessGateShutdownState.COMPLETE,
                )

    def test_failure_metadata_never_echoes_token_request_output_or_exception(self) -> None:
        fixture = _fixture()
        harness = _Harness(fixture)
        harness.handoff.invoke_error = RuntimeError(
            " ".join(
                (
                    PROVIDER_EXCEPTION_MARKER,
                    fixture.token.to_transport_value(),
                    REQUEST_PATH_MARKER,
                    OUTPUT_MARKER.decode("ascii"),
                )
            )
        )

        result = harness.execute()
        rendered = repr(result) + str(result.to_payload())

        self.assertIs(result.state, ComputerExecutionDirectResultState.OUTCOME_UNKNOWN)
        for marker in (
            PROVIDER_EXCEPTION_MARKER,
            fixture.token.to_transport_value(),
            REQUEST_PATH_MARKER,
            OUTPUT_MARKER.decode("ascii"),
        ):
            self.assertNotIn(marker, rendered)
            self.assertNotIn(marker, " ".join(harness.events))
        assert harness.last_persist_t1 is not None
        self.assertNotIn("request", harness.last_persist_t1)
        self.assertIsNone(harness.last_persist_t2)

    def test_shutdown_methods_delegate_to_the_process_gate_manager(self) -> None:
        fixture = _fixture()
        harness = _Harness(fixture)
        service = harness.service()

        service.begin_shutdown()
        result = service.finish_shutdown(timeout_seconds=1.0)

        self.assertEqual(result, harness.gates.shutdown_result)
        self.assertEqual(
            harness.events,
            [
                "gates.begin_shutdown",
                "gates.begin_shutdown",
                "gates.finish_shutdown",
            ],
        )

    def test_monotonic_clock_has_the_host_default_when_not_injected(self) -> None:
        fixture = _fixture()
        harness = _Harness(fixture)

        service = commands.DirectSupervisedComputerExecutionService(
            app_home=Path("/tmp/brane-direct-service-default-clock"),
            catalog=harness.catalog,
            process_gates=harness.gates,
        )

        self.assertIs(service._monotonic_ns, commands.time.monotonic_ns)


if __name__ == "__main__":
    unittest.main()
