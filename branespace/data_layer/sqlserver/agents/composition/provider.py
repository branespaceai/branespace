"""Selected SQL Server session composition over one explicit transport owner."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING

from branespace.data_layer.common.agent_custody.availability.idle_proof import NoWorkProof
from branespace.data_layer.common.agent_custody.turns.submission_facts import SubmissionAdapter
from branespace.data_layer.common.transactions.fact_retention import retain_session_facts
from branespace.data_layer.common.transactions.phase.refusal import confirmed_writer_refusal
from branespace.data_layer.sqlserver.database.connection import (
    SQLServerCleanupReceipt,
    SQLServerDestination,
)
from branespace.data_layer.sqlserver.extensions.preparation_changes import (
    SQLServerProfilePreparationChangeReader,
)
from branespace.data_layer.sqlserver.runtime.provider_selection import (
    require_current_session_admission,
)
from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
from branespace.kernel.domain.substrate.storage import (
    CoreHistoryAdmission,
    CoreStorageRevision,
    CoreStorageUnavailable,
    CoreStoreIdentity,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionOutcomeUnknownError,
    TransactionScopeError,
)

if TYPE_CHECKING:
    from branespace.data_layer.sqlserver.agents.composition.session import (
        SQLServerConversationSession,
    )


@dataclass(frozen=True, slots=True)
class SQLServerConversationProofProvider:
    destination: SQLServerDestination
    expected_store_id: str
    expected_revision: CoreStorageRevision | None = None
    expected_history: CoreHistoryAdmission | None = None
    connections: object = field(kw_only=True, repr=False, compare=False)

    @property
    def local_changes(self):
        return self.connections.changes

    _no_work_proof: NoWorkProof = field(
        default_factory=NoWorkProof, init=False, repr=False, compare=False
    )

    @retain_session_facts("sqlserver", owner_attribute="connections")
    @contextmanager
    def session(
        self, *, readonly: bool = False, wait_for_locks: bool = True
    ) -> Iterator[SQLServerConversationSession]:
        from branespace.data_layer.sqlserver.agents.composition.session import (
            SQLServerConversationSession,
        )

        proof = self._no_work_proof.lease(readonly=readonly)
        cleanup = SQLServerCleanupReceipt()
        try:
            with (
                confirmed_writer_refusal(cleanup, SQLServerUnitOfWork) as refusal,
                self.connections.borrow(
                    self.destination,
                    expected_revision=self.expected_revision,
                    expected_history=self.expected_history,
                    readonly=readonly,
                    nonblocking=not wait_for_locks,
                    cleanup_receipt=cleanup,
                ) as connection,
            ):
                admitted = require_current_session_admission(
                    connection,
                    expected_store_id=self.expected_store_id,
                    expected_revision=self.expected_revision,
                    expected_history=self.expected_history,
                )
                session = SQLServerConversationSession(
                    connection,
                    self.expected_store_id,
                    expected_revision=self.expected_revision,
                    expected_history=admitted,
                    idle_proof=proof,
                    readonly=readonly,
                    wait_for_locks=wait_for_locks,
                )
                session._fact_history = admitted
                session._fact_cleanup_receipt = cleanup
                with refusal.guard(session):
                    yield session
            if cleanup.confirmed is not True:
                error = TransactionScopeError if readonly else TransactionOutcomeUnknownError
                raise error("SQL Server storage cleanup is unconfirmed.")
        except BaseException:
            proof.fail()
            raise
        else:
            proof.finish_session(clean=cleanup.confirmed)

    @retain_session_facts("sqlserver", owner_attribute="connections")
    @contextmanager
    def phase_session(self, *, readonly=False, wait_for_locks=True, expected_history=None):
        """Open an opaque owner; its first phase acquires current admission."""
        from branespace.data_layer.common.transactions.admission import read_history_pin
        from branespace.data_layer.common.transactions.phase import DeferredStorageSession
        from branespace.data_layer.sqlserver.runtime.history import read_current_admission

        revision = self.expected_revision
        history = read_history_pin(self.expected_history, expected_history)
        identity = (
            revision.identity
            if revision is not None
            else (history.identity if history is not None else None)
        )
        if type(identity) is not CoreStoreIdentity:
            raise TransactionScopeError("Storage phase requires a previously captured identity.")
        if identity.store_id != self.expected_store_id or (
            history is not None and history.identity != identity
        ):
            raise CoreStorageUnavailable("Storage phase differs from its captured identity.")
        from branespace.data_layer.sqlserver.agents.composition.session import (
            SQLServerConversationSession,
        )

        proof = self._no_work_proof.lease(readonly=readonly)
        cleanup = SQLServerCleanupReceipt()
        try:
            with (
                confirmed_writer_refusal(cleanup, SQLServerUnitOfWork) as refusal,
                self.connections.borrow(
                    self.destination,
                    expected_revision=revision,
                    expected_history=history,
                    readonly=readonly,
                    nonblocking=not wait_for_locks,
                    cleanup_receipt=cleanup,
                ) as connection,
            ):
                session = SQLServerConversationSession(
                    connection,
                    self.expected_store_id,
                    expected_revision=revision,
                    expected_history=history,
                    idle_proof=proof,
                    readonly=readonly,
                    wait_for_locks=wait_for_locks,
                )
                session._fact_cleanup_receipt = cleanup
                owner = DeferredStorageSession(
                    session,
                    acquire_current=partial(
                        read_current_admission,
                        connection,
                        session.transactions,
                        expected_store_id=self.expected_store_id,
                        expected_identity=identity,
                        expected_revision=revision,
                        expected_history=history,
                    ),
                    confirmation_factory=self.preparation_reader,
                )
                try:
                    with refusal.guard(session):
                        yield owner
                finally:
                    owner.close()
            if cleanup.confirmed is not True:
                error = TransactionScopeError if readonly else TransactionOutcomeUnknownError
                raise error("SQL Server storage cleanup is unconfirmed.")
        except BaseException as error:
            proof.fail(error if cleanup.confirmed is True else None)
            raise
        else:
            proof.finish_session(clean=cleanup.confirmed)

    def runtime_catalog_facts(self, *, expected_history=None):
        from branespace.data_layer.common.authorization_journal.catalog.read import read_catalog

        return read_catalog(self, dialect="sqlserver", expected_history=expected_history)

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

        return execute_relevance_query_command(self, command, dialect="sqlserver")

    def execute_projection_command(self, command):
        from branespace.data_layer.common.relevance.commands.write import execute_projection_command

        return execute_projection_command(self, command, dialect="sqlserver")

    def projection_operation_session(self, request, *, readonly=False, expected_history=None):
        from branespace.data_layer.common.relevance.current.phase import (
            projection_operation_session,
        )

        return projection_operation_session(
            self,
            request,
            dialect="sqlserver",
            readonly=readonly,
            expected_history=expected_history,
            confirmation_factory=None
            if not readonly
            else lambda history: SQLServerProfilePreparationChangeReader(
                self.destination,
                self.expected_store_id,
                expected_revision=self.expected_revision,
                expected_history=history,
                connections=self.connections,
            ),
        )

    def managed_conversation_entry(self, request, *, namespace):
        from branespace.data_layer.common.agent_custody.managed.entry import (
            managed_conversation_entry,
        )

        return managed_conversation_entry(self, request, namespace=namespace, dialect="sqlserver")

    def inspect_managed_conversations(self, request, *, namespace):
        from branespace.data_layer.common.agent_custody.managed.inspection import (
            inspect_managed_conversations,
        )

        return inspect_managed_conversations(
            self, request, namespace=namespace, dialect="sqlserver"
        )

    def begin_context_operation(self, command, *, expected_history=None):
        from branespace.data_layer.common.agent_custody.context_journal.begin import (
            begin_context_operation,
        )

        return begin_context_operation(
            self,
            command,
            dialect="sqlserver",
            expected_history=expected_history,
        )

    def record_context_progress(self, command, *, expected_history=None):
        from branespace.data_layer.common.agent_custody.context_journal.progress import (
            record_context_progress,
        )

        return record_context_progress(
            self,
            command,
            dialect="sqlserver",
            pool=getattr(self.connections, "_owner", None),
            expected_history=expected_history,
        )

    def append_canonical_event(self, command, *, wait_for_locks=True):
        from branespace.data_layer.common.transactions.canonical_commands.event_commands import (
            append_canonical_event,
        )

        return append_canonical_event(
            self, command, dialect="sqlserver", wait_for_locks=wait_for_locks
        )

    def context_currentness_facts(self, request):
        from branespace.data_layer.common.agent_custody.context_currentness.read import (
            acquire_context_currentness,
        )

        from .session import _CONTEXT_GRAPH

        return acquire_context_currentness(
            self, request, dialect="sqlserver", graph_adapter=_CONTEXT_GRAPH
        )

    def projection_planning_currentness_facts(self, request, *, expected_fixed=None):
        from branespace.data_layer.common.relevance.planning.read import (
            acquire_projection_planning_currentness,
        )

        return acquire_projection_planning_currentness(
            self,
            request,
            dialect="sqlserver",
            expected_fixed=expected_fixed,
        )

    def memory_pair_authority_facts(self, request):
        from branespace.data_layer.common.agent_custody.memory_currentness.read import (
            acquire_memory_pair_authority,
        )

        return acquire_memory_pair_authority(self, request, dialect="sqlserver")

    def memory_participant_facts(self, request):
        from branespace.data_layer.common.agent_custody.memory_currentness.read import (
            acquire_memory_participant_facts,
        )

        return acquire_memory_participant_facts(self, request, dialect="sqlserver")

    def relevance_completed_focus_facts(self, request):
        from branespace.data_layer.common.relevance.query.focus import (
            acquire_relevance_completed_focus,
        )

        return acquire_relevance_completed_focus(self, request, dialect="sqlserver")

    def relevance_query_authority_facts(self, request):
        from branespace.data_layer.common.relevance.query.authority import (
            acquire_relevance_query_authority,
        )

        return acquire_relevance_query_authority(self, request, dialect="sqlserver")

    def permission_admission_facts(self, request):
        from branespace.data_layer.common.transactions.fact_readers import (
            acquire_permission_admission,
        )

        return acquire_permission_admission(self, request, dialect="sqlserver")

    def model_run_admission_facts(self, request, locator):
        from branespace.data_layer.common.agent_custody.terminal.validation import (
            read_model_run_admission,
        )

        return read_model_run_admission(self, request, locator, dialect="sqlserver")

    def scoped_admission_facts(self, request):
        from branespace.data_layer.common.transactions.fact_readers import acquire_scoped_admission

        return acquire_scoped_admission(self, request, dialect="sqlserver")

    def conversation_source_read_facts(self, request, sources):
        from branespace.data_layer.common.agent_custody.context_currentness.conversation import (
            read_conversation_sources,
        )

        from .session import _CONTEXT_GRAPH

        return read_conversation_sources(self, request, sources, adapter=_CONTEXT_GRAPH)

    def host_runtime_changes(self, history, cursor):
        from branespace.data_layer.common.transactions.fact_readers import host_runtime_changes

        return host_runtime_changes(self, history, cursor, dialect="sqlserver")

    def host_preparation_frontiers(self, history, frontiers):
        from branespace.data_layer.common.transactions.fact_readers import (
            host_preparation_frontiers,
        )

        return host_preparation_frontiers(self, history, frontiers, dialect="sqlserver")

    def personal_turn_view_facts(
        self, history, conversation_id, turn_id, profiles, *, include_progress=True
    ):
        from branespace.data_layer.common.agent_custody.turns.view import acquire_turn_view

        from .session import _CONTEXT_GRAPH

        return acquire_turn_view(
            self,
            history,
            conversation_id,
            turn_id,
            profiles,
            include_progress=include_progress,
            dialect="sqlserver",
            graph_adapter=_CONTEXT_GRAPH,
        )

    def model_disclosure_facts(self, request, context):
        from branespace.data_layer.common.agent_custody.context_currentness.disclosure import (
            acquire_model_disclosure,
        )

        from .session import _CONTEXT_GRAPH

        return acquire_model_disclosure(
            self, request, context, dialect="sqlserver", graph_adapter=_CONTEXT_GRAPH
        )

    def read_committed_tool_receipt(self, history, identity, *, approval):
        from branespace.data_layer.common.agent_custody.tool_invocations.readback import (
            read_committed_tool_receipt,
        )

        return read_committed_tool_receipt(
            self, history, identity, approval=approval, dialect="sqlserver"
        )

    def function_tool_currentness_facts(self, request):
        from branespace.data_layer.common.agent_custody.currentness.read import (
            acquire_function_tool_currentness,
        )

        from .session import _CONTEXT_GRAPH, _INVOCATION_GRAPH

        return acquire_function_tool_currentness(
            self,
            request,
            dialect="sqlserver",
            graph_adapter=_INVOCATION_GRAPH,
            context_graph_adapter=_CONTEXT_GRAPH,
        )

    def agent_work_availability(self, *, due_at):
        from branespace.data_layer.common.agent_custody.availability.read import (
            agent_work_availability,
        )

        return agent_work_availability(self, dialect="sqlserver", due_at=due_at)

    def pending_input_work_available(self):
        from branespace.data_layer.common.agent_custody.availability.read import (
            pending_input_work_available,
        )

        return pending_input_work_available(self, dialect="sqlserver")

    def queued_turn_work_available(self):
        from branespace.data_layer.common.agent_custody.availability.read import (
            queued_turn_work_available,
        )

        return queued_turn_work_available(self, dialect="sqlserver")

    def scheduler_work_availability(self, *, due_at):
        from branespace.data_layer.common.agent_custody.scheduling.availability import read_work

        return read_work(self, dialect="sqlserver", due_at=due_at)

    def oauth_resource_session(self, *, expected_history):
        from branespace.data_layer.common.authorization_journal.resource.closed import (
            resource_read_session,
        )

        return resource_read_session(self, expected_history=expected_history)

    def oauth_refresh_session(self, *, readonly=False, wait_for_locks=True, expected_history=None):
        from branespace.data_layer.common.authorization_journal.phase.ownership import (
            native_refresh_session,
        )

        return native_refresh_session(
            self,
            readonly=readonly,
            wait_for_locks=wait_for_locks,
            expected_history=expected_history,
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

        reader = pinned_provider(self, expected_history).preparation_reader()
        reader.restrict_to_oauth_confirmation()
        return ClosedRefreshConfirmationReader(reader)

    def preparation_reader(self):
        return SQLServerProfilePreparationChangeReader(
            self.destination,
            self.expected_store_id,
            connections=self.connections,
            expected_revision=self.expected_revision,
            expected_history=self.expected_history,
        )


# Original selected provider dispatch for one closed initial-preparation read.
_INITIAL_PREPARATION_PROVIDER = (
    SQLServerConversationProofProvider,
    tuple(
        (name, value)
        for name, value in vars(SQLServerConversationProofProvider).items()
        if name not in ("__dict__", "__weakref__")
    ),
)


# One shared complete submission over this provider's original participants.
def _personal_submission_adapter():
    # Keep the existing provider/session import cycle closed after class definition.
    from . import session as native

    return SubmissionAdapter(
        "sqlserver",
        native.SQLServerConversationSession,
        personal_reads=native._PERSONAL_READS,
        events=native.SQLServerEventStore,
        branes=native.SQLServerBraneStore,
        relations=native.SQLServerRelationStore,
        structured_content=native.SQLServerStructuredContentStore,
        turns=native.SQLServerAgentSessionTurnStore,
        personal_turns=native.SQLServerPersonalTurnStore,
        idempotency=native.SQLServerCommandIdempotencyRegistry,
        transactions=native.SQLServerUnitOfWork,
        conversations=native.SQLServerConversationMetadataStore,
        ownership=native.SQLServerResourceOwnershipStore,
        local_identity=native.SQLServerLocalIdentityStore,
        history=native.SQLServerHistoryReader,
        intake=native.SQLServerDirectIntakeGuard,
        agent_profile_presets=native.SQLServerSequentialAgentRunCompositionPresetStore,
    )


_PERSONAL_SUBMISSION = _personal_submission_adapter()
