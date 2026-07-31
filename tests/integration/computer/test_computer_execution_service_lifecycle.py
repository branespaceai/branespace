from __future__ import annotations

import unittest
from types import SimpleNamespace

from branespace.app.services.computer_executions.persistence import (
    ComputerExecutionPersistenceUnavailableError,
    ComputerExecutionT1PersistenceState,
)
from branespace.app.services.computer_executions.process_gates import (
    ComputerExecutionProcessGateShutdownState,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    ComputerExecutionDirectResultState,
)
from tests.support.computer.execution_service_fixtures import (
    OPERATION_ID,
    OUTPUT_MARKER,
    PROVIDER_EXCEPTION_MARKER,
    QUARANTINING_OPERATION_ID,
    _fixture,
)
from tests.support.computer.execution_service_harnesses import (
    _Harness,
)


class DirectSupervisedComputerExecutionServiceTests(unittest.TestCase):
    def test_every_non_written_t1_state_closes_handoff_without_provider_work(self) -> None:
        fixture = _fixture()
        for state, expected in (
            (
                ComputerExecutionT1PersistenceState.EXPIRED,
                ComputerExecutionDirectResultState.CHALLENGE_EXPIRED,
            ),
            (
                ComputerExecutionT1PersistenceState.IDEMPOTENCY_CONFLICT,
                ComputerExecutionDirectResultState.IDEMPOTENCY_CONFLICT,
            ),
            (
                ComputerExecutionT1PersistenceState.DUPLICATE_IN_PROGRESS,
                ComputerExecutionDirectResultState.DUPLICATE_IN_PROGRESS,
            ),
            (
                ComputerExecutionT1PersistenceState.DUPLICATE_COMPLETED,
                ComputerExecutionDirectResultState.DUPLICATE_COMPLETED,
            ),
        ):
            with self.subTest(state=state):
                harness = _Harness(fixture)
                record = (
                    SimpleNamespace(invocation_id=QUARANTINING_OPERATION_ID)
                    if state
                    in {
                        ComputerExecutionT1PersistenceState.DUPLICATE_IN_PROGRESS,
                        ComputerExecutionT1PersistenceState.DUPLICATE_COMPLETED,
                    }
                    else SimpleNamespace(invocation_id=None)
                )
                harness.t1_result = SimpleNamespace(
                    state=state,
                    receipt=None,
                    idempotency_record=record,
                )
                result = harness.execute()
                self.assertIs(result.state, expected)
                self.assertIn("handoff.close_pre_t1", harness.events)
                self.assertIn("physical.close_pre_t1", harness.events)
                self.assertEqual(harness.handoff.invoke_count, 0)
                self.assertNotIn("catalog.retain_quarantine", harness.events)

        unavailable = _Harness(fixture)
        unavailable.persist_t1_error = ComputerExecutionPersistenceUnavailableError()
        result = unavailable.execute()
        self.assertIs(result.state, ComputerExecutionDirectResultState.UNAVAILABLE)
        self.assertIn("handoff.close_pre_t1", unavailable.events)
        self.assertNotIn("catalog.retain_quarantine", unavailable.events)

    def test_uncertainty_at_every_post_t1_boundary_quarantines_in_exact_order(self) -> None:
        fixture = _fixture()

        def cases() -> list[tuple[str, _Harness]]:
            persist = _Harness(fixture)
            persist.persist_t1_error = RuntimeError("t1 uncertainty")
            confirm = _Harness(fixture)
            confirm.confirm_t1_error = RuntimeError("t1 readback uncertainty")
            http_release = _Harness(fixture)
            http_release.gates.http_lease.close_error = RuntimeError("release failed")
            claim = _Harness(fixture)
            claim.handoff.claim_error = RuntimeError("claim failed")
            monotonic = _Harness(fixture)
            monotonic.monotonic_error = RuntimeError("clock failed")
            invoke = _Harness(fixture)
            invoke.handoff.invoke_error = RuntimeError(PROVIDER_EXCEPTION_MARKER)
            invalid_response = _Harness(fixture)
            invalid_response.handoff.response = {"invalid": True}
            before_t2 = _Harness(fixture)
            before_t2.clock_error_after_calls = 4
            t2 = _Harness(fixture)
            t2.persist_t2_error = RuntimeError("t2 uncertainty")
            confirm_t2_harness = _Harness(fixture)
            confirm_t2_harness.confirm_t2_error = RuntimeError("t2 readback uncertainty")
            return [
                ("persist_t1", persist),
                ("confirm_t1", confirm),
                ("http_release", http_release),
                ("claim", claim),
                ("monotonic", monotonic),
                ("invoke", invoke),
                ("invalid_response", invalid_response),
                ("before_t2", before_t2),
                ("persist_t2", t2),
                ("confirm_t2", confirm_t2_harness),
            ]

        for name, harness in cases():
            with self.subTest(name=name):
                result = harness.execute()
                self.assertIs(
                    result.state,
                    ComputerExecutionDirectResultState.OUTCOME_UNKNOWN,
                )
                self.assertEqual(result.operation_id, OPERATION_ID)
                self.assertIsNone(result.provider_response)
                quarantine_index = harness.events.index("physical.quarantine")
                retain_index = harness.events.index("catalog.retain_quarantine")
                abandon_index = harness.events.index("physical.abandon")
                self.assertLess(quarantine_index, retain_index)
                self.assertLess(retain_index, abandon_index)
                self.assertNotIn("handoff.close_pre_t1", harness.events)
                self.assertLessEqual(harness.persist_t2_calls, 1)

    def test_t2_is_irreversibly_attempted_once_and_output_is_never_disclosed_on_failure(
        self,
    ) -> None:
        fixture = _fixture()
        harness = _Harness(fixture)
        harness.persist_t2_error = RuntimeError("rollback was proven but retry is forbidden")

        result = harness.execute()

        self.assertEqual(harness.persist_t2_calls, 1)
        self.assertIs(result.state, ComputerExecutionDirectResultState.OUTCOME_UNKNOWN)
        self.assertIsNone(result.provider_response)
        self.assertNotIn(OUTPUT_MARKER.decode("ascii"), repr(result))
        self.assertNotIn(OUTPUT_MARKER.decode("ascii"), str(result.to_payload()))

    def test_unacknowledged_catalog_fence_retains_gate_custody_without_abandon(self) -> None:
        fixture = _fixture()
        harness = _Harness(fixture)
        harness.handoff.invoke_error = RuntimeError("provider outcome is uncertain")
        harness.catalog.retain_error = RuntimeError("fence acknowledgement lost")

        result = harness.execute()

        self.assertIs(result.state, ComputerExecutionDirectResultState.OUTCOME_UNKNOWN)
        self.assertIn("physical.quarantine", harness.events)
        self.assertIn("catalog.retain_quarantine", harness.events)
        self.assertNotIn("physical.abandon", harness.events)
        self.assertFalse(harness.physical_handoff.closed)
        assert harness.last_service is not None
        retained = harness.last_service._unfenced_custodies
        self.assertEqual(len(retained), 1)
        self.assertIs(retained[0].physical_handoff, harness.physical_handoff)
        self.assertIs(retained[0].handoff, harness.handoff)

        harness.catalog.retain_error = None
        shutdown = harness.last_service.finish_shutdown(timeout_seconds=1.0)

        self.assertIs(
            shutdown.state,
            ComputerExecutionProcessGateShutdownState.COMPLETE,
        )
        self.assertIn("shutdown.physical.abandon", harness.events)
        self.assertLess(
            len(harness.last_service._unfenced_custodies),
            1,
        )

    def test_physical_quarantine_acknowledgement_precedes_catalog_fence(self) -> None:
        fixture = _fixture()
        harness = _Harness(fixture)
        harness.handoff.invoke_error = RuntimeError("provider outcome is uncertain")
        harness.physical_handoff.quarantine_error = RuntimeError(
            "physical quarantine acknowledgement lost"
        )

        result = harness.execute()

        self.assertIs(result.state, ComputerExecutionDirectResultState.OUTCOME_UNKNOWN)
        self.assertNotIn("catalog.retain_quarantine", harness.events)
        assert harness.last_service is not None
        self.assertEqual(len(harness.last_service._unfenced_custodies), 1)

        harness.physical_handoff.quarantine_error = None
        harness.last_service.finish_shutdown(timeout_seconds=1.0)

        quarantine_index = harness.events.index("shutdown.physical.quarantine")
        retain_index = harness.events.index("catalog.retain_quarantine")
        abandon_index = harness.events.index("shutdown.physical.abandon")
        self.assertLess(quarantine_index, retain_index)
        self.assertLess(retain_index, abandon_index)
        self.assertEqual(harness.last_service._unfenced_custodies, [])

    def test_zero_timeout_skips_external_fence_and_remaining_budget_is_forwarded(
        self,
    ) -> None:
        fixture = _fixture()
        harness = _Harness(fixture)
        harness.handoff.invoke_error = RuntimeError("provider outcome is uncertain")
        harness.catalog.retain_error = RuntimeError("fence acknowledgement lost")

        harness.execute()
        assert harness.last_service is not None
        retain_calls_before_zero = harness.events.count("catalog.retain_quarantine")

        harness.last_service.finish_shutdown(timeout_seconds=0.0)

        self.assertEqual(
            harness.events.count("catalog.retain_quarantine"),
            retain_calls_before_zero,
        )
        self.assertEqual(harness.gates.finish_timeouts[-1], 0.0)
        self.assertNotIn("shutdown.physical.abandon", harness.events)

        harness.catalog.retain_error = None
        harness.catalog.retain_delay_seconds = 0.01
        harness.last_service.finish_shutdown(timeout_seconds=0.05)

        self.assertGreaterEqual(harness.gates.finish_timeouts[-1], 0.0)
        self.assertLess(harness.gates.finish_timeouts[-1], 0.05)
        self.assertIn("shutdown.physical.abandon", harness.events)

    def test_second_wrapper_cleanup_discards_a_stale_retained_custody(self) -> None:
        fixture = _fixture()
        harness = _Harness(fixture)
        harness.t1_result = SimpleNamespace(
            state=ComputerExecutionT1PersistenceState.EXPIRED,
            receipt=None,
            idempotency_record=None,
        )
        harness.handoff.close_errors = [RuntimeError("one-shot close failure")]

        result = harness.execute()

        self.assertIs(result.state, ComputerExecutionDirectResultState.UNAVAILABLE)
        self.assertEqual(harness.events.count("handoff.close_pre_t1"), 2)
        self.assertTrue(harness.physical_handoff.closed)
        assert harness.last_service is not None
        self.assertEqual(harness.last_service._unfenced_custodies, [])

    def test_failed_pre_t1_handoff_close_retains_gate_until_shutdown_retry(self) -> None:
        fixture = _fixture()
        harness = _Harness(fixture)
        harness.t1_result = SimpleNamespace(
            state=ComputerExecutionT1PersistenceState.EXPIRED,
            receipt=None,
            idempotency_record=None,
        )
        harness.handoff.close_error = RuntimeError("handoff close not acknowledged")

        result = harness.execute()

        self.assertIs(result.state, ComputerExecutionDirectResultState.UNAVAILABLE)
        self.assertNotIn("physical.close_pre_t1", harness.events)
        self.assertFalse(harness.physical_handoff.closed)
        assert harness.last_service is not None
        self.assertEqual(len(harness.last_service._unfenced_custodies), 1)

        harness.handoff.close_error = None
        harness.last_service.finish_shutdown(timeout_seconds=1.0)

        self.assertIn("shutdown.physical.close_pre_t1", harness.events)
        self.assertTrue(harness.physical_handoff.closed)
        self.assertEqual(harness.last_service._unfenced_custodies, [])

    def test_confirmed_t2_release_failure_is_retryable_without_quarantine(self) -> None:
        fixture = _fixture()
        harness = _Harness(fixture)
        harness.physical_handoff.close_error = RuntimeError("physical release acknowledgement lost")

        result = harness.execute()

        self.assertIs(result.state, ComputerExecutionDirectResultState.UNAVAILABLE)
        self.assertEqual(result.operation_id, OPERATION_ID)
        self.assertIsNone(result.provider_response)
        self.assertNotIn("catalog.retain_quarantine", harness.events)
        assert harness.last_service is not None
        self.assertEqual(len(harness.last_service._unfenced_custodies), 1)

        harness.physical_handoff.close_error = None
        harness.last_service.finish_shutdown(timeout_seconds=0.0)

        self.assertTrue(harness.physical_handoff.closed)
        self.assertEqual(harness.last_service._unfenced_custodies, [])
        self.assertNotIn("catalog.retain_quarantine", harness.events)

    def test_base_exceptions_are_cleaned_up_by_phase_and_propagated(self) -> None:
        fixture = _fixture()

        pre_t1 = _Harness(fixture)
        pre_t1.catalog.prepare_error = KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            pre_t1.execute()
        self.assertIn("physical.close_pre_t1", pre_t1.events)
        self.assertNotIn("catalog.retain_quarantine", pre_t1.events)

        during_t1 = _Harness(fixture)
        during_t1.persist_t1_error = KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            during_t1.execute()
        self.assertEqual(
            [
                event
                for event in during_t1.events
                if event
                in {
                    "physical.quarantine",
                    "catalog.retain_quarantine",
                    "physical.abandon",
                }
            ],
            [
                "physical.quarantine",
                "catalog.retain_quarantine",
                "physical.abandon",
            ],
        )

        provider = _Harness(fixture)
        provider.handoff.invoke_error = SystemExit(7)
        with self.assertRaises(SystemExit):
            provider.execute()
        self.assertIn("catalog.retain_quarantine", provider.events)

        after_t2 = _Harness(fixture)
        after_t2.physical_handoff.close_error = KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            after_t2.execute()
        self.assertIn("persistence.confirm_t2", after_t2.events)
        self.assertNotIn("catalog.retain_quarantine", after_t2.events)


if __name__ == "__main__":
    unittest.main()
