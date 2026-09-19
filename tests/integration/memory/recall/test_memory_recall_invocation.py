from __future__ import annotations

import builtins
import gc
import tempfile
import unittest
import warnings
from pathlib import Path

from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _CertifiedUnpinnedMemoryRecallParticipant,
)
from branespace.app.services.memory.operation_invocations.recall_context import (
    _MemoryRecallContextUnavailable,
)
from branespace.app.services.memory.operation_invocations.recall_execution import (
    _invoke_memory_recall_participant,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.substrate.events.store import read_events_by_type
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OPERATION_EVENT_SOURCE,
    MEMORY_OPERATION_INTENT_PAYLOAD_FIELDS,
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_OUTCOME_PAYLOAD_FIELDS,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_PROVIDER_FAILED_REASON,
    MEMORY_OPERATION_RESPONSE_INVALID_REASON,
    MEMORY_RECALL_SUCCEEDED_REASON,
    parse_memory_operation_intent_payload,
    parse_memory_operation_outcome_payload,
)
from branespace.kernel.domain.memory.memory_operations import (
    MemoryRecallResponse,
)
from branespace.kernel.domain.models.model_embedding_invocations import (
    MODEL_EMBEDDING_COMPLETED_EVENT_TYPE,
    MODEL_EMBEDDING_FAILED_EVENT_TYPE,
    MODEL_EMBEDDING_RESPONSE_INVALID_EVENT_TYPE,
    MODEL_EMBEDDING_STARTED_EVENT_TYPE,
)
from tests.support.memory.operations.recall_invocation import (
    _AWAITABLE_CLOSE_INTERRUPT_SENTINEL,
    _PROVIDER_ERROR_SENTINEL,
    _PROVIDER_INTERRUPT_SENTINEL,
    _RECALLED_SENTINEL,
    _build_fixture,
    _Fixture,
    _memory_events,
    _outcome_payload,
    _provider_call_count,
    _provider_calls,
)

_OPERATION_ID = "9f4602f6-eab2-4886-b416-84cd6aa4aed2"
_PARENT_OPERATION_ID = "218447b1-d832-4ad3-b46e-23b912f44275"
_PROMPT_SENTINEL = "private recall prompt sentinel 4e399"


