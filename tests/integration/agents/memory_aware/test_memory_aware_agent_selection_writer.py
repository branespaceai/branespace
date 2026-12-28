from __future__ import annotations

import os
import tempfile
import unittest
import uuid
from contextlib import closing, contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.runs.core.lifecycle import (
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
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.memory_aware.memory_aware_primitives import (
    AGENT_RUN_MEMORY_SELECTION_RECORDED_EVENT_TYPE,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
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
from branespace.kernel.services.agent_runs import (
    AgentRunFactValidationResult,
    AgentRunLifecycleIdentity,
    validate_agent_run_running_prefix,
)
from tests.integration.substrate.persistence import test_conversation_storage as native
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture
from tests.support.agents.runs.bindings import _profile
from tests.support.substrate.home import initialized_home

_CALLER_PLUGIN_ID = "ai.example.caller"
_PRIVATE_SENTINELS = (
    "private prompt sentinel selection-writer",
    "private-memory-row-selection-writer",
    "provider-body-selection-writer",
    "Traceback: private selection failure",
)


class MemoryAwareAgentSelectionWriterTests(unittest.TestCase):
    def test_failed_in_transaction_revalidation_rolls_back_as_unavailable(self) -> None:
        with _selection_fixture() as fixture:
            with _fail_revalidation() as validation:
                result = fixture.write(_evidence(recall_attempted=False))

            self.assertEqual(result.state, "unavailable")
            self.assertEqual(validation.call_count, 2)
            self.assertEqual(fixture.selection_events(), ())

    def test_unprovable_rollback_is_outcome_unknown_even_when_event_is_absent(self) -> None:
        with _selection_fixture() as fixture:
            with (
                _fail_revalidation(),
                patch.object(
                    SQLiteUnitOfWork,
                    "require_rolled_back",
                    side_effect=RuntimeError(_PRIVATE_SENTINELS[3]),
                ),
            ):
                result = fixture.write(_evidence(recall_attempted=False))

            self.assertEqual(result.state, "outcome_unknown")
            self.assertEqual(fixture.selection_events(), ())

    def test_lost_commit_or_cleanup_acknowledgement_withholds_receipt(self) -> None:
        for mode in ("commit_after", "cleanup"):
            with self.subTest(mode=mode), _selection_fixture() as fixture:
                failure = RuntimeError("synthetic storage acknowledgement loss")
                with _faulted_selection_transactions(
                    failure, mode=mode, close_error=failure if mode == "cleanup" else None
                ):
                    result = fixture.write(_evidence(recall_attempted=False))
                self.assertEqual(result.state, "outcome_unknown")
                self.assertIsNone(result.selection_event)
                self.assertEqual(len(fixture.selection_events()), 1)

    def test_base_exception_identity_survives_rollback_after_append(self) -> None:
        with _selection_fixture() as fixture:
            fatal = BaseException(_PRIVATE_SENTINELS[3])

            with (
                self.assertRaises(BaseException) as raised,
                _fail_revalidation(fatal) as validation,
            ):
                fixture.write(_evidence(recall_attempted=False))

            self.assertIs(raised.exception, fatal)
            self.assertEqual(validation.call_count, 2)
            self.assertEqual(fixture.selection_events(), ())

    def test_commit_time_base_exception_identity_survives_unknown_commit_wrapper(self) -> None:
        with _selection_fixture() as fixture:
            fatal = BaseException(_PRIVATE_SENTINELS[3])
            fatal.__context__ = BaseException("decoy fatal context")

            with (
                self.assertRaises(BaseException) as raised,
                _faulted_selection_transactions(fatal, mode="commit_after"),
            ):
                fixture.write(_evidence(recall_attempted=False))

            self.assertIs(raised.exception, fatal)
            self.assertEqual(len(fixture.selection_events()), 1)

    def test_recovered_commit_fatal_survives_connection_close_failure(self) -> None:
        with _selection_fixture() as fixture:
            fatal = BaseException(_PRIVATE_SENTINELS[3])

            with (
                self.assertRaises(BaseException) as raised,
                _faulted_selection_transactions(
                    fatal, mode="commit_after", close_error=RuntimeError("close failure")
                ),
            ):
                fixture.write(_evidence(recall_attempted=False))

            self.assertIs(raised.exception, fatal)
            self.assertEqual(len(fixture.selection_events()), 1)

    def test_recovered_rollback_fatal_survives_connection_close_failure(self) -> None:
        with _selection_fixture() as fixture:
            fatal = BaseException(_PRIVATE_SENTINELS[3])

            with (
                self.assertRaises(BaseException) as raised,
                _faulted_selection_transactions(
                    fatal, mode="rollback", close_error=RuntimeError("close failure")
                ),
                _fail_revalidation() as validation,
            ):
                fixture.write(_evidence(recall_attempted=False))

            self.assertIs(raised.exception, fatal)
            self.assertEqual(validation.call_count, 2)
            self.assertEqual(fixture.selection_events(), ())

    def test_private_result_shape_is_closed(self) -> None:
        self.assertEqual(memory_aware_selection.__all__, ())
        with self.assertRaises(ValueError):
            _AgentRunMemorySelectionWriteResult(state="confirmed", selection_event=None)
        with self.assertRaises(ValueError):
            _AgentRunMemorySelectionWriteResult(state="unsupported", selection_event=None)


@contextmanager
def _selection_fixture(*, recall_required: tuple[bool, ...] = ()):
    with tempfile.TemporaryDirectory() as tmpdir:
        yield _Fixture(Path(tmpdir), recall_required=recall_required)


@contextmanager
def _fail_revalidation(failure: BaseException | None = None):
    original = memory_aware_selection.validate_agent_run_running_prefix

    def validate(**kwargs):
        if validation.call_count == 2:
            if failure is not None:
                raise failure
            return AgentRunFactValidationResult(
                validation_state="unavailable",
                reason_code="agent_run_facts_unavailable",
                errors=(),
            )
        return original(**kwargs)

    with patch.object(
        memory_aware_selection,
        "validate_agent_run_running_prefix",
        side_effect=validate,
    ) as validation:
        yield validation


@contextmanager
def _faulted_selection_transactions(failure, *, mode, close_error=None):
    execute = SQLiteUnitOfWork._execute_owned_transaction
    phase = SQLiteConversationStorageProvider.phase_session
    writers = set()

    def faulted_execute(transactions, statement):
        if statement == "BEGIN IMMEDIATE":
            writers.add(id(transactions))
        if statement == "COMMIT" and mode == "commit_before":
            raise failure
        if statement == "ROLLBACK" and id(transactions) in writers:
            if mode == "commit_before":
                raise RuntimeError("compensating rollback failure")
            if mode == "rollback":
                raise failure
        result = execute(transactions, statement)
        if statement == "COMMIT" and mode == "commit_after":
            raise failure
        return result

    @contextmanager
    def faulted_phase(provider, **options):
        try:
            with phase(provider, **options) as owner:
                yield owner
        finally:
            if close_error is not None:
                raise close_error

    with (
        patch.object(SQLiteUnitOfWork, "_execute_owned_transaction", new=faulted_execute),
        patch.object(SQLiteConversationStorageProvider, "phase_session", new=faulted_phase),
    ):
        yield


class _Fixture:
    def __init__(self, root: Path, *, recall_required: tuple[bool, ...]) -> None:
        self.app_home = initialized_home(root)
        self.storage_provider = _pinned_provider(
            SQLiteConversationStorageProvider(database_path(self.app_home))
        )
        self.binding, self.authority = _profile(recall_required=recall_required)
        self.invocation_id = str(uuid.uuid4())
        initialized = initialize_memory_aware_agent_run_lifecycle(
            storage_provider=self.storage_provider,
            app_home=self.app_home,
            agent_run_invocation_id=self.invocation_id,
            initiator=AgentRunInitiator.for_plugin(_CALLER_PLUGIN_ID),
            binding=self.binding,
            authority_scope=self.authority,
        )
        if initialized.state != "initialized" or initialized.lifecycle is None:
            raise AssertionError(initialized)
        self.lifecycle = initialized.lifecycle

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
            storage_provider=self.storage_provider,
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
    def _initialize(self):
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
        return dict(
            app_home=self.home,
            storage_provider=self.provider,
            lifecycle=initialized.lifecycle,
            agent_run_invocation_id=invocation_id,
            binding=binding,
            authority_scope=authority,
            evidence=_evidence(recall_attempted=False),
        )

    def test_cleanup_loss_withholds_one_committed_selection_without_replay(self):
        arguments = self._initialize()
        phase = type(self.provider).phase_session

        @contextmanager
        def lose_cleanup(provider, **options):
            with phase(provider, **options) as owner:
                yield owner
            raise RuntimeError("selection cleanup acknowledgement unavailable")

        with patch.object(type(self.provider), "phase_session", new=lose_cleanup):
            result = _write_agent_run_memory_selection(**arguments)
        self.assertEqual(result.state, "outcome_unknown")
        self.assertIsNone(result.selection_event)
        with (
            self.provider.phase_session(readonly=True) as owner,
            owner.admitted_read() as (session, _),
        ):
            events = session.events.list_events_by_type(
                event_types=(AGENT_RUN_MEMORY_SELECTION_RECORDED_EVENT_TYPE,),
            )
        self.assertEqual(len(events), 1)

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
    reopen = native.SQLiteConversationStorageTests.reopen

    def setUp(self):
        native.SQLiteConversationStorageTests.setUp(self)
        self.provider = _pinned_provider(self.provider)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "disposable PostgreSQL was not explicitly supplied",
)
class PostgreSQLSelectedMemorySelectionTests(SelectedMemorySelectionContract, unittest.TestCase):
    reopen = native.PostgreSQLConversationStorageTests.reopen

    def setUp(self):
        native.PostgreSQLConversationStorageTests.setUp(self)
        self.provider = _pinned_provider(self.provider)


class _NativeSelectionFixture:
    def setUp(self):
        fixture = self.fixture_type()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.provider = _pinned_provider(fixture.provider())

    def reopen(self):
        return self.provider


class MySQLSelectedMemorySelectionTests(
    SelectedMemorySelectionContract,
    _NativeSelectionFixture,
    MySQLRestoreFixture,
):
    fixture_type = MySQLRestoreFixture


class OracleSelectedMemorySelectionTests(
    SelectedMemorySelectionContract,
    _NativeSelectionFixture,
    OracleRestoreFixture,
):
    fixture_type = OracleRestoreFixture


class SQLServerSelectedMemorySelectionTests(
    SelectedMemorySelectionContract,
    _NativeSelectionFixture,
    SQLServerRestoreFixture,
):
    fixture_type = SQLServerRestoreFixture


def _pinned_provider(provider):
    with provider.session(readonly=True) as session, session.read_snapshot():
        history = session.history.current()
    return replace(provider, expected_history=history)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
