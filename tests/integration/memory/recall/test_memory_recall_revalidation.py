from __future__ import annotations

import asyncio
import gc
import tempfile
import unittest
import warnings
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

import branespace.app.services.memory.operation_databases.database_facets as recall_database_facets
import branespace.app.services.memory.operation_invocations.recall_execution as recall_execution
import branespace.app.services.memory.operation_invocations.recall_outcomes as recall_outcomes
from branespace.app.services.memory.operation_authority.authority_commands import (
    revoke_memory_recall_authority,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _CertifiedUnpinnedMemoryRecallParticipant,
)
from branespace.app.services.memory.operation_invocations.recall_execution import (
    _invoke_memory_recall_participant,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_REVALIDATION_UNAVAILABLE_REASON,
    MEMORY_RECALL_REVEAL_DENIED_REASON,
)
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from tests.support.memory.operations.recall_invocation import (
    _build_fixture,
    _memory_events,
    _outcome_payload,
    _provider_call_count,
)

_PROMPT_SENTINEL = "private recall revalidation prompt 197c9"


class _OuterFlowInterrupt(BaseException):
    pass


class MemoryRecallRevalidationTests(unittest.TestCase):
    def test_initial_outer_authority_denial_prevents_intent_and_provider_attempt(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            revalidate = Mock(return_value="authority_denied")

            result = _invoke(fixture, revalidate_outer_flow=revalidate)

            self.assertEqual(result.invocation_state, "authority_denied")
            self.assertIsNone(result.response)
            revalidate.assert_called_once_with()
            self.assertEqual(_provider_call_count(fixture), 0)
            self.assertEqual(_memory_events(fixture), ())

    def test_initial_outer_unavailability_or_exception_prevents_any_attempt(self) -> None:
        cases = (
            ("unavailable", Mock(return_value="unavailable")),
            ("exception", Mock(side_effect=RuntimeError("private outer detail"))),
        )
        for label, revalidate in cases:
            with self.subTest(case=label), tempfile.TemporaryDirectory() as tmpdir:
                fixture = _build_fixture(Path(tmpdir))

                result = _invoke(fixture, revalidate_outer_flow=revalidate)

                self.assertEqual(result.invocation_state, "unavailable")
                self.assertIsNone(result.response)
                revalidate.assert_called_once_with()
                self.assertEqual(_provider_call_count(fixture), 0)
                self.assertEqual(_memory_events(fixture), ())

    def test_async_outer_revalidation_is_closed_without_warning_or_attempt(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))

            async def revalidate() -> None:
                return None

            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always", RuntimeWarning)
                result = _invoke(fixture, revalidate_outer_flow=revalidate)
                gc.collect()

            self.assertEqual(result.invocation_state, "unavailable")
            self.assertIsNone(result.response)
            self.assertEqual(_provider_call_count(fixture), 0)
            self.assertEqual(_memory_events(fixture), ())
            self.assertFalse(
                any("was never awaited" in str(item.message) for item in caught),
                tuple(str(item.message) for item in caught),
            )

    def test_final_outer_authority_denial_records_reveal_denied_without_response(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            revalidate = Mock(side_effect=(None, None, "authority_denied"))

            result = _invoke(fixture, revalidate_outer_flow=revalidate)

            self.assertEqual(result.invocation_state, "reveal_denied")
            self.assertIsNone(result.response)
            self.assertEqual(revalidate.call_count, 3)
            self.assertEqual(_provider_call_count(fixture), 1)
            self.assertEqual(
                _outcome_payload(fixture)["outcome_reason"],
                MEMORY_RECALL_REVEAL_DENIED_REASON,
            )

    def test_exact_memory_grant_revoked_at_final_reveal_denies_response(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            revalidation_count = 0

            def revalidate() -> None:
                nonlocal revalidation_count
                revalidation_count += 1
                if revalidation_count == 3:
                    revoke_memory_recall_authority(
                        storage_provider=fixture.mounted_runtime.loading_result._publication_metadata.storage_provider,
                        home=fixture.app_home,
                        caller_plugin_id=fixture.participant.binding.caller_plugin_id,
                        selection=fixture.participant.selection,
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        plugin_source_roots=(fixture.source_root,),
                    )

            result = _invoke(fixture, revalidate_outer_flow=revalidate)

            self.assertEqual(result.invocation_state, "reveal_denied")
            self.assertIsNone(result.response)
            self.assertEqual(revalidation_count, 3)
            self.assertEqual(_provider_call_count(fixture), 1)
            self.assertEqual(
                _outcome_payload(fixture)["outcome_reason"],
                MEMORY_RECALL_REVEAL_DENIED_REASON,
            )

    def test_final_outer_unavailability_records_revalidation_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            revalidate = Mock(side_effect=(None, None, "unavailable"))

            result = _invoke(fixture, revalidate_outer_flow=revalidate)

            self.assertEqual(result.invocation_state, "unavailable")
            self.assertIsNone(result.response)
            self.assertEqual(revalidate.call_count, 3)
            self.assertEqual(_provider_call_count(fixture), 1)
            self.assertEqual(
                _outcome_payload(fixture)["outcome_reason"],
                MEMORY_OPERATION_REVALIDATION_UNAVAILABLE_REASON,
            )

    def test_runtime_stopped_during_final_revalidation_withholds_response(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            revalidation_count = 0

            def revalidate() -> None:
                nonlocal revalidation_count
                revalidation_count += 1
                if revalidation_count == 3:
                    asyncio.run(fixture.mounted_runtime.stop())

            result = _invoke(fixture, revalidate_outer_flow=revalidate)

            self.assertEqual(result.invocation_state, "unavailable")
            self.assertIsNone(result.response)
            self.assertEqual(revalidation_count, 3)
            self.assertEqual(_provider_call_count(fixture), 1)
            self.assertEqual(
                _outcome_payload(fixture)["outcome_reason"],
                MEMORY_OPERATION_REVALIDATION_UNAVAILABLE_REASON,
            )

    def test_uncertain_intent_fact_prevents_provider_and_is_not_retried(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            with patch.object(
                recall_execution,
                "_record_memory_operation_intent",
                side_effect=TransactionOutcomeUnknownError("injected uncertainty"),
            ) as record_intent:
                result = _invoke(fixture, revalidate_outer_flow=lambda: None)

            self.assertEqual(result.invocation_state, "outcome_unknown")
            self.assertIsNone(result.response)
            record_intent.assert_called_once()
            self.assertEqual(_provider_call_count(fixture), 0)
            self.assertEqual(_memory_events(fixture), ())

    def test_uncertain_success_fact_suppresses_provider_response_without_retry(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            with patch.object(
                recall_outcomes,
                "_record_memory_operation_outcome",
                side_effect=TransactionOutcomeUnknownError("injected uncertainty"),
            ) as record_outcome:
                result = _invoke(fixture, revalidate_outer_flow=lambda: None)

            self.assertEqual(result.invocation_state, "outcome_unknown")
            self.assertIsNone(result.response)
            record_outcome.assert_called_once()
            self.assertEqual(_provider_call_count(fixture), 1)
            self.assertEqual(
                tuple(event.event_type for event in _memory_events(fixture)),
                (MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,),
            )

    def test_outer_base_exception_after_intent_interrupts_and_is_reraised(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            interrupt = _OuterFlowInterrupt("private outer interruption")
            revalidate = Mock(side_effect=(None, interrupt))
            with (
                patch.object(
                    recall_execution,
                    "_interrupt_no_raise",
                    wraps=recall_execution._interrupt_no_raise,
                ) as interrupt_operation,
                self.assertRaises(_OuterFlowInterrupt) as raised,
            ):
                _invoke(fixture, revalidate_outer_flow=revalidate)

            self.assertIs(raised.exception, interrupt)
            self.assertEqual(revalidate.call_count, 2)
            interrupt_operation.assert_called_once()
            self.assertEqual(_provider_call_count(fixture), 0)
            self.assertEqual(
                tuple(event.event_type for event in _memory_events(fixture)),
                (MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,),
            )

    def test_database_freeze_base_exception_after_gate_denial_is_reraised(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            interrupt = _OuterFlowInterrupt("private database interruption")
            revalidate = Mock(side_effect=(None, "authority_denied"))
            with (
                patch.object(
                    recall_database_facets._MemoryOperationDatabaseFacetOperation,
                    "freeze_and_revoke",
                    side_effect=interrupt,
                ),
                self.assertRaises(_OuterFlowInterrupt) as raised,
            ):
                _invoke(fixture, revalidate_outer_flow=revalidate)

            self.assertIs(raised.exception, interrupt)
            self.assertEqual(revalidate.call_count, 2)
            self.assertEqual(_provider_call_count(fixture), 0)
            self.assertEqual(
                tuple(event.event_type for event in _memory_events(fixture)),
                (MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,),
            )


def _invoke(fixture, *, revalidate_outer_flow):
    fixture.mode_path.write_text("empty_success\n", encoding="utf-8")
    operation_id = str(uuid4())
    return _invoke_memory_recall_participant(
        app_home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        mounted_runtime=fixture.mounted_runtime,
        participant=_CertifiedUnpinnedMemoryRecallParticipant(
            participant=fixture.participant,
            operation_nonce=operation_id,
        ),
        text_inputs=(_PROMPT_SENTINEL,),
        operation_id=operation_id,
        parent_operation_id=str(uuid4()),
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        vault=None,
        revalidate_outer_flow=revalidate_outer_flow,
    )


if __name__ == "__main__":
    unittest.main()