class MemoryRecallInvocationTests(unittest.TestCase):
    def test_empty_model_free_recall_succeeds_without_a_database_or_embedding_call(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))

            result = _invoke(fixture, mode="empty_success")

            self.assertEqual(result.invocation_state, "succeeded")
            self.assertIs(type(result.response), MemoryRecallResponse)
            assert result.response is not None
            self.assertEqual(result.response.text_items, ())
            self.assertEqual(_provider_calls(fixture), ("empty_success:MemoryRecallRequest",))
            self.assertIsNone(fixture.participant.selection.dependency.query_embedding)
            self.assertEqual(
                _outcome_payload(fixture)["outcome_reason"],
                MEMORY_RECALL_SUCCEEDED_REASON,
            )
            self.assertEqual(_outcome_payload(fixture)["recall_item_count"], 0)

    def test_synchronous_provider_exception_is_sanitized_and_recorded_as_failed(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))

            result = _invoke(fixture, mode="ordinary_exception")

            self.assertEqual(result.invocation_state, "provider_failed")
            self.assertIsNone(result.response)
            self.assertNotIn(_PROVIDER_ERROR_SENTINEL, result.invocation_reason)
            self.assertNotIn(_PROVIDER_ERROR_SENTINEL, repr(result))
            outcome = _outcome_payload(fixture)
            self.assertEqual(outcome["outcome_state"], "failed")
            self.assertEqual(
                outcome["outcome_reason"],
                MEMORY_OPERATION_PROVIDER_FAILED_REASON,
            )
            self.assertEqual(_provider_call_count(fixture), 1)

    def test_malformed_provider_response_is_never_released(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))

            result = _invoke(fixture, mode="malformed_response")

            self.assertEqual(result.invocation_state, "response_invalid")
            self.assertIsNone(result.response)
            outcome = _outcome_payload(fixture)
            self.assertEqual(outcome["outcome_state"], "failed")
            self.assertEqual(
                outcome["outcome_reason"],
                MEMORY_OPERATION_RESPONSE_INVALID_REASON,
            )
            self.assertIsNone(outcome["recall_item_count"])
            self.assertEqual(_provider_call_count(fixture), 1)

    def test_non_empty_recall_requires_one_proven_private_database_read(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))

            result = _invoke(fixture, mode="nonempty_without_database")

            self.assertEqual(result.invocation_state, "response_invalid")
            self.assertIsNone(result.response)
            self.assertNotIn(_RECALLED_SENTINEL, repr(result))
            self.assertNotIn(
                _RECALLED_SENTINEL.encode("utf-8"),
                database_path(fixture.app_home).read_bytes(),
            )
            self.assertEqual(
                _outcome_payload(fixture)["outcome_reason"],
                MEMORY_OPERATION_RESPONSE_INVALID_REASON,
            )

    def test_provider_base_exception_is_reraised_with_an_intent_only_prefix(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))

            with self.assertRaises(BaseException) as raised:
                _invoke(fixture, mode="base_exception")

            self.assertEqual(type(raised.exception).__name__, "FixtureProviderInterrupt")
            self.assertIn(_PROVIDER_INTERRUPT_SENTINEL, str(raised.exception))
            events = _memory_events(fixture)
            self.assertEqual(
                tuple(event.event_type for event in events),
                (MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,),
            )
            self.assertEqual(_provider_call_count(fixture), 1)

    def test_provider_context_retained_past_return_is_revoked(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            try:
                result = _invoke(fixture, mode="retain_context")
                retained = getattr(builtins, fixture.retained_context_key)
                work_called = False

                def work(_database) -> None:
                    nonlocal work_called
                    work_called = True

                with self.assertRaises(Exception) as raised:
                    retained.provider_database.with_transaction(work)

                self.assertEqual(result.invocation_state, "succeeded")
                self.assertFalse(work_called)
                self.assertNotIn(_PROMPT_SENTINEL, str(raised.exception))
                self.assertEqual(_provider_call_count(fixture), 1)
            finally:
                if hasattr(builtins, fixture.retained_context_key):
                    delattr(builtins, fixture.retained_context_key)

    def test_memory_facts_are_ordered_closed_and_never_persist_recall_content(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))

            result = _invoke(fixture, mode="empty_success")

            events = _memory_events(fixture)
            self.assertEqual(
                tuple(event.event_type for event in events),
                (
                    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
                    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
                ),
            )
            self.assertLess(events[0].sequence, events[1].sequence)
            self.assertTrue(all(event.source == MEMORY_OPERATION_EVENT_SOURCE for event in events))
            self.assertEqual(
                frozenset(events[0].payload),
                MEMORY_OPERATION_INTENT_PAYLOAD_FIELDS,
            )
            self.assertEqual(
                frozenset(events[1].payload),
                MEMORY_OPERATION_OUTCOME_PAYLOAD_FIELDS,
            )
            self.assertEqual(
                parse_memory_operation_intent_payload(events[0].payload),
                events[0].payload,
            )
            self.assertEqual(
                parse_memory_operation_outcome_payload(events[1].payload),
                events[1].payload,
            )
            for event in events:
                self.assertFalse(event.payload["payload_persisted"])
                self.assertFalse(event.payload["response_data_persisted"])
                self.assertNotIn(_PROMPT_SENTINEL, repr(dict(event.payload)))
            self.assertNotIn(
                _PROMPT_SENTINEL.encode("utf-8"),
                database_path(fixture.app_home).read_bytes(),
            )
            self.assertNotIn(_PROMPT_SENTINEL, repr(result))

    def test_embed_query_argument_without_a_dependency_is_a_sticky_provider_failure(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))

            result = _invoke(fixture, mode="embed_query_argument")

            _assert_provider_failed(self, fixture, result)
            self.assertEqual(
                _provider_calls(fixture),
                (
                    "embed_query_argument:MemoryRecallRequest",
                    "embed_query_argument:caught",
                ),
            )
            self.assertEqual(_embedding_events(fixture), ())

    def test_embed_query_without_a_dependency_is_a_sticky_provider_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))

            result = _invoke(fixture, mode="embed_query_without_dependency")

            _assert_provider_failed(self, fixture, result)
            self.assertEqual(
                _provider_calls(fixture),
                (
                    "embed_query_without_dependency:MemoryRecallRequest",
                    "embed_query_without_dependency:caught",
                ),
            )
            self.assertEqual(_embedding_events(fixture), ())

    def test_caught_nested_database_transaction_remains_a_sticky_provider_failure(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))

            result = _invoke(fixture, mode="nested_database_transaction")

            _assert_provider_failed(self, fixture, result)
            self.assertEqual(
                _provider_calls(fixture),
                (
                    "nested_database_transaction:MemoryRecallRequest",
                    "nested_database_transaction:inner_caught",
                    "nested_database_transaction:outer_caught",
                ),
            )
            self.assertEqual(_embedding_events(fixture), ())

    def test_awaitable_result_is_closed_only_after_context_revocation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))

            result = _invoke(fixture, mode="awaitable_result")

            _assert_provider_failed(self, fixture, result)
            self.assertEqual(
                _provider_calls(fixture),
                (
                    "awaitable_result:MemoryRecallRequest",
                    "awaitable_result:closed_after_revocation",
                ),
            )
            self.assertEqual(_embedding_events(fixture), ())

    def test_awaitable_close_base_exception_is_reraised_with_intent_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            close_error_key = fixture.retained_context_key + "_close_error"
            try:
                with self.assertRaises(BaseException) as raised:
                    _invoke(fixture, mode="awaitable_close_base_exception")

                retained = getattr(builtins, fixture.retained_context_key)
                close_error = getattr(builtins, close_error_key)
                self.assertIs(raised.exception, close_error)
                self.assertEqual(
                    type(raised.exception).__name__,
                    "FixtureAwaitableCloseInterrupt",
                )
                self.assertIn(
                    _AWAITABLE_CLOSE_INTERRUPT_SENTINEL,
                    str(raised.exception),
                )
                self.assertEqual(
                    _provider_calls(fixture),
                    (
                        "awaitable_close_base_exception:MemoryRecallRequest",
                        "awaitable_close_base_exception:closed_after_revocation",
                    ),
                )
                events = _memory_events(fixture)
                self.assertEqual(
                    tuple(event.event_type for event in events),
                    (MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,),
                )

                work_called = False

                def work(_database) -> None:
                    nonlocal work_called
                    work_called = True

                with self.assertRaises(_MemoryRecallContextUnavailable):
                    retained.provider_database.with_transaction(work)
                with self.assertRaises(_MemoryRecallContextUnavailable):
                    retained.embed_query()
                self.assertFalse(work_called)
                self.assertEqual(_embedding_events(fixture), ())
                self.assertNotIn(
                    _AWAITABLE_CLOSE_INTERRUPT_SENTINEL.encode("utf-8"),
                    database_path(fixture.app_home).read_bytes(),
                )
            finally:
                for key in (fixture.retained_context_key, close_error_key):
                    if hasattr(builtins, key):
                        delattr(builtins, key)

    def test_caught_async_database_callback_is_closed_and_sticky_provider_failed(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))

            with warnings.catch_warnings(record=True) as caught_warnings:
                warnings.simplefilter("always", RuntimeWarning)
                result = _invoke(fixture, mode="async_database_callback")
                gc.collect()

            _assert_provider_failed(self, fixture, result)
            self.assertEqual(
                _provider_calls(fixture),
                (
                    "async_database_callback:MemoryRecallRequest",
                    "async_database_callback:caught",
                ),
            )
            self.assertEqual(_embedding_events(fixture), ())
            self.assertEqual(
                tuple(
                    warning
                    for warning in caught_warnings
                    if issubclass(warning.category, RuntimeWarning)
                    and "never awaited" in str(warning.message)
                ),
                (),
            )


