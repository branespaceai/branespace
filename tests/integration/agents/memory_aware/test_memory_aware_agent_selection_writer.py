from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
import uuid
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.agents.runs.core.lifecycle import (
    AgentRunLifecycle,
    initialize_memory_aware_agent_run_lifecycle,
)
from branespace.app.services.agents.runs.memory_aware import (
    selection as memory_aware_selection,
)
from branespace.app.services.agents.runs.memory_aware.context import (
    _AgentRunMemorySelectionEvidence,
    _AgentRunMemorySelectionSlotEvidence,
)
from branespace.app.services.agents.runs.memory_aware.selection import (
    _AgentRunMemorySelectionWriteResult,
    _write_agent_run_memory_selection,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database import manager as sqlite_manager
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.memory_aware.memory_aware_authority import (
    AgentRunMemoryAwareAuthorityScope,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_bindings import (
    AgentRunMemoryAwareBinding,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_primitives import (
    AGENT_RUN_MEMORY_SELECTION_RECORDED_EVENT_TYPE,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.runs.agent_run_primitives import AGENT_RUN_EVENT_SOURCE
from branespace.kernel.domain.memory.memory_operation_authority import (
    MemoryRecallAuthorityScope,
    MemoryRecallBinding,
)
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OPERATION_EVENT_SOURCE,
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
    MEMORY_RECALL_SUCCEEDED_REASON,
    memory_operation_intent_payload,
    memory_operation_outcome_payload,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionOutcomeUnknownError,
    TransactionRollbackOutcomeUnknownError,
)
from branespace.kernel.services.agent_runs import (
    AgentRunFactValidationResult,
    AgentRunLifecycleIdentity,
    agent_run_memory_selection_prefix_matches,
    validate_agent_run_running_prefix,
)
from tests.integration.substrate.persistence import test_conversation_storage as native
from tests.support.agents.runs.bindings import _profile

_CALLER_PLUGIN_ID = "ai.example.caller"
_PRIVATE_SENTINELS = (
    "private prompt sentinel selection-writer",
    "private-memory-row-selection-writer",
    "provider-body-selection-writer",
    "Traceback: private selection failure",
)


class MemoryAwareAgentSelectionWriterTests(unittest.TestCase):
    def test_confirmed_write_is_exact_metadata_only_and_validated_three_times(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _Fixture.create(Path(tmpdir), recall_required=())
            transaction_states: list[bool] = []
            original = memory_aware_selection.validate_agent_run_running_prefix

            def observed_validation(**kwargs):
                runtime = kwargs["runtime"]
                transaction_states.append(runtime._connection.in_transaction)
                return original(**kwargs)

            with patch.object(
                memory_aware_selection,
                "validate_agent_run_running_prefix",
                new=observed_validation,
            ):
                result = fixture.write(_evidence(recall_attempted=False))

            self.assertEqual(result.state, "confirmed")
            self.assertIsInstance(result.selection_event, Event)
            self.assertEqual(transaction_states, [True, True, True])
            selection_events = fixture.selection_events()
            self.assertEqual(selection_events, (result.selection_event,))
            selection = selection_events[0]
            self.assertEqual(selection.event_type, AGENT_RUN_MEMORY_SELECTION_RECORDED_EVENT_TYPE)
            self.assertEqual(selection.source, AGENT_RUN_EVENT_SOURCE)
            self.assertEqual(
                selection.actor_id,
                fixture.binding.payload["agent_provider"]["provider_plugin_id"],
            )
            self.assertFalse(selection.payload["payload_persisted"])
            self.assertFalse(selection.payload["response_data_persisted"])
            self.assertEqual(selection.payload["memory_recall_slots"], ())
            self.assertNotIn("prompt", selection.payload)
            self.assertNotIn("input", selection.payload)
            self.assertNotIn("output", selection.payload)
            facts = fixture.facts()
            self.assertTrue(
                agent_run_memory_selection_prefix_matches(
                    facts,
                    identity=fixture.identity,
                    expected_selection_event=selection,
                )
            )
            database_bytes = database_path(fixture.app_home).read_bytes()
            for sentinel in _PRIVATE_SENTINELS:
                self.assertNotIn(sentinel.encode(), database_bytes)

    def test_contributed_valid_empty_and_optional_failed_slots_are_canonical(self) -> None:
        cases = (
            ("contributed", 2, 1),
            ("valid_empty", 0, 0),
        )
        for first_state, recalled_count, selected_count in cases:
            with self.subTest(first_state=first_state), tempfile.TemporaryDirectory() as tmpdir:
                fixture = _Fixture.create(Path(tmpdir), recall_required=(True, False))
                fixture.append_successful_recall(0, item_count=recalled_count)
                evidence = _evidence(
                    recall_attempted=True,
                    slots=(
                        fixture.slot_evidence(
                            0,
                            first_state,
                            recalled=recalled_count,
                            selected=selected_count,
                        ),
                        fixture.slot_evidence(1, "optional_failed"),
                    ),
                    selected_base_count=1,
                )

                result = fixture.write(evidence)

                self.assertEqual(result.state, "confirmed")
                assert result.selection_event is not None
                slots = result.selection_event.payload["memory_recall_slots"]
                self.assertEqual(
                    tuple(slot["slot_state"] for slot in slots), (first_state, "optional_failed")
                )
                self.assertEqual(len(fixture.facts().memory_recall_events), 2)

    def test_duplicate_write_is_known_unavailable_and_never_duplicates_selection(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _Fixture.create(Path(tmpdir), recall_required=())
            evidence = _evidence(recall_attempted=True)

            first = fixture.write(evidence)
            second = fixture.write(evidence)

            self.assertEqual(first.state, "confirmed")
            self.assertEqual(second.state, "unavailable")
            self.assertIsNone(second.selection_event)
            self.assertEqual(len(fixture.selection_events()), 1)

    def test_malformed_evidence_and_foreign_lifecycle_append_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _Fixture.create(Path(tmpdir), recall_required=())
            malformed = replace(
                _evidence(recall_attempted=False),
                selected_reference_count=2,
            )
            foreign_lifecycle = replace(fixture.lifecycle, move_id=str(uuid.uuid4()))

            malformed_result = fixture.write(malformed)
            foreign_result = _write_agent_run_memory_selection(
                storage_provider=SQLiteConversationStorageProvider(database_path(fixture.app_home)),
                app_home=fixture.app_home,
                lifecycle=foreign_lifecycle,
                agent_run_invocation_id=fixture.invocation_id,
                binding=fixture.binding,
                authority_scope=fixture.authority,
                evidence=_evidence(recall_attempted=False),
            )

            self.assertEqual(malformed_result.state, "unavailable")
            self.assertEqual(foreign_result.state, "unavailable")
            self.assertEqual(fixture.selection_events(), ())

    def test_failed_in_transaction_revalidation_rolls_back_as_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _Fixture.create(Path(tmpdir), recall_required=())
            original = memory_aware_selection.validate_agent_run_running_prefix
            calls = 0

            def fail_after_append(**kwargs):
                nonlocal calls
                calls += 1
                if calls == 2:
                    return AgentRunFactValidationResult(
                        validation_state="unavailable",
                        reason_code="agent_run_facts_unavailable",
                        errors=(),
                    )
                return original(**kwargs)

            with patch.object(
                memory_aware_selection,
                "validate_agent_run_running_prefix",
                new=fail_after_append,
            ):
                result = fixture.write(_evidence(recall_attempted=False))

            self.assertEqual(result.state, "unavailable")
            self.assertEqual(calls, 2)
            self.assertEqual(fixture.selection_events(), ())

    def test_unprovable_rollback_is_outcome_unknown_even_when_event_is_absent(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _Fixture.create(Path(tmpdir), recall_required=())
            original = memory_aware_selection.validate_agent_run_running_prefix
            calls = 0

            def fail_after_append(**kwargs):
                nonlocal calls
                calls += 1
                if calls == 2:
                    return AgentRunFactValidationResult(
                        validation_state="unavailable",
                        reason_code="agent_run_facts_unavailable",
                        errors=(),
                    )
                return original(**kwargs)

            with (
                patch.object(
                    memory_aware_selection,
                    "validate_agent_run_running_prefix",
                    new=fail_after_append,
                ),
                patch.object(
                    SQLiteUnitOfWork,
                    "require_rolled_back",
                    side_effect=RuntimeError(_PRIVATE_SENTINELS[3]),
                ),
            ):
                result = fixture.write(_evidence(recall_attempted=False))

            self.assertEqual(result.state, "outcome_unknown")
            self.assertEqual(fixture.selection_events(), ())

    def test_preappend_failure_stays_unavailable_without_rollback_proof(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _Fixture.create(Path(tmpdir), recall_required=())
            append = SQLiteEventStore.append

            with (
                patch.object(
                    memory_aware_selection,
                    "validate_agent_run_running_prefix",
                    return_value=AgentRunFactValidationResult(
                        validation_state="unavailable",
                        reason_code="agent_run_facts_unavailable",
                        errors=(),
                    ),
                ),
                patch.object(
                    SQLiteUnitOfWork,
                    "require_rolled_back",
                    side_effect=RuntimeError(_PRIVATE_SENTINELS[3]),
                ) as rollback_proof,
                patch.object(SQLiteEventStore, "append", wraps=append) as event_append,
            ):
                result = fixture.write(_evidence(recall_attempted=False))

            self.assertEqual(result.state, "unavailable")
            self.assertEqual(rollback_proof.call_count, 0)
            self.assertEqual(event_append.call_count, 0)
            self.assertEqual(fixture.selection_events(), ())

    def test_body_transaction_unknown_with_confirmed_rollback_is_unavailable(self) -> None:
        for error_type in (
            TransactionOutcomeUnknownError,
            TransactionCommitOutcomeUnknownError,
            TransactionRollbackOutcomeUnknownError,
        ):
            with (
                self.subTest(error_type=error_type.__name__),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                fixture = _Fixture.create(Path(tmpdir), recall_required=())
                original = memory_aware_selection.validate_agent_run_running_prefix
                calls = 0

                def fail_after_append(
                    *,
                    error_type=error_type,
                    original=original,
                    **kwargs,
                ):
                    nonlocal calls
                    calls += 1
                    if calls == 2:
                        raise error_type(_PRIVATE_SENTINELS[3])
                    return original(**kwargs)

                with patch.object(
                    memory_aware_selection,
                    "validate_agent_run_running_prefix",
                    new=fail_after_append,
                ):
                    result = fixture.write(_evidence(recall_attempted=False))

                self.assertEqual(result.state, "unavailable")
                self.assertEqual(fixture.selection_events(), ())

    def test_body_transaction_unknown_does_not_resurrect_buried_fatal(self) -> None:
        for error_type in (
            TransactionOutcomeUnknownError,
            TransactionCommitOutcomeUnknownError,
            TransactionRollbackOutcomeUnknownError,
        ):
            with (
                self.subTest(error_type=error_type.__name__),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                fixture = _Fixture.create(Path(tmpdir), recall_required=())
                buried_fatal = BaseException(_PRIVATE_SENTINELS[3])
                intermediate = RuntimeError("ordinary intermediate failure")
                intermediate.__cause__ = buried_fatal
                body_unknown = error_type("ordinary body uncertainty")
                body_unknown.__cause__ = intermediate

                with (
                    patch.object(
                        SQLiteEventStore,
                        "append",
                        side_effect=body_unknown,
                    ),
                    patch.object(
                        SQLiteUnitOfWork,
                        "require_rolled_back",
                        side_effect=RuntimeError("rollback proof unavailable"),
                    ),
                ):
                    result = fixture.write(_evidence(recall_attempted=False))

                self.assertEqual(result.state, "outcome_unknown")
                self.assertEqual(fixture.selection_events(), ())

    def test_lost_or_mismatched_post_commit_readback_is_outcome_unknown(self) -> None:
        for mode in ("lost", "mismatched"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmpdir:
                fixture = _Fixture.create(Path(tmpdir), recall_required=())
                original = memory_aware_selection.validate_agent_run_running_prefix
                calls = 0

                def lose_confirmation(
                    *,
                    mode=mode,
                    original=original,
                    **kwargs,
                ):
                    nonlocal calls
                    calls += 1
                    facts = original(**kwargs)
                    if calls != 3:
                        return facts
                    if mode == "lost":
                        return AgentRunFactValidationResult(
                            validation_state="unavailable",
                            reason_code="agent_run_facts_unavailable",
                            errors=(),
                        )
                    return replace(facts, memory_selection_event=None)

                with patch.object(
                    memory_aware_selection,
                    "validate_agent_run_running_prefix",
                    new=lose_confirmation,
                ):
                    result = fixture.write(_evidence(recall_attempted=False))

                self.assertEqual(result.state, "outcome_unknown")
                self.assertIsNone(result.selection_event)
                self.assertEqual(calls, 3)
                self.assertEqual(len(fixture.selection_events()), 1)

    def test_preappend_transaction_uncertainty_is_unavailable_and_never_retried(self) -> None:
        for error_type in (
            TransactionCommitOutcomeUnknownError,
            TransactionRollbackOutcomeUnknownError,
        ):
            with (
                self.subTest(error_type=error_type.__name__),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                fixture = _Fixture.create(Path(tmpdir), recall_required=())
                private_detail = f"{_PRIVATE_SENTINELS[3]} {tmpdir}"
                with patch.object(
                    SQLiteUnitOfWork,
                    "transaction",
                    side_effect=error_type(private_detail),
                ) as transaction:
                    result = fixture.write(_evidence(recall_attempted=False))

                self.assertEqual(result.state, "unavailable")
                self.assertIsNone(result.selection_event)
                self.assertEqual(transaction.call_count, 1)
                self.assertNotIn(private_detail, repr(result))

    def test_pretransaction_failure_is_known_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _Fixture.create(Path(tmpdir), recall_required=())
            with patch.object(
                SQLiteUnitOfWork,
                "transaction",
                side_effect=RuntimeError(_PRIVATE_SENTINELS[3]),
            ):
                result = fixture.write(_evidence(recall_attempted=False))

            self.assertEqual(result.state, "unavailable")
            self.assertEqual(fixture.selection_events(), ())

    def test_base_exception_identity_survives_rollback_after_append(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _Fixture.create(Path(tmpdir), recall_required=())
            original = memory_aware_selection.validate_agent_run_running_prefix
            fatal = BaseException(_PRIVATE_SENTINELS[3])
            calls = 0

            def interrupt_after_append(**kwargs):
                nonlocal calls
                calls += 1
                if calls == 2:
                    raise fatal
                return original(**kwargs)

            caught: BaseException | None = None
            try:
                with patch.object(
                    memory_aware_selection,
                    "validate_agent_run_running_prefix",
                    new=interrupt_after_append,
                ):
                    fixture.write(_evidence(recall_attempted=False))
            except BaseException as exc:
                caught = exc

            self.assertIs(caught, fatal)
            self.assertEqual(fixture.selection_events(), ())

    def test_commit_time_base_exception_identity_survives_unknown_commit_wrapper(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _Fixture.create(Path(tmpdir), recall_required=())
            fatal = BaseException(_PRIVATE_SENTINELS[3])
            fatal.__context__ = BaseException("decoy fatal context")
            original_connect = sqlite_manager.connect_existing_database

            def connect_with_fatal_commit(path):
                return _faulted_connection(original_connect, path, fatal, mode="commit_after")

            caught: BaseException | None = None
            try:
                with patch.object(
                    sqlite_manager,
                    "connect_existing_database",
                    new=connect_with_fatal_commit,
                ):
                    fixture.write(_evidence(recall_attempted=False))
            except BaseException as exc:
                caught = exc

            self.assertIs(caught, fatal)
            self.assertEqual(len(fixture.selection_events()), 1)

    def test_recovered_commit_fatal_survives_connection_close_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _Fixture.create(Path(tmpdir), recall_required=())
            fatal = BaseException(_PRIVATE_SENTINELS[3])
            original_connect = sqlite_manager.connect_existing_database

            def connect_with_fatal_commit_and_failed_close(path):
                return _faulted_connection(
                    original_connect,
                    path,
                    fatal,
                    mode="commit_after",
                    close_error=RuntimeError("connection close failure"),
                )

            caught: BaseException | None = None
            try:
                with patch.object(
                    sqlite_manager,
                    "connect_existing_database",
                    new=connect_with_fatal_commit_and_failed_close,
                ):
                    fixture.write(_evidence(recall_attempted=False))
            except BaseException as exc:
                caught = exc

            self.assertIs(caught, fatal)
            self.assertEqual(len(fixture.selection_events()), 1)

    def test_recovered_rollback_fatal_survives_connection_close_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _Fixture.create(Path(tmpdir), recall_required=())
            fatal = BaseException(_PRIVATE_SENTINELS[3])
            original_connect = sqlite_manager.connect_existing_database
            original_validate = memory_aware_selection.validate_agent_run_running_prefix
            calls = 0

            def connect_with_fatal_rollback_and_failed_close(path):
                return _faulted_connection(
                    original_connect,
                    path,
                    fatal,
                    mode="rollback",
                    close_error=RuntimeError("connection close failure"),
                )

            def fail_after_append(**kwargs):
                nonlocal calls
                calls += 1
                if calls == 2:
                    return AgentRunFactValidationResult(
                        validation_state="unavailable",
                        reason_code="agent_run_facts_unavailable",
                        errors=(),
                    )
                return original_validate(**kwargs)

            caught: BaseException | None = None
            try:
                with (
                    patch.object(
                        sqlite_manager,
                        "connect_existing_database",
                        new=connect_with_fatal_rollback_and_failed_close,
                    ),
                    patch.object(
                        memory_aware_selection,
                        "validate_agent_run_running_prefix",
                        new=fail_after_append,
                    ),
                ):
                    fixture.write(_evidence(recall_attempted=False))
            except BaseException as exc:
                caught = exc

            self.assertIs(caught, fatal)
            self.assertEqual(fixture.selection_events(), ())

    def test_commit_time_base_exception_survives_failed_compensating_rollback(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _Fixture.create(Path(tmpdir), recall_required=())
            fatal = BaseException(_PRIVATE_SENTINELS[3])
            original_connect = sqlite_manager.connect_existing_database

            def connect_with_fatal_commit_and_failed_rollback(path):
                return _faulted_connection(original_connect, path, fatal, mode="commit_before")

            caught: BaseException | None = None
            try:
                with patch.object(
                    sqlite_manager,
                    "connect_existing_database",
                    new=connect_with_fatal_commit_and_failed_rollback,
                ):
                    fixture.write(_evidence(recall_attempted=False))
            except BaseException as exc:
                caught = exc

            self.assertIs(caught, fatal)
            self.assertEqual(fixture.selection_events(), ())

    def test_private_result_shape_is_closed(self) -> None:
        self.assertEqual(memory_aware_selection.__all__, ())
        with self.assertRaises(ValueError):
            _AgentRunMemorySelectionWriteResult(state="confirmed", selection_event=None)
        with self.assertRaises(ValueError):
            _AgentRunMemorySelectionWriteResult(state="unsupported", selection_event=None)


class _FaultedConnection(sqlite3.Connection):
    mode = None
    fatal = None
    close_error = None
    writer_started = False

    def execute(self, statement, parameters=()):
        operation = statement.strip().upper()
        if operation == "BEGIN IMMEDIATE":
            self.writer_started = True
        if operation == "COMMIT" and self.mode == "commit_before":
            raise self.fatal
        if operation == "ROLLBACK" and self.writer_started:
            if self.mode == "commit_before":
                raise RuntimeError("compensating rollback failure")
            if self.mode == "rollback":
                raise self.fatal
        result = super().execute(statement, parameters)
        if operation == "COMMIT" and self.mode == "commit_after":
            raise self.fatal
        return result

    def close(self):
        super().close()
        if self.close_error is not None:
            raise self.close_error


def _faulted_connection(opener, path, fatal, *, mode, close_error=None):
    # Keep the real native connection contract while injecting acknowledgement
    # faults at the adapter's transaction boundary, after its opening snapshot.
    connect = sqlite3.connect
    with patch.object(
        sqlite3,
        "connect",
        side_effect=lambda *args, **kwargs: connect(*args, **kwargs, factory=_FaultedConnection),
    ):
        connection = opener(path)
    connection.mode, connection.fatal, connection.close_error = mode, fatal, close_error
    return connection


class _Fixture:
    def __init__(
        self,
        *,
        app_home: Path,
        invocation_id: str,
        lifecycle: AgentRunLifecycle,
        binding: AgentRunMemoryAwareBinding,
        authority: AgentRunMemoryAwareAuthorityScope,
    ) -> None:
        self.app_home = app_home
        self.invocation_id = invocation_id
        self.lifecycle = lifecycle
        self.binding = binding
        self.authority = authority

    @classmethod
    def create(cls, root: Path, *, recall_required: tuple[bool, ...]) -> _Fixture:
        app_home = ensure_home(root / ".branespace")
        initialize_selected_core(app_home)
        binding, authority = _profile(recall_required=recall_required)
        invocation_id = str(uuid.uuid4())
        initialized = initialize_memory_aware_agent_run_lifecycle(
            storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            app_home=app_home,
            agent_run_invocation_id=invocation_id,
            initiator=AgentRunInitiator.for_plugin(_CALLER_PLUGIN_ID),
            binding=binding,
            authority_scope=authority,
        )
        if initialized.state != "initialized" or initialized.lifecycle is None:
            raise AssertionError(initialized)
        return cls(
            app_home=app_home,
            invocation_id=invocation_id,
            lifecycle=initialized.lifecycle,
            binding=binding,
            authority=authority,
        )

    @property
    def identity(self) -> AgentRunLifecycleIdentity:
        return AgentRunLifecycleIdentity(
            agent_run_invocation_id=self.invocation_id,
            job_id=self.lifecycle.job_id,
            run_id=self.lifecycle.run_id,
            move_id=self.lifecycle.move_id,
        )

    def write(
        self,
        evidence: _AgentRunMemorySelectionEvidence,
    ) -> _AgentRunMemorySelectionWriteResult:
        return _write_agent_run_memory_selection(
            storage_provider=SQLiteConversationStorageProvider(database_path(self.app_home)),
            app_home=self.app_home,
            lifecycle=self.lifecycle,
            agent_run_invocation_id=self.invocation_id,
            binding=self.binding,
            authority_scope=self.authority,
            evidence=evidence,
        )

    def append_successful_recall(self, ordinal: int, *, item_count: int) -> None:
        nested = self.binding.payload["memory_recall_providers"][ordinal]["binding"]
        binding = MemoryRecallBinding.from_payload(nested)
        authority = MemoryRecallAuthorityScope.from_binding(binding)
        operation_id = str(uuid.uuid4())
        actor_id = self.binding.payload["agent_provider"]["provider_plugin_id"]
        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            events = SQLiteEventStore(connection)
            transactions = SQLiteUnitOfWork(connection)
            with transactions.transaction():
                events.append(
                    event_type=MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
                    actor_id=actor_id,
                    source=MEMORY_OPERATION_EVENT_SOURCE,
                    payload=memory_operation_intent_payload(
                        operation_id=operation_id,
                        parent_operation_id=self.invocation_id,
                        binding=binding,
                        authority_scope=authority,
                    ),
                )
                events.append(
                    event_type=MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
                    actor_id=actor_id,
                    source=MEMORY_OPERATION_EVENT_SOURCE,
                    payload=memory_operation_outcome_payload(
                        operation_id=operation_id,
                        parent_operation_id=self.invocation_id,
                        binding=binding,
                        authority_scope=authority,
                        outcome_state="success",
                        outcome_reason=MEMORY_RECALL_SUCCEEDED_REASON,
                        recall_item_count=item_count,
                        observe_disposition=None,
                    ),
                )

    def slot_evidence(
        self,
        ordinal: int,
        state: str,
        *,
        recalled: int = 0,
        selected: int = 0,
    ) -> _AgentRunMemorySelectionSlotEvidence:
        nested = self.binding.payload["memory_recall_providers"][ordinal]["binding"]
        return _AgentRunMemorySelectionSlotEvidence(
            provider_id=nested["provider"]["provider_id"],
            provider_plugin_id=nested["provider"]["provider_plugin_id"],
            participant_ordinal=ordinal,
            participant_required=nested["participant"]["required"],
            slot_state=state,
            recalled_item_count=recalled,
            selected_item_count=selected,
        )

    def facts(self) -> AgentRunFactValidationResult:
        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            return validate_agent_run_running_prefix(
                runtime=SQLiteRuntimeStore(connection),
                events=SQLiteEventStore(connection),
                relations=SQLiteRelationStore(connection),
                job_id=self.lifecycle.job_id,
            )

    def selection_events(self) -> tuple[Event, ...]:
        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            return SQLiteEventStore(connection).list_events_by_type(
                event_types=(AGENT_RUN_MEMORY_SELECTION_RECORDED_EVENT_TYPE,)
            )


def _evidence(
    *,
    recall_attempted: bool,
    slots: tuple[_AgentRunMemorySelectionSlotEvidence, ...] = (),
    selected_base_count: int = 1,
) -> _AgentRunMemorySelectionEvidence:
    recalled_count = sum(slot.recalled_item_count for slot in slots)
    selected_memory_count = sum(slot.selected_item_count for slot in slots)
    return _AgentRunMemorySelectionEvidence(
        schema_version=1,
        recall_attempted=recall_attempted,
        base_block_count=1,
        recall_slot_count=len(slots),
        recalled_memory_item_count=recalled_count,
        selected_reference_count=selected_base_count + selected_memory_count,
        selected_base_block_count=selected_base_count,
        selected_memory_item_count=selected_memory_count,
        slots=slots,
    )


class SelectedMemorySelectionContract:
    def test_selection_uses_captured_provider_and_survives_reopen(self):
        binding, authority = _profile(recall_required=())
        invocation_id = str(uuid.uuid4())
        initialized = initialize_memory_aware_agent_run_lifecycle(
            app_home=self.home,
            storage_provider=self.provider,
            agent_run_invocation_id=invocation_id,
            initiator=AgentRunInitiator.for_plugin(_CALLER_PLUGIN_ID),
            binding=binding,
            authority_scope=authority,
        )
        self.assertEqual(initialized.state, "initialized")
        result = _write_agent_run_memory_selection(
            app_home=self.home,
            storage_provider=self.provider,
            lifecycle=initialized.lifecycle,
            agent_run_invocation_id=invocation_id,
            binding=binding,
            authority_scope=authority,
            evidence=_evidence(recall_attempted=False),
        )
        self.assertEqual(result.state, "confirmed")
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            events = session.events.list_events_by_type(
                event_types=(AGENT_RUN_MEMORY_SELECTION_RECORDED_EVENT_TYPE,)
            )
        self.assertEqual(events, (result.selection_event,))
        repeated = _write_agent_run_memory_selection(
            app_home=self.home,
            storage_provider=self.provider,
            lifecycle=initialized.lifecycle,
            agent_run_invocation_id=invocation_id,
            binding=binding,
            authority_scope=authority,
            evidence=_evidence(recall_attempted=False),
        )
        self.assertEqual(repeated.state, "unavailable")
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.events.list_events_by_type(
                    event_types=(AGENT_RUN_MEMORY_SELECTION_RECORDED_EVENT_TYPE,)
                ),
                events,
            )


class SQLiteSelectedMemorySelectionTests(SelectedMemorySelectionContract, unittest.TestCase):
    setUp = native.SQLiteConversationStorageTests.setUp
    reopen = native.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "disposable PostgreSQL was not explicitly supplied",
)
class PostgreSQLSelectedMemorySelectionTests(SelectedMemorySelectionContract, unittest.TestCase):
    setUp = native.PostgreSQLConversationStorageTests.setUp
    reopen = native.PostgreSQLConversationStorageTests.reopen


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
