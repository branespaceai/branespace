"""Explicit PostgreSQL conversation and fixed refresh owner factories."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import partial

from branespace.data_layer.common.agent_custody.availability.idle_proof import NoWorkProof
from branespace.data_layer.common.agent_custody.turns.submission_facts import SubmissionAdapter
from branespace.data_layer.common.transactions.fact_retention import retain_session_facts
from branespace.data_layer.common.transactions.phase.refusal import confirmed_writer_refusal
from branespace.data_layer.postgresql.agents.composition import session as _submission_native
from branespace.data_layer.postgresql.database.connection import (
    PostgreSQLCleanupReceipt,
    PostgreSQLDestination,
    runtime_connection,
)
from branespace.data_layer.postgresql.extensions.preparation_changes import (
    PostgreSQLProfilePreparationChangeReader,
)
from branespace.data_layer.postgresql.runtime.provider_selection import (
    require_current_session_admission,
)
from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork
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

from .session import _PLANNING_READERS, PostgreSQLConversationSession


@dataclass(frozen=True, slots=True)
class PostgreSQLConversationProofProvider:
    destination: PostgreSQLDestination
    expected_store_id: str
    expected_revision: CoreStorageRevision | None = None
    expected_history: CoreHistoryAdmission | None = None
    connection_owner: object = field(default=None, repr=False, compare=False)

    @property
    def local_changes(self):
        return None if self.connection_owner is None else self.connection_owner.changes

    _no_work_proof: NoWorkProof = field(
        default_factory=NoWorkProof, init=False, repr=False, compare=False
    )

    @retain_session_facts("postgresql")
    @contextmanager
    def session(
        self, *, readonly: bool = False, wait_for_locks: bool = True
    ) -> Iterator[PostgreSQLConversationSession]:
        proof = self._no_work_proof.lease(readonly=readonly)
        cleanup = PostgreSQLCleanupReceipt()
        try:
            with (
                confirmed_writer_refusal(cleanup, PostgreSQLUnitOfWork) as refusal,
                runtime_connection(
                    self.destination,
                    connection_owner=self.connection_owner,
                    expected_revision=self.expected_revision,
                    expected_history=self.expected_history,
                    readonly=readonly,
                    wait_for_locks=wait_for_locks,
                    cleanup_receipt=cleanup,
                ) as connection,
            ):
                admitted = require_current_session_admission(
                    connection,
                    expected_store_id=self.expected_store_id,
                    expected_revision=self.expected_revision,
                    expected_history=self.expected_history,
                )
                session = PostgreSQLConversationSession(
                    connection,
                    self.expected_store_id,
                    expected_revision=self.expected_revision,
                    expected_history=admitted,
                    idle_proof=proof,
                )
                session._fact_history = admitted
                session._fact_cleanup_receipt = cleanup
                cleanup.retirement = session.transactions.retire
                with refusal.guard(session):
                    yield session
            if cleanup.confirmed is not True:
                error = TransactionScopeError if readonly else TransactionOutcomeUnknownError
                raise error("PostgreSQL storage cleanup is unconfirmed.")
        except BaseException:
            proof.fail()
            raise
        else:
            proof.finish_session(clean=cleanup.confirmed)

    @retain_session_facts("postgresql")
    @contextmanager
    def phase_session(self, *, readonly=False, wait_for_locks=True, expected_history=None):
        """Open an opaque owner; its first phase acquires current admission."""
        from branespace.data_layer.common.transactions.admission import read_history_pin
        from branespace.data_layer.common.transactions.phase import DeferredStorageSession
        from branespace.data_layer.postgresql.runtime.history import read_current_admission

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
        proof = self._no_work_proof.lease(readonly=readonly)
        cleanup = PostgreSQLCleanupReceipt()
        try:
            with (
                confirmed_writer_refusal(cleanup, PostgreSQLUnitOfWork) as refusal,
                runtime_connection(
                    self.destination,
                    connection_owner=self.connection_owner,
                    expected_revision=self.expected_revision,
                    expected_history=self.expected_history,
                    readonly=readonly,
                    wait_for_locks=wait_for_locks,
                    cleanup_receipt=cleanup,
                ) as connection,
            ):
                session = PostgreSQLConversationSession(
                    connection,
                    self.expected_store_id,
                    expected_revision=revision,
                    expected_history=history,
                    idle_proof=proof,
                )
                session._fact_cleanup_receipt = cleanup
                cleanup.retirement = session.transactions.retire
                owner = DeferredStorageSession(
                    session,
                    acquire_current=partial(
                        read_current_admission,
                        connection,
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
                raise error("PostgreSQL storage cleanup is unconfirmed.")
        except BaseException as error:
            proof.fail(error if cleanup.confirmed is True else None)
            raise
        else:
            proof.finish_session(clean=cleanup.confirmed)

    def managed_conversation_entry(self, request, *, namespace):
        from branespace.data_layer.common.agent_custody.managed.entry import (
            managed_conversation_entry,
        )

        return managed_conversation_entry(self, request, namespace=namespace, dialect="postgresql")

    def inspect_managed_conversations(self, request, *, namespace):
        from branespace.data_layer.common.agent_custody.managed.inspection import (
            inspect_managed_conversations,
        )

        return inspect_managed_conversations(
            self, request, namespace=namespace, dialect="postgresql"
        )

    def begin_context_operation(self, command, *, expected_history=None):
        from branespace.data_layer.common.agent_custody.context_journal.begin import (
            begin_context_operation,
        )

        return begin_context_operation(
            self,
            command,
            dialect="postgresql",
            expected_history=expected_history,
        )

    def record_context_progress(self, command, *, expected_history=None):
        from branespace.data_layer.common.agent_custody.context_journal.progress import (
            record_context_progress,
        )

        return record_context_progress(
            self,
            command,
            dialect="postgresql",
            pool=getattr(self.connection_owner, "_resources", None),
            expected_history=expected_history,
        )

    def append_canonical_event(self, command, *, wait_for_locks=True):
        from branespace.data_layer.common.transactions.canonical_commands.event_commands import (
            append_canonical_event,
        )

        return append_canonical_event(
            self, command, dialect="postgresql", wait_for_locks=wait_for_locks
        )

    def context_currentness_facts(self, request):
        from branespace.data_layer.common.agent_custody.context_currentness.read import (
            acquire_context_currentness,
        )

        from .session import _CONTEXT_GRAPH

        return acquire_context_currentness(
            self, request, dialect="postgresql", graph_adapter=_CONTEXT_GRAPH
        )

    def projection_planning_currentness_facts(self, request, *, expected_fixed=None):
        from branespace.data_layer.common.relevance.planning.read import (
            acquire_projection_planning_currentness,
        )

        return acquire_projection_planning_currentness(
            self,
            request,
            dialect="postgresql",
            expected_fixed=expected_fixed,
        )

    def memory_pair_authority_facts(self, request):
        from branespace.data_layer.common.agent_custody.memory_currentness.read import (
            acquire_memory_pair_authority,
        )

        return acquire_memory_pair_authority(self, request, dialect="postgresql")

    def memory_participant_facts(self, request):
        from branespace.data_layer.common.agent_custody.memory_currentness.read import (
            acquire_memory_participant_facts,
        )

        return acquire_memory_participant_facts(self, request, dialect="postgresql")

    def relevance_completed_focus_facts(self, request):
        from branespace.data_layer.common.relevance.query.focus import (
            acquire_relevance_completed_focus,
        )

        return acquire_relevance_completed_focus(self, request, dialect="postgresql")

    def relevance_query_authority_facts(self, request):
        from branespace.data_layer.common.relevance.query.authority import (
            acquire_relevance_query_authority,
        )

        return acquire_relevance_query_authority(self, request, dialect="postgresql")

    def permission_admission_facts(self, request):
        from branespace.data_layer.common.transactions.fact_readers import (
            acquire_permission_admission,
        )

        return acquire_permission_admission(self, request, dialect="postgresql")

    def model_run_admission_facts(self, request, locator):
        from branespace.data_layer.common.agent_custody.terminal.validation import (
            read_model_run_admission,
        )

        return read_model_run_admission(self, request, locator, dialect="postgresql")

    def scoped_admission_facts(self, request):
        from branespace.data_layer.common.transactions.fact_readers import acquire_scoped_admission

        return acquire_scoped_admission(self, request, dialect="postgresql")

    def conversation_source_read_facts(self, request, sources):
        from branespace.data_layer.common.agent_custody.context_currentness.conversation import (
            read_conversation_sources,
        )

        from .session import _CONTEXT_GRAPH

        return read_conversation_sources(self, request, sources, adapter=_CONTEXT_GRAPH)

    def host_runtime_changes(self, history, cursor):
        from branespace.data_layer.common.transactions.fact_readers import host_runtime_changes

        return host_runtime_changes(self, history, cursor, dialect="postgresql")

    def host_preparation_frontiers(self, history, frontiers):
        from branespace.data_layer.common.transactions.fact_readers import (
            host_preparation_frontiers,
        )

        return host_preparation_frontiers(self, history, frontiers, dialect="postgresql")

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
            dialect="postgresql",
            graph_adapter=_CONTEXT_GRAPH,
        )

    def model_disclosure_facts(self, request, context):
        from branespace.data_layer.common.agent_custody.context_currentness.disclosure import (
            acquire_model_disclosure,
        )

        from .session import _CONTEXT_GRAPH

        return acquire_model_disclosure(
            self, request, context, dialect="postgresql", graph_adapter=_CONTEXT_GRAPH
        )

    def read_committed_tool_receipt(self, history, identity, *, approval):
        from branespace.data_layer.common.agent_custody.tool_invocations.readback import (
            read_committed_tool_receipt,
        )

        return read_committed_tool_receipt(
            self, history, identity, approval=approval, dialect="postgresql"
        )

    def function_tool_currentness_facts(self, request):
        from branespace.data_layer.common.agent_custody.currentness.read import (
            acquire_function_tool_currentness,
        )

        from .session import _CONTEXT_GRAPH, _INVOCATION_GRAPH

        return acquire_function_tool_currentness(
            self,
            request,
            dialect="postgresql",
            graph_adapter=_INVOCATION_GRAPH,
            context_graph_adapter=_CONTEXT_GRAPH,
        )

    def agent_work_availability(self, *, due_at):
        from branespace.data_layer.common.agent_custody.availability.read import (
            agent_work_availability,
        )

        return agent_work_availability(self, dialect="postgresql", due_at=due_at)

    def pending_input_work_available(self):
        from branespace.data_layer.common.agent_custody.availability.read import (
            pending_input_work_available,
        )

        return pending_input_work_available(self, dialect="postgresql")

    def queued_turn_work_available(self):
        from branespace.data_layer.common.agent_custody.availability.read import (
            queued_turn_work_available,
        )

        return queued_turn_work_available(self, dialect="postgresql")

    def scheduler_work_availability(self, *, due_at):
        from branespace.data_layer.common.agent_custody.scheduling.availability import read_work

        return read_work(self, dialect="postgresql", due_at=due_at)

    def oauth_resource_session(self, *, expected_history):
        from branespace.data_layer.common.authorization_journal.resource.closed import (
            resource_read_session,
        )

        return resource_read_session(self, expected_history=expected_history)

    def _resource_read_phase(self, *, expected_history):
        from branespace.data_layer.postgresql.transactions.fixed_reads import resource_phase

        return resource_phase(self, expected_history=expected_history)

    def oauth_refresh_session(self, *, readonly=False, wait_for_locks=True, expected_history=None):
        from branespace.data_layer.common.authorization_journal.phase.ownership import (
            logical_refresh_session,
            pinned_provider,
        )

        from .closed_refresh import refresh_session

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
        from branespace.data_layer.common.authorization_journal.phase.ownership import (
            pinned_provider,
        )

        from .closed_refresh import confirmation_reader

        return confirmation_reader(pinned_provider(self, expected_history))

    def runtime_catalog_facts(self, *, expected_history=None):
        from branespace.data_layer.common.authorization_journal.catalog.read import read_catalog

        return read_catalog(self, dialect="postgresql", expected_history=expected_history)

    def runtime_session(self, *, readonly: bool = False):
        return self.session(readonly=readonly)

    def execute_relevance_query_command(self, command):
        from branespace.data_layer.common.relevance.query.commands import (
            execute_relevance_query_command,
        )

        return execute_relevance_query_command(self, command, dialect="postgresql")

    def execute_projection_command(self, command):
        from branespace.data_layer.common.relevance.commands.write import execute_projection_command

        return execute_projection_command(self, command, dialect="postgresql")

    def projection_operation_session(self, request, *, readonly=False, expected_history=None):
        from branespace.data_layer.common.relevance.current.phase import (
            projection_operation_session,
        )

        return projection_operation_session(
            self,
            request,
            dialect="postgresql",
            planning_readers=_PLANNING_READERS,
            readonly=readonly,
            expected_history=expected_history,
            confirmation_factory=None
            if not readonly
            else lambda history: PostgreSQLProfilePreparationChangeReader(
                self.destination,
                self.expected_store_id,
                expected_revision=self.expected_revision,
                expected_history=history,
                connection_owner=self.connection_owner,
            ),
        )

    def projection_query_session(self, **coordinates):
        from branespace.data_layer.postgresql.models.native_vector_query import (
            projection_query_session,
        )

        return projection_query_session(self, **coordinates)

    def preparation_reader(self):
        return PostgreSQLProfilePreparationChangeReader(
            self.destination,
            self.expected_store_id,
            expected_revision=self.expected_revision,
            expected_history=self.expected_history,
            connection_owner=self.connection_owner,
        )


# Original selected provider dispatch for one closed initial-preparation read.
_INITIAL_PREPARATION_PROVIDER = (
    PostgreSQLConversationProofProvider,
    tuple(
        (name, value)
        for name, value in vars(PostgreSQLConversationProofProvider).items()
        if name not in ("__dict__", "__weakref__")
    ),
)


# One shared complete submission over this provider's original participants.
_PERSONAL_SUBMISSION = SubmissionAdapter(
    "postgresql",
    PostgreSQLConversationSession,
    personal_reads=_submission_native._PERSONAL_READS,
    events=_submission_native.PostgreSQLEventStore,
    branes=_submission_native.PostgreSQLBraneStore,
    relations=_submission_native.PostgreSQLRelationStore,
    structured_content=_submission_native.PostgreSQLStructuredContentStore,
    turns=_submission_native.PostgreSQLAgentSessionTurnStore,
    personal_turns=_submission_native.PostgreSQLPersonalTurnStore,
    idempotency=_submission_native.PostgreSQLCommandIdempotencyRegistry,
    transactions=_submission_native.PostgreSQLUnitOfWork,
    conversations=_submission_native.PostgreSQLConversationMetadataStore,
    ownership=_submission_native.PostgreSQLResourceOwnershipStore,
    local_identity=_submission_native.PostgreSQLLocalIdentityStore,
    history=_submission_native.PostgreSQLHistoryReader,
    intake=_submission_native.PostgreSQLDirectIntakeGuard,
    agent_profile_presets=_submission_native.PostgreSQLSequentialAgentRunCompositionPresetStore,
)