def _invoke(fixture: _Fixture, *, mode: str):
    fixture.mode_path.write_text(mode + "\n", encoding="utf-8")
    return _invoke_memory_recall_participant(
        app_home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        mounted_runtime=fixture.mounted_runtime,
        participant=_CertifiedUnpinnedMemoryRecallParticipant(
            participant=fixture.participant,
            operation_nonce=_OPERATION_ID,
        ),
        text_inputs=(_PROMPT_SENTINEL,),
        operation_id=_OPERATION_ID,
        parent_operation_id=_PARENT_OPERATION_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        vault=None,
        revalidate_outer_flow=lambda: None,
    )


def _embedding_events(fixture: _Fixture):
    return read_events_by_type(
        database_path(fixture.app_home),
        event_types=(
            MODEL_EMBEDDING_STARTED_EVENT_TYPE,
            MODEL_EMBEDDING_COMPLETED_EVENT_TYPE,
            MODEL_EMBEDDING_FAILED_EVENT_TYPE,
            MODEL_EMBEDDING_RESPONSE_INVALID_EVENT_TYPE,
        ),
    )


def _assert_provider_failed(test: unittest.TestCase, fixture: _Fixture, result) -> None:
    test.assertEqual(result.invocation_state, "provider_failed")
    test.assertIsNone(result.response)
    outcome = _outcome_payload(fixture)
    test.assertEqual(outcome["outcome_state"], "failed")
    test.assertEqual(outcome["outcome_reason"], MEMORY_OPERATION_PROVIDER_FAILED_REASON)
    test.assertIsNone(outcome["recall_item_count"])


if __name__ == "__main__":
    unittest.main()
