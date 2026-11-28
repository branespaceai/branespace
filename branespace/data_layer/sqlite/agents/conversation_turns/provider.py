"""Selected SQLite provider and its native session lifetime."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path

from branespace.data_layer.common.agent_custody.availability.idle_proof import NoWorkProof
from branespace.data_layer.common.agent_custody.turns.submission_facts import SubmissionAdapter
from branespace.data_layer.common.transactions.fact_retention import retain_session_facts
from branespace.data_layer.common.transactions.phase.refusal import confirmed_writer_refusal
from branespace.data_layer.sqlite.agents.conversation_turns import composition as _submission_native
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationSession,
)
from branespace.data_layer.sqlite.database.manager import DatabaseSessionError
from branespace.data_layer.sqlite.runtime.history import read_current_admission
from branespace.data_layer.sqlite.runtime.provider_selection import (
    require_current_session_admission,
)
from branespace.data_layer.sqlite.substrate.events.profile_preparation_changes import (
    SQLiteProfilePreparationChangeReader,
)
from branespace.data_layer.sqlite.transactions.resources import (
    SQLiteCleanupReceipt,
    ordinary_connection,
)
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.storage import (
    CoreHistoryAdmission,
    CoreStorageRevision,
    CoreStorageUnavailable,
    CoreStoreIdentity,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError

from .composition import _PLANNING_READERS


@dataclass(frozen=True, slots=True)
class SQLiteConversationStorageProvider:
    path: Path
    expected_identity: CoreStoreIdentity | None = None
    expected_revision: CoreStorageRevision | None = None
    expected_history: CoreHistoryAdmission | None = None
    connection_owner: object = field(default=None, repr=False, compare=False)

    _no_work_proof: NoWorkProof = field(
        default_factory=NoWorkProof, init=False, repr=False, compare=False
    )

    @property
    def local_changes(self):
        return None if self.connection_owner is None else self.connection_owner.changes

    @retain_session_facts("sqlite")
    @contextmanager
    def session(
        self, *, readonly: bool = False, wait_for_locks: bool = True
    ) -> Iterator[SQLiteConversationSession]:
        proof = self._no_work_proof.lease(readonly=readonly)
        retirement = []
        cleanup = SQLiteCleanupReceipt()
        try:
            opener = ordinary_connection(
                self.path,
                owner=self.connection_owner,
                readonly=readonly,
                wait_for_locks=wait_for_locks,
                statement_cache=False,
                retirement=retirement,
                cleanup_receipt=cleanup,
                expected_identity=self.expected_identity,
                expected_revision=self.expected_revision,
                expected_history=self.expected_history,
            )
            with (
                confirmed_writer_refusal(cleanup, SQLiteUnitOfWork) as refusal,
                opener as connection,
            ):
                transactions = SQLiteUnitOfWork(connection)
                transactions._install_phase_guard()
                retirement.append(transactions)
                try:
                    with sqlite_read_snapshot(connection, transactions=transactions):
                        admitted = require_current_session_admission(
                            connection,
                            expected_identity=self.expected_identity,
                            expected_revision=self.expected_revision,
                            expected_history=self.expected_history,
                        )
                        session = SQLiteConversationSession(
                            connection,
                            admitted.identity,
                            self.expected_revision,
                            expected_history=admitted,
                            idle_proof=proof,
                            transactions=transactions,
                        )
                        session._require_read_participants()
                    session._fact_history = admitted
                    session._fact_cleanup_receipt = cleanup
                    with refusal.guard(session):
                        yield session
                finally:
                    transactions._close_phase_guard()
        except DatabaseSessionError, CoreStorageUnavailable, sqlite3.Error:
            proof.fail()
            raise ConversationStorageError("conversation storage is unavailable.") from None
        except BaseException:
            proof.fail()
            raise
        else:
            proof.finish_session(clean=cleanup.confirmed)

    def runtime_catalog_facts(self, *, expected_history=None):
        from branespace.data_layer.common.authorization_journal.catalog.read import read_catalog

        return read_catalog(self, dialect="sqlite", expected_history=expected_history)

    def runtime_session(self, *, readonly: bool = False):
        return self.session(readonly=readonly)

    def projection_query_session(self, **coordinates):
        from branespace.data_layer.common.relevance.vectors.query_session import (
            exact_projection_query_session,
        )

        return exact_projection_query_session(self, **coordinates)

    def execute_relevance_query_command(self, command):
        from branespace.data_layer.common.relevance.query.commands import (
            execute_relevance_query_command,
        )

        return execute_relevance_query_command(self, command, dialect="sqlite")

    def execute_projection_command(self, command):
        from branespace.data_layer.common.relevance.commands.write import execute_projection_command

        return execute_projection_command(self, command, dialect="sqlite")

    def projection_operation_session(self, request, *, readonly=False, expected_history=None):
        from branespace.data_layer.common.relevance.current.phase import (
            projection_operation_session,
        )

        return projection_operation_session(
            self,
            request,
            dialect="sqlite",
            planning_readers=_PLANNING_READERS,
            readonly=readonly,
            expected_history=expected_history,
            confirmation_factory=None
            if not readonly
            else lambda history: SQLiteProfilePreparationChangeReader(
                self.path,
                expected_identity=self.expected_identity,
                expected_revision=self.expected_revision,
                expected_history=history,
                connection_owner=self.connection_owner,
                confirmation=True,
            ),
        )

    @retain_session_facts("sqlite")
    @contextmanager
    def phase_session(self, *, readonly=False, wait_for_locks=True, expected_history=None):
        """Open an opaque transport; the first phase owns fresh current admission."""
        from branespace.data_layer.common.transactions.admission import read_history_pin
        from branespace.data_layer.common.transactions.phase import DeferredStorageSession

        history = read_history_pin(self.expected_history, expected_history)
        identity = self.expected_identity
        if identity is None and self.expected_revision is not None:
            identity = self.expected_revision.identity
        if identity is None and history is not None:
            identity = history.identity
        if type(identity) is not CoreStoreIdentity:
            raise ConversationStorageError("Storage phase requires a previously captured identity.")
        # The authorizer must inspect every owner transaction statement; a
        # cached BEGIN/COMMIT could otherwise bypass its one-use permit.
        proof = self._no_work_proof.lease(readonly=readonly)
        retirement = []
        cleanup = SQLiteCleanupReceipt()
        try:
            opener = ordinary_connection(
                self.path,
                owner=self.connection_owner,
                readonly=readonly,
                wait_for_locks=wait_for_locks,
                statement_cache=False,
                retirement=retirement,
                cleanup_receipt=cleanup,
                expected_identity=identity,
                expected_revision=self.expected_revision,
                expected_history=history,
            )
            with (
                confirmed_writer_refusal(cleanup, SQLiteUnitOfWork) as refusal,
                opener as connection,
            ):
                transactions = SQLiteUnitOfWork(connection)
                transactions._install_phase_guard()
                session = SQLiteConversationSession(
                    connection,
                    identity,
                    self.expected_revision,
                    expected_history=history,
                    idle_proof=proof,
                    transactions=transactions,
                )
                session._fact_cleanup_receipt = cleanup
                retirement.append(session.transactions)
                owner = DeferredStorageSession(
                    session,
                    acquire_current=partial(
                        read_current_admission,
                        connection,
                        expected_identity=identity,
                        expected_revision=self.expected_revision,
                        expected_history=history,
                    ),
                    confirmation_factory=lambda: self.preparation_reader(confirmation=True),
                )
                try:
                    with refusal.guard(session):
                        yield owner
                finally:
                    owner.close()
                    transactions._close_phase_guard()
        except DatabaseSessionError, CoreStorageUnavailable, sqlite3.Error:
            proof.fail()
            raise ConversationStorageError("conversation storage is unavailable.") from None
        except BaseException as error:
            proof.fail(error if cleanup.confirmed is True else None)
            raise
        else:
            proof.finish_session(clean=cleanup.confirmed)

    def managed_conversation_entry(self, request, *, namespace):
        from branespace.data_layer.common.agent_custody.managed.entry import (
            managed_conversation_entry,
        )

        return managed_conversation_entry(self, request, namespace=namespace, dialect="sqlite")

    def inspect_managed_conversations(self, request, *, namespace):
        from branespace.data_layer.common.agent_custody.managed.inspection import (
            inspect_managed_conversations,
        )

        return inspect_managed_conversations(self, request, namespace=namespace, dialect="sqlite")

    def begin_context_operation(self, command, *, expected_history=None):
        from branespace.data_layer.common.agent_custody.context_journal.begin import (
            begin_context_operation,
        )

        return begin_context_operation(
            self,
            command,
            dialect="sqlite",
            expected_history=expected_history,
        )

    def record_context_progress(self, command, *, expected_history=None):
        from branespace.data_layer.common.agent_custody.context_journal.progress import (
            record_context_progress,
        )

        return record_context_progress(
            self,
            command,
            dialect="sqlite",
            pool=getattr(self.connection_owner, "_owner", None),
            expected_history=expected_history,
        )

    def append_canonical_event(self, command, *, wait_for_locks=True):
        from branespace.data_layer.common.transactions.canonical_commands.event_commands import (
            append_canonical_event,
        )

        return append_canonical_event(
            self, command, dialect="sqlite", wait_for_locks=wait_for_locks
        )

    def context_currentness_facts(self, request):
        from branespace.data_layer.common.agent_custody.context_currentness.read import (
            acquire_context_currentness,
        )

        from .composition import _CONTEXT_GRAPH

        return acquire_context_currentness(
            self, request, dialect="sqlite", graph_adapter=_CONTEXT_GRAPH
        )

    def projection_planning_currentness_facts(self, request, *, expected_fixed=None):
        from branespace.data_layer.common.relevance.planning.read import (
            acquire_projection_planning_currentness,
        )

        return acquire_projection_planning_currentness(
            self,
            request,
            dialect="sqlite",
            expected_fixed=expected_fixed,
        )

    def memory_pair_authority_facts(self, request):
        from branespace.data_layer.common.agent_custody.memory_currentness.read import (
            acquire_memory_pair_authority,
        )

        return acquire_memory_pair_authority(self, request, dialect="sqlite")

    def memory_participant_facts(self, request):
        from branespace.data_layer.common.agent_custody.memory_currentness.read import (
            acquire_memory_participant_facts,
        )

        return acquire_memory_participant_facts(self, request, dialect="sqlite")

    def relevance_completed_focus_facts(self, request):
        from branespace.data_layer.common.relevance.query.focus import (
            acquire_relevance_completed_focus,
        )

        return acquire_relevance_completed_focus(self, request, dialect="sqlite")

    def relevance_query_authority_facts(self, request):
        from branespace.data_layer.common.relevance.query.authority import (
            acquire_relevance_query_authority,
        )

        return acquire_relevance_query_authority(self, request, dialect="sqlite")

    def permission_admission_facts(self, request):
        from branespace.data_layer.common.transactions.fact_readers import (
            acquire_permission_admission,
        )

        return acquire_permission_admission(self, request, dialect="sqlite")

    def model_run_admission_facts(self, request, locator):
        from branespace.data_layer.common.agent_custody.terminal.validation import (
            read_model_run_admission,
        )

        return read_model_run_admission(self, request, locator, dialect="sqlite")

    def scoped_admission_facts(self, request):
        from branespace.data_layer.common.transactions.fact_readers import acquire_scoped_admission

        return acquire_scoped_admission(self, request, dialect="sqlite")

    def conversation_source_read_facts(self, request, sources):
        from branespace.data_layer.common.agent_custody.context_currentness.conversation import (
            read_conversation_sources,
        )

        from .composition import _CONTEXT_GRAPH

        return read_conversation_sources(self, request, sources, adapter=_CONTEXT_GRAPH)

    def host_runtime_changes(self, history, cursor):
        from branespace.data_layer.common.transactions.fact_readers import host_runtime_changes

        return host_runtime_changes(self, history, cursor, dialect="sqlite")

    def host_preparation_frontiers(self, history, frontiers):
        from branespace.data_layer.common.transactions.fact_readers import (
            host_preparation_frontiers,
        )

        return host_preparation_frontiers(self, history, frontiers, dialect="sqlite")

    def personal_turn_view_facts(
        self, history, conversation_id, turn_id, profiles, *, include_progress=True
    ):
        from branespace.data_layer.common.agent_custody.turns.view import acquire_turn_view

        from .composition import _CONTEXT_GRAPH

        return acquire_turn_view(
            self,
            history,
            conversation_id,
            turn_id,
            profiles,
            include_progress=include_progress,
            dialect="sqlite",
            graph_adapter=_CONTEXT_GRAPH,
        )

    def model_disclosure_facts(self, request, context):
        from branespace.data_layer.common.agent_custody.context_currentness.disclosure import (
            acquire_model_disclosure,
        )

        from .composition import _CONTEXT_GRAPH

        return acquire_model_disclosure(
            self, request, context, dialect="sqlite", graph_adapter=_CONTEXT_GRAPH
        )

    def read_committed_tool_receipt(self, history, identity, *, approval):
        from branespace.data_layer.common.agent_custody.tool_invocations.readback import (
            read_committed_tool_receipt,
        )

        return read_committed_tool_receipt(
            self, history, identity, approval=approval, dialect="sqlite"
        )

    def function_tool_currentness_facts(self, request):
        from branespace.data_layer.common.agent_custody.currentness.read import (
            acquire_function_tool_currentness,
        )

        from .composition import _CONTEXT_GRAPH, _INVOCATION_GRAPH

        return acquire_function_tool_currentness(
            self,
            request,
            dialect="sqlite",
            graph_adapter=_INVOCATION_GRAPH,
            context_graph_adapter=_CONTEXT_GRAPH,
        )

    def agent_work_availability(self, *, due_at):
        from branespace.data_layer.common.agent_custody.availability.read import (
            agent_work_availability,
        )

        return agent_work_availability(self, dialect="sqlite", due_at=due_at)

    def pending_input_work_available(self):
        from branespace.data_layer.common.agent_custody.availability.read import (
            pending_input_work_available,
        )

        return pending_input_work_available(self, dialect="sqlite")

    def queued_turn_work_available(self):
        from branespace.data_layer.common.agent_custody.availability.read import (
            queued_turn_work_available,
        )

        return queued_turn_work_available(self, dialect="sqlite")

    def scheduler_work_availability(self, *, due_at):
        from branespace.data_layer.common.agent_custody.scheduling.availability import read_work

        return read_work(self, dialect="sqlite", due_at=due_at)

    def oauth_resource_session(self, *, expected_history):
        from branespace.data_layer.common.authorization_journal.resource.closed import (
            resource_read_session,
        )

        return resource_read_session(self, expected_history=expected_history)

    def _resource_read_phase(self, *, expected_history):
        from branespace.data_layer.sqlite.transactions.fixed_reads import resource_phase

        return resource_phase(self, expected_history=expected_history)

    def oauth_refresh_session(self, *, readonly=False, wait_for_locks=True, expected_history=None):
        from branespace.data_layer.common.authorization_journal.phase.ownership import (
            logical_refresh_session,
            pinned_provider,
        )
        from branespace.data_layer.sqlite.transactions.fixed_refresh import refresh_session

        selected = pinned_provider(self, expected_history)
        return logical_refresh_session(
            lambda: refresh_session(selected, readonly=readonly, wait_for_locks=wait_for_locks)
        )

    def oauth_source_confirmation_reader(self):
        from branespace.data_layer.common.authorization_journal.phase.source_confirmation import (
            source_confirmation_reader,
        )

        return source_confirmation_reader(self)

    def oauth_refresh_confirmation_reader(self, *, expected_history=None):
        from branespace.data_layer.common.authorization_journal.phase.acquisition import (
            ClosedRefreshConfirmationReader,
        )
        from branespace.data_layer.common.authorization_journal.phase.ownership import (
            pinned_provider,
        )

        return ClosedRefreshConfirmationReader(
            pinned_provider(self, expected_history).preparation_reader(confirmation=True)
        )

    def preparation_reader(self, *, confirmation=False):
        return SQLiteProfilePreparationChangeReader(
            self.path,
            expected_identity=self.expected_identity,
            expected_revision=self.expected_revision,
            expected_history=self.expected_history,
            connection_owner=self.connection_owner,
            confirmation=confirmation,
        )


# Original selected provider dispatch for one closed initial-preparation read.
_INITIAL_PREPARATION_PROVIDER = (
    SQLiteConversationStorageProvider,
    tuple(
        (name, value)
        for name, value in vars(SQLiteConversationStorageProvider).items()
        if name not in ("__dict__", "__weakref__")
    ),
)


# One shared complete submission over this provider's original participants.
_PERSONAL_SUBMISSION = SubmissionAdapter(
    "sqlite",
    SQLiteConversationSession,
    personal_reads=_submission_native._PERSONAL_READS,
    events=_submission_native.SQLiteEventStore,
    branes=_submission_native.SQLiteBraneStore,
    relations=_submission_native.SQLiteRelationStore,
    structured_content=_submission_native.SQLiteStructuredContentStore,
    turns=_submission_native.SQLiteAgentSessionTurnStore,
    personal_turns=_submission_native.SQLitePersonalTurnStore,
    idempotency=_submission_native.SQLiteCommandIdempotencyRegistry,
    transactions=_submission_native.SQLiteUnitOfWork,
    conversations=_submission_native.SQLitePrivateConversationMetadataStore,
    ownership=_submission_native.SQLiteResourceOwnershipStore,
    local_identity=_submission_native.SQLiteLocalIdentityStore,
    history=_submission_native.SQLiteHistoryReader,
    intake=_submission_native.SQLiteDirectIntakeGuard,
    agent_profile_presets=_submission_native.SQLiteSequentialAgentRunCompositionPresetStore,
)
