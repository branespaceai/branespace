"""Explicitly composed PostgreSQL conversation proof; no default host selection."""

from __future__ import annotations

from contextlib import contextmanager

from psycopg import Connection
from psycopg.pq import TransactionStatus

from branespace.data_layer.agent_custody.context_currentness import (
    conversation as conversation_reads,
)
from branespace.data_layer.agent_custody.context_currentness import (
    history_graph as history_graph_reads,
)
from branespace.data_layer.agent_custody.context_currentness import read as context_writer_reads
from branespace.data_layer.agent_custody.context_currentness import sources as context_source_reads
from branespace.data_layer.agent_custody.context_journal import begin as context_begin
from branespace.data_layer.agent_custody.context_journal import publication as context_publication
from branespace.data_layer.agent_custody.context_journal import tool_sources as context_tool_sources
from branespace.data_layer.agent_custody.context_journal.progress_reads import (
    NativeContextJournalReads,
)
from branespace.data_layer.agent_custody.memory_currentness import read as memory_authority
from branespace.data_layer.agent_custody.model_start.inputs import ModelClaimInputAdapter
from branespace.data_layer.postgresql.agents.composition.adapters import (
    _CONTEXT_GRAPH,
    _INVOCATION_GRAPH,
    _MODEL_SETTLEMENT,
    _PERSONAL_READS,
    _TERMINAL_COMMAND,
    _RelevanceSessionFacts,
    conversation_adapters,
)
from branespace.data_layer.postgresql.agents.conversations.debugging import (
    PostgreSQLProfileHistoryReader,
)
from branespace.data_layer.postgresql.agents.conversations.deletions import (
    PostgreSQLAgentSessionDeletionStore,
)
from branespace.data_layer.postgresql.agents.conversations.intake import PostgreSQLDirectIntakeGuard
from branespace.data_layer.postgresql.agents.conversations.metadata import (
    PostgreSQLConversationMetadataStore,
)
from branespace.data_layer.postgresql.agents.conversations.personal import (
    PostgreSQLPersonalTurnStore,
)
from branespace.data_layer.postgresql.agents.conversations.turns import (
    PostgreSQLAgentSessionTurnStore,
)
from branespace.data_layer.postgresql.agents.inputs.content import (
    PostgreSQLManagedInputContentStore,
)
from branespace.data_layer.postgresql.agents.inputs.managed import PostgreSQLPendingInputStore
from branespace.data_layer.postgresql.agents.inputs.origin import PostgreSQLOriginAttemptStore
from branespace.data_layer.postgresql.agents.inputs.personal import (
    PostgreSQLPersonalPendingInputStore,
)
from branespace.data_layer.postgresql.agents.inspection.diagnostics import (
    PostgreSQLSequentialDiagnosticReader,
)
from branespace.data_layer.postgresql.agents.profiles.presets import (
    PostgreSQLAgentRunCompositionPresetStore,
    PostgreSQLRoutingProfileStore,
)
from branespace.data_layer.postgresql.agents.profiles.revisions import (
    PostgreSQLSequentialPresetRevisionUse,
)
from branespace.data_layer.postgresql.agents.profiles.sequential import (
    PostgreSQLSequentialAgentRunCompositionPresetStore,
)
from branespace.data_layer.postgresql.agents.routing.attempts import PostgreSQLRoutingAttemptStore
from branespace.data_layer.postgresql.agents.scheduling.store import PostgreSQLScheduleStore
from branespace.data_layer.postgresql.computer.approvals import (
    PostgreSQLSequentialComputerApprovalStore,
)
from branespace.data_layer.postgresql.computer.direct_store import PostgreSQLComputerExecutionStore
from branespace.data_layer.postgresql.computer.operations import (
    PostgreSQLSequentialComputerOperationStore,
)
from branespace.data_layer.postgresql.computer.quarantine import PostgreSQLComputerQuarantineReader
from branespace.data_layer.postgresql.extensions.agent_activity import (
    PostgreSQLPluginLifecycleActivityReader,
)
from branespace.data_layer.postgresql.extensions.domain_records import (
    PostgreSQLDomainRecordFieldStore,
    PostgreSQLDomainRecordProjectionStore,
)
from branespace.data_layer.postgresql.extensions.plugin_registry_sources import (
    PostgreSQLPluginRegistrySourceStore,
)
from branespace.data_layer.postgresql.extensions.plugins import PostgreSQLPluginLifecycleStore
from branespace.data_layer.postgresql.extensions.preparation_changes import (
    PostgreSQLProfilePreparationSessionReader,
)
from branespace.data_layer.postgresql.extensions.runtime import PostgreSQLRuntimeStore
from branespace.data_layer.postgresql.extensions.settings import (
    PostgreSQLPluginSettingsSchemaCurrentReader,
    PostgreSQLPluginSettingsStore,
)
from branespace.data_layer.postgresql.extensions.view_results import PostgreSQLPluginViewResultStore
from branespace.data_layer.postgresql.governance.channels.records import (
    PostgreSQLRemoteChannelRecords,
)
from branespace.data_layer.postgresql.governance.commands.receipts import (
    PostgreSQLCommandIdempotencyRegistry,
)
from branespace.data_layer.postgresql.governance.connections.store import PostgreSQLConnectionStore
from branespace.data_layer.postgresql.governance.identity.contexts import (
    PostgreSQLManagedContextStore,
)
from branespace.data_layer.postgresql.governance.identity.enrolled_nodes import (
    PostgreSQLEnrolledNodeStore,
)
from branespace.data_layer.postgresql.governance.identity.local_identity import (
    PostgreSQLLocalIdentityStore,
)
from branespace.data_layer.postgresql.governance.identity.local_nodes import (
    PostgreSQLLocalNodeBindingStore,
)
from branespace.data_layer.postgresql.governance.identity.managed_identity import (
    PostgreSQLManagedIdentityStore,
)
from branespace.data_layer.postgresql.governance.identity.resource_ownership import (
    PostgreSQLResourceOwnershipStore,
)
from branespace.data_layer.postgresql.governance.permissions.grants import (
    PostgreSQLPermissionGrantStore,
)
from branespace.data_layer.postgresql.governance.permissions.scoped import (
    PostgreSQLScopedPermissionGrantStore,
)
from branespace.data_layer.postgresql.models.embedding_presets import (
    PostgreSQLModelEmbeddingTargetPresetStore,
)
from branespace.data_layer.postgresql.models.message_vectors import PostgreSQLMessageVectorStore
from branespace.data_layer.postgresql.models.native_tool_checks import (
    PostgreSQLNativeToolCheckStore,
)
from branespace.data_layer.postgresql.models.projection_generations import (
    PostgreSQLRelevanceProjectionGenerationStore,
)
from branespace.data_layer.postgresql.models.projection_journal import (
    PostgreSQLRelevanceProjectionJournalStore,
)
from branespace.data_layer.postgresql.models.record_vectors import PostgreSQLRecordVectorStore
from branespace.data_layer.postgresql.operational_failures.store import (
    PostgreSQLOperationalFailureStore,
)
from branespace.data_layer.postgresql.relevance.domain_record_changes import (
    PostgreSQLDomainRecordRelevanceChangeStore,
)
from branespace.data_layer.postgresql.relevance.feedback import PostgreSQLFeedbackStore
from branespace.data_layer.postgresql.relevance.messages import PostgreSQLMessageRelevanceSource
from branespace.data_layer.postgresql.relevance.projections import (
    PostgreSQLRelevanceHostProjectionCoordinationStore,
)
from branespace.data_layer.postgresql.relevance.queries import (
    PostgreSQLRelevanceQueryOperationStore,
)
from branespace.data_layer.postgresql.relevance.spatial_candidates import (
    PostgreSQLSpatialCandidateReader,
)
from branespace.data_layer.postgresql.runtime.history import PostgreSQLHistoryReader
from branespace.data_layer.postgresql.runtime.provider_selection import (
    require_current_session_admission,
)
from branespace.data_layer.postgresql.sequential.artifact_approvals import (
    PostgreSQLComputerArtifactApprovalStore,
)
from branespace.data_layer.postgresql.sequential.challenges import (
    PostgreSQLSequentialRunChallengeStore,
)
from branespace.data_layer.postgresql.sequential.delegations import (
    PostgreSQLSequentialRunDelegationStore,
)
from branespace.data_layer.postgresql.sequential.initialization import (
    PostgreSQLSequentialInitializationRuntimeStore,
)
from branespace.data_layer.postgresql.sequential.turn_binding import PostgreSQLFunctionToolTurnStore
from branespace.data_layer.postgresql.substrate.content import PostgreSQLStructuredContentStore
from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore
from branespace.data_layer.postgresql.substrate.graph import (
    PostgreSQLBraneStore,
    PostgreSQLRelationStore,
)
from branespace.data_layer.postgresql.substrate.memory_corpus import PostgreSQLMemoryCorpusStore
from branespace.data_layer.postgresql.substrate.memory_jobs import (
    PostgreSQLMemoryRevectorizeJobAuthorizationStore,
)
from branespace.data_layer.postgresql.substrate.notifications import (
    PostgreSQLNotificationRepository,
)
from branespace.data_layer.postgresql.substrate.settings import (
    PostgreSQLAgentRunPolicyStore,
    PostgreSQLComputerDelegationPolicyStore,
    PostgreSQLResponseConstructionSelectionStore,
    PostgreSQLSettingsStore,
)
from branespace.data_layer.postgresql.substrate.work import PostgreSQLBackgroundWorkReader
from branespace.data_layer.postgresql.tools.approvals import PostgreSQLToolOperationApprovalStore
from branespace.data_layer.postgresql.tools.catalog_operations import (
    PostgreSQLCatalogOperationStore,
)
from branespace.data_layer.postgresql.tools.direct_invocations import (
    PostgreSQLDirectResourceInvocationStore,
)
from branespace.data_layer.postgresql.tools.invocations import PostgreSQLToolInvocationStore
from branespace.data_layer.postgresql.tools.recipient_acceptance import (
    PostgreSQLRecipientAcceptanceStore,
)
from branespace.data_layer.postgresql.tools.registration_selections import (
    PostgreSQLAuthorizationRegistrationSelectionStore,
)
from branespace.data_layer.postgresql.tools.registrations import (
    PostgreSQLAuthorizationRegistrationStore,
    PostgreSQLOAuthClientSetupStore,
)
from branespace.data_layer.postgresql.tools.rejections import PostgreSQLToolProposalRejectionStore
from branespace.data_layer.postgresql.tools.remote_client_selections import (
    PostgreSQLRemoteClientSelectionStore,
)
from branespace.data_layer.postgresql.tools.remote_sources import PostgreSQLRemoteSourceStore
from branespace.data_layer.postgresql.transactions.unit_of_work import (
    PostgreSQLUnitOfWork,
    postgresql_read_snapshot,
)
from branespace.data_layer.relevance.planning.owned import planning_reader_implementations
from branespace.data_layer.transactions.admission import (
    observed_participant_history,
    participant_admission,
    require_admitted_participants,
)
from branespace.data_layer.transactions.canonical_commands import (
    ObservedBraneCommands,
    ObservedRuntimeCommands,
)
from branespace.kernel.domain.substrate.storage import (
    CoreHistoryAdmission,
    CoreStorageRevision,
    CoreStorageUnavailable,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope, TransactionScopeError

from .authority_readers import SessionAuthorityReaders


class PostgreSQLConversationSession(
    SessionAuthorityReaders, _RelevanceSessionFacts, NativeContextJournalReads
):
    _context_journal_dialect = "postgresql"

    @property
    def admitted_history(self):
        return self._expected_history

    def require_observed_history(
        self, expected: CoreHistoryAdmission | None
    ) -> CoreHistoryAdmission:
        """Check an exact phase observation, or inspect history outside an owned phase."""
        phase = self.transactions._storage_phase
        if phase is None:
            if (history := observed_participant_history(self, expected)) is not None:
                return history
            return self.history.require_current(expected)
        if phase.session is not self:
            raise TransactionScopeError("Storage observation belongs to another session.")
        phase.require_scope(phase.scope)
        if type(expected) is not CoreHistoryAdmission or phase.observation.history != expected:
            raise CoreStorageUnavailable("Core history differs from its admitted history.")
        return phase.observation.history

    def __init__(
        self,
        connection: Connection,
        expected_store_id: str | None = None,
        *,
        expected_revision: CoreStorageRevision | None = None,
        expected_history: CoreHistoryAdmission | None = None,
        idle_proof=None,
        namespace_pin=None,
    ) -> None:
        self._connection = connection
        self._idle_proof = idle_proof
        self._namespace_pin = namespace_pin
        self._preparation_snapshot_active = False
        self.transactions = PostgreSQLUnitOfWork(connection, namespace_pin=namespace_pin)
        self.transactions._prompt_session = self
        self.transactions._prompt_dialect = "postgresql"
        self.agent_run_policy = PostgreSQLAgentRunPolicyStore(
            connection, transactions=self.transactions
        )
        self.computer_delegation_policy = PostgreSQLComputerDelegationPolicyStore(
            connection, transactions=self.transactions
        )
        self.response_construction_selection = PostgreSQLResponseConstructionSelectionStore(
            connection, transactions=self.transactions
        )
        self._expected_store_id = expected_store_id
        self._expected_history = expected_history
        self._expected_revision = expected_revision
        self._checked_admission = None
        self.history = PostgreSQLHistoryReader(
            connection, self.transactions, expected_store_id=expected_store_id
        )
        self.deletions = PostgreSQLAgentSessionDeletionStore(connection, self.transactions)
        self.events = PostgreSQLEventStore(connection, self.transactions)
        self.preparation_changes = PostgreSQLProfilePreparationSessionReader(
            connection,
            expected_store_id,
            is_snapshot_active=self._preparation_snapshot_current,
            transactions=self.transactions,
            expected_revision=expected_revision,
            expected_history=expected_history,
        )
        self.branes = PostgreSQLBraneStore(connection, self.transactions)
        self.structured_content = PostgreSQLStructuredContentStore(
            connection, self.transactions, require_readable=self.require_coherent_read
        )
        self.relations = PostgreSQLRelationStore(connection, self.transactions)
        self.notifications = PostgreSQLNotificationRepository(connection, self.transactions)
        self.idempotency = PostgreSQLCommandIdempotencyRegistry(connection, self.transactions)
        self.local_identity = PostgreSQLLocalIdentityStore(
            connection, transactions=self.transactions
        )
        self.ownership = PostgreSQLResourceOwnershipStore(
            connection, self.transactions, local_identity=self.local_identity
        )
        self.domain_records = PostgreSQLDomainRecordProjectionStore(
            connection, transactions=self.transactions, ownership=self.ownership
        )
        self.record_fields = PostgreSQLDomainRecordFieldStore(
            connection, transactions=self.transactions, ownership=self.ownership
        )
        self.origin_attempts = PostgreSQLOriginAttemptStore(
            connection, transactions=self.transactions
        )
        self.managed_contexts = PostgreSQLManagedContextStore(
            connection, transactions=self.transactions
        )
        self.local_node_bindings = PostgreSQLLocalNodeBindingStore(
            connection, transactions=self.transactions
        )
        self.managed_identities = PostgreSQLManagedIdentityStore(
            connection, transactions=self.transactions
        )
        self.conversations = PostgreSQLConversationMetadataStore(
            connection, self.transactions, self.ownership
        )
        self.turns = PostgreSQLAgentSessionTurnStore(
            connection,
            self.transactions,
            self.conversations,
            history=self.history,
            expected_history=expected_history,
        )
        self.personal_turns = PostgreSQLPersonalTurnStore(
            connection,
            self.transactions,
            turns=self.turns,
            identities=self.local_identity,
            ownership=self.ownership,
            history=self.history,
            no_work_proof=idle_proof,
            expected_history=expected_history,
            read_adapter=_PERSONAL_READS,
        )
        self.profile_history = PostgreSQLProfileHistoryReader(connection, self.transactions)
        self.presets = PostgreSQLAgentRunCompositionPresetStore(connection, self.transactions)
        self.managed_input_content = PostgreSQLManagedInputContentStore(
            connection,
            self.transactions,
            content=self.structured_content,
            presets=self.presets,
            require_readable=self.require_coherent_read,
        )
        self.embedding_presets = PostgreSQLModelEmbeddingTargetPresetStore(
            connection, self.transactions
        )
        self.sequential_presets = PostgreSQLSequentialAgentRunCompositionPresetStore(
            connection, self.transactions, legacy_only=True
        )
        self.agent_profile_presets = PostgreSQLSequentialAgentRunCompositionPresetStore(
            connection, self.transactions
        )
        self.sequential_revision_use = PostgreSQLSequentialPresetRevisionUse(
            connection,
            self.transactions,
            turns=self.turns,
            history=self.history,
            expected_history=expected_history,
        )
        self.computer_quarantine = PostgreSQLComputerQuarantineReader(connection, self.transactions)
        self.computer_executions = PostgreSQLComputerExecutionStore(
            connection, transactions=self.transactions
        )
        self.sequential_challenges = PostgreSQLSequentialRunChallengeStore(
            connection, transactions=self.transactions
        )
        self.function_tool_turns = PostgreSQLFunctionToolTurnStore(
            connection,
            self.transactions,
            turns=self.turns,
            events=self.events,
            branes=self.branes,
            relations=self.relations,
            challenges=self.sequential_challenges,
            consent_reader=(self, _CONSENT_READS),
        )
        self.runtime = PostgreSQLRuntimeStore(connection, self.transactions)
        self.runtime_commands = ObservedRuntimeCommands(
            runtime=self.runtime,
            events=self.events,
            transactions=self.transactions,
            dialect="postgresql",
        )
        self.brane_commands = ObservedBraneCommands(
            branes=self.branes,
            relations=self.relations,
            events=self.events,
            transactions=self.transactions,
            dialect="postgresql",
            write_program=_MODEL_SETTLEMENT,
        )
        self.memory_authorizations = PostgreSQLMemoryRevectorizeJobAuthorizationStore(
            connection, self.transactions
        )
        self.artifact_approvals = PostgreSQLComputerArtifactApprovalStore(
            connection,
            self.transactions,
            events=self.events,
            branes=self.branes,
            history=self.history,
            expected_history=expected_history,
        )
        self.sequential_diagnostics = PostgreSQLSequentialDiagnosticReader(
            self._connection, self.transactions
        )
        self.client_setups = PostgreSQLOAuthClientSetupStore(self._connection, self.transactions)
        self.native_tool_checks = PostgreSQLNativeToolCheckStore(
            self._connection, transactions=self.transactions
        )
        self.tool_approvals = PostgreSQLToolOperationApprovalStore(
            connection, transactions=self.transactions
        )
        self.tool_invocations = PostgreSQLToolInvocationStore(
            connection, transactions=self.transactions
        )
        self.plugin_view_results = PostgreSQLPluginViewResultStore(
            connection,
            self.transactions,
            turns=self.function_tool_turns,
            invocations=self.tool_invocations,
            conversations=self.conversations,
            events=self.events,
            branes=self.branes,
            relations=self.relations,
        )
        self.direct_resource_invocations = PostgreSQLDirectResourceInvocationStore(
            self._connection, transactions=self.transactions
        )
        self.catalog_operations = PostgreSQLCatalogOperationStore(
            connection, transactions=self.transactions
        )
        self.recipient_acceptance = PostgreSQLRecipientAcceptanceStore(
            connection, transactions=self.transactions
        )
        self.remote_client_selections = PostgreSQLRemoteClientSelectionStore(
            connection, transactions=self.transactions
        )
        self.remote_sources = PostgreSQLRemoteSourceStore(
            connection, transactions=self.transactions
        )
        self.tool_rejections = PostgreSQLToolProposalRejectionStore(
            connection, transactions=self.transactions
        )
        self.sequential_delegations = PostgreSQLSequentialRunDelegationStore(
            connection, transactions=self.transactions
        )
        self.sequential_computer_operations = PostgreSQLSequentialComputerOperationStore(
            connection,
            self.transactions,
            delegations=self.sequential_delegations,
            runtime=self.runtime,
            events=self.events,
            history=self.history,
            expected_history=expected_history,
        )
        self.sequential_computer_approvals = PostgreSQLSequentialComputerApprovalStore(
            connection,
            self.transactions,
            delegations=self.sequential_delegations,
            quarantine=self.computer_quarantine,
            history=self.history,
            expected_history=expected_history,
        )
        self.plugin_activity = PostgreSQLPluginLifecycleActivityReader(
            connection,
            self.transactions,
            turns=self.turns,
            history=self.history,
            expected_history=expected_history,
        )
        self.routing_profiles = PostgreSQLRoutingProfileStore(connection, self.transactions)
        self.routing_attempts = PostgreSQLRoutingAttemptStore(connection, self.transactions)
        self.schedules = PostgreSQLScheduleStore(
            connection,
            self.transactions,
            content=self.structured_content,
            models=self.managed_input_content,
            require_readable=self.require_coherent_read,
        )
        self.channel_records = PostgreSQLRemoteChannelRecords(connection, self.transactions)
        self.lifecycle = PostgreSQLPluginLifecycleStore(connection, self.transactions)
        self.settings = PostgreSQLPluginSettingsStore(connection, self.transactions)
        self.settings_registry = PostgreSQLSettingsStore(connection, self.transactions)
        self.registry_sources = PostgreSQLPluginRegistrySourceStore(connection, self.transactions)
        self.operational_failures = PostgreSQLOperationalFailureStore(connection, self.transactions)
        self.relevance_projections = PostgreSQLRelevanceHostProjectionCoordinationStore(
            connection, transactions=self.transactions
        )
        self.background_work = PostgreSQLBackgroundWorkReader(
            connection,
            self.transactions,
            turns=self.turns,
            runtime=self.runtime,
            identities=self.local_identity,
            conversations=self.conversations,
            memory_authorizations=self.memory_authorizations,
            relevance_projections=self.relevance_projections,
            idempotency=self.idempotency,
            delegations=self.sequential_delegations,
        )
        self.relevance_queries = PostgreSQLRelevanceQueryOperationStore(
            connection, self.transactions
        )
        self.relevance_messages = PostgreSQLMessageRelevanceSource(
            connection, transactions=self.transactions
        )
        self.relevance_journal = PostgreSQLRelevanceProjectionJournalStore(
            connection,
            self.transactions,
            coordination=self.relevance_projections,
            require_readable=self.require_coherent_read,
        )
        self.message_vectors = PostgreSQLMessageVectorStore(
            connection,
            self.transactions,
            coordination=self.relevance_projections,
            require_readable=self.require_coherent_read,
        )
        self.relevance_generations = PostgreSQLRelevanceProjectionGenerationStore(
            connection,
            self.transactions,
            coordination=self.relevance_projections,
            journal=self.relevance_journal,
            vectors=self.message_vectors,
            require_readable=self.require_coherent_read,
        )
        self.record_vectors = PostgreSQLRecordVectorStore(self.message_vectors)
        self.memory_corpus = PostgreSQLMemoryCorpusStore(
            connection, self.transactions, require_readable=self.require_coherent_read
        )
        self.spatial_candidates = PostgreSQLSpatialCandidateReader(
            connection, ownership=self.ownership
        )
        self.domain_record_changes = PostgreSQLDomainRecordRelevanceChangeStore(connection)
        self.feedback = PostgreSQLFeedbackStore(connection, self.transactions)
        self.pending_inputs = PostgreSQLPendingInputStore(
            connection,
            self.transactions,
            content=self.managed_input_content,
            turns=self.turns,
            history=self.history,
            expected_history=expected_history,
        )
        self.intake = PostgreSQLDirectIntakeGuard(
            connection, self.transactions, self.pending_inputs
        )
        self.personal_inputs = PostgreSQLPersonalPendingInputStore(
            connection,
            self.transactions,
            personal_turns=self.personal_turns,
            conversations=self.conversations,
            identities=self.local_identity,
            ownership=self.ownership,
            history=self.history,
            events=self.events,
            branes=self.branes,
            relations=self.relations,
            intake=self.intake,
            deletions=self.deletions,
            managed_inputs=self.pending_inputs,
            content=self.structured_content,
            models=self.managed_input_content,
            require_readable=self.require_coherent_read,
            expected_history=expected_history,
            input_prefix=None if idle_proof is None else idle_proof.inputs,
        )
        self.permissions = PostgreSQLPermissionGrantStore(connection, self.transactions)
        self.scoped_permissions = PostgreSQLScopedPermissionGrantStore(
            connection, self.transactions
        )
        self.connections = PostgreSQLConnectionStore(connection, self.transactions)
        self.enrolled_nodes = PostgreSQLEnrolledNodeStore(
            connection, transactions=self.transactions
        )

    def transaction(self):
        return self._transaction()

    def admission_transaction(self):
        return self._transaction(defer_unstarted=True)

    @contextmanager
    def _transaction(self, *, defer_unstarted=False):
        try:
            with (
                self.transactions.transaction(defer_unstarted=defer_unstarted) as scope,
                participant_admission(self, scope),
            ):
                yield scope
        except BaseException:
            if self._idle_proof is not None:
                self._idle_proof.fail()
            raise

    def transaction_utc_timestamp(self, scope):
        self.require_active(scope)
        return self._connection.execute(
            "SELECT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"') AS value"
        ).fetchone()["value"]

    def sequential_initialization_commands(self, *, scope, job_id, run_id):
        self.require_active(scope)
        runtime = PostgreSQLSequentialInitializationRuntimeStore(
            self._connection,
            transactions=self.transactions,
            scope=scope,
            job_id=job_id,
            run_id=run_id,
        )
        return ObservedRuntimeCommands(
            runtime=runtime,
            events=self.events,
            transactions=self.transactions,
            dialect="postgresql",
        )

    def require_active(self, scope):
        if not require_admitted_participants(self, scope):
            self.require_participants(scope)

    def require_rolled_back(self, scope):
        if self.transactions._connection is not self._connection:
            raise TransactionScopeError("Rollback proof belongs to another storage session.")
        self.transactions.require_rolled_back(scope)

    def settings_schema_reader(self, resolver):
        return PostgreSQLPluginSettingsSchemaCurrentReader(
            connection=self._connection, transactions=self.transactions, resolver=resolver
        )

    def authorization_ceremony_store(
        self, *, require_parents_current, require_presenter_decision, require_coordinator_start
    ):
        from branespace.data_layer.postgresql.tools.authorization_ceremonies import (
            PostgreSQLAuthorizationCeremonyStore,
        )

        return PostgreSQLAuthorizationCeremonyStore(
            self._connection,
            transactions=self.transactions,
            require_parents_current=require_parents_current,
            require_presenter_decision=require_presenter_decision,
            require_coordinator_start=require_coordinator_start,
        )

    def registration_store(self, *, require_origin_current):
        return PostgreSQLAuthorizationRegistrationStore(
            self._connection,
            transactions=self.transactions,
            require_origin_current=require_origin_current,
        )

    def registration_selection_store(self, *, require_choice_current):
        return PostgreSQLAuthorizationRegistrationSelectionStore(
            self._connection,
            transactions=self.transactions,
            require_choice_current=require_choice_current,
        )

    def require_participant_lifetime(self, scope: TransactionScope) -> None:
        """Check helper custody locally; never substitute for boundary admission."""
        self._require_read_participants()
        if self.transactions._connection is not self._connection:
            raise TransactionScopeError("Transaction owner belongs to another storage session.")
        phase = self.transactions._storage_phase
        if phase is not None:
            if phase.session is not self:
                raise TransactionScopeError("Storage observation belongs to another session.")
            phase.require_scope(scope)
        else:
            self.transactions.require_active(scope)

    def require_participants(self, scope: TransactionScope) -> None:
        # Participant identity is local; native transaction evidence belongs to
        # their shared owner, not to each repository in this inventory.
        self._require_read_participants()

        phase = self.transactions._storage_phase
        if phase is not None:
            if phase.session is not self or self.transactions._connection is not self._connection:
                raise TransactionScopeError("Storage observation belongs to another session.")
            # The phase owns the current native check. Nothing executable runs
            # between its check and this return; do not check the same owner
            # again around these local participant comparisons.
            phase.require_scope(scope)
            return
        self.transactions.require_active_for_connection(scope, connection=self._connection)
        key = (
            scope,
            self.history,
            self._expected_store_id,
            self._expected_revision,
            self._expected_history,
        )
        if self._checked_admission != key or not self.transactions.pristine_writer(scope):
            self._checked_admission = None
            self._require_current_admission()
            self._checked_admission = key

        self.transactions.require_active_for_connection(scope, connection=self._connection)

    def _require_current_admission(self):
        return require_current_session_admission(
            self._connection,
            transactions=self.transactions,
            expected_store_id=self._expected_store_id,
            expected_revision=self._expected_revision,
            expected_history=self._expected_history,
        )

    def _require_read_participants(self):
        if self.sequential_diagnostics._db is not self._connection:
            raise TransactionScopeError("Read participant belongs to another storage session.")
        if self.client_setups._db is not self._connection:
            raise TransactionScopeError("Read participant belongs to another storage session.")
        if self.native_tool_checks._db is not self._connection:
            raise TransactionScopeError("Read participant belongs to another storage session.")
        if self.tool_approvals.delegations._db is not self._connection:
            raise TransactionScopeError("Read participant belongs to another storage session.")
        if self.tool_approvals.remembered._db is not self._connection:
            raise TransactionScopeError("Read participant belongs to another storage session.")
        for participant in (
            self.history,
            self.agent_run_policy,
            self.computer_delegation_policy,
            self.response_construction_selection,
            self.deletions,
            self.preparation_changes,
            self.lifecycle,
            self.settings,
            self.settings_registry,
            self.registry_sources,
            self.operational_failures,
            self.relevance_projections,
            self.relevance_queries,
            self.relevance_messages,
            self.spatial_candidates,
            self.domain_records,
            self.record_fields,
            self.structured_content,
            self.message_vectors,
            self.record_vectors,
            self.memory_corpus,
            self.relevance_journal,
            self.relevance_generations,
            self.managed_input_content,
            self.domain_record_changes,
            self.feedback,
            self.notifications,
            self.background_work,
            self.profile_history,
            self.turns,
            self.personal_turns,
            self.function_tool_turns,
            self.presets,
            self.routing_profiles,
            self.routing_attempts,
            self.schedules,
            self.channel_records,
            self.embedding_presets,
            self.sequential_presets,
            self.agent_profile_presets,
            self.sequential_revision_use,
            self.computer_quarantine,
            self.computer_executions,
            self.sequential_computer_operations,
            self.sequential_computer_approvals,
            self.runtime,
            self.memory_authorizations,
            self.tool_approvals,
            self.artifact_approvals,
            self.tool_invocations,
            self.plugin_view_results,
            self.direct_resource_invocations,
            self.tool_rejections,
            self.remote_sources,
            self.remote_client_selections,
            self.recipient_acceptance,
            self.catalog_operations,
            self.sequential_delegations,
            self.sequential_challenges,
            self.plugin_activity,
            self.intake,
            self.pending_inputs,
            self.personal_inputs,
            self.permissions,
            self.scoped_permissions,
            self.connections,
            self.enrolled_nodes,
            self.events,
            self.branes,
            self.relations,
            self.idempotency,
            self.local_identity,
            self.managed_identities,
            self.managed_contexts,
            self.local_node_bindings,
            self.origin_attempts,
            self.conversations,
            self.ownership,
        ):
            if participant._connection is not self._connection:
                raise TransactionScopeError("Read participant belongs to another storage session.")

    def memory_pair_authority_facts(self, request, *, scope=None):
        return memory_authority.read_memory_pair_authority(
            self, request, dialect="postgresql", scope=scope
        )

    def memory_participant_facts(self, request, *, scope=None):
        return memory_authority.read_memory_participant_facts(
            self, request, dialect="postgresql", scope=scope
        )

    def history_graph_counts(self, required, selectors, expected):
        return history_graph_reads.history_graph_counts(
            self, required, selectors, expected, adapter=_CONTEXT_GRAPH
        )

    def conversation_context_owner_facts(self, request):
        return conversation_reads.current_conversation(self, request, adapter=_CONTEXT_GRAPH)

    def context_message_graphs(self, sources, *, conversation_id):
        return context_source_reads.read_source_graphs(
            self, sources, conversation_id=conversation_id, adapter=_CONTEXT_GRAPH
        )

    def context_message_material(self, sources, *, conversation_id):
        return context_source_reads.read_source_material(
            self,
            sources,
            conversation_id=conversation_id,
            adapter=_CONTEXT_GRAPH,
            graph_reader=_CONTEXT_MESSAGE_GRAPHS,
        )

    def context_currentness_facts(self, request, *, scope):
        return context_writer_reads.read_context_writer_facts(
            self, request, scope=scope, dialect="postgresql", graph_adapter=_CONTEXT_GRAPH
        )

    def apply_context_begin(self, command, *, scope):
        return context_begin.apply_context_begin(self, command, scope=scope, dialect="postgresql")

    def prepare_context_publication(self, request, *, scope):
        return context_publication.prepare_publication(
            self, request, scope=scope, dialect="postgresql"
        )

    def apply_context_publication(self, command, *, scope):
        return context_publication.apply_publication(
            self, command, scope=scope, dialect="postgresql"
        )

    def apply_context_tool_sources(self, command, *, scope):
        return context_tool_sources.apply_tool_sources(
            self, command, scope=scope, dialect="postgresql"
        )

    def prepare_sequential_terminal(
        self, *, job_id, run_id, delegation_id, expected_move_count, scope
    ):
        from branespace.data_layer.agent_custody.terminal.facts import prepare_sequential_terminal

        return prepare_sequential_terminal(
            self,
            job_id=job_id,
            run_id=run_id,
            delegation_id=delegation_id,
            expected_move_count=expected_move_count,
            scope=scope,
            dialect="postgresql",
        )

    def read_terminal_run_receipt(self, locator, *, scope):
        from branespace.data_layer.agent_custody.terminal.validation import (
            read_terminal_run_receipt,
        )

        return read_terminal_run_receipt(self, locator, scope, dialect="postgresql")

    def apply_sequential_terminal(self, command, *, scope):
        return _TERMINAL_COMMAND.apply(self, command, scope=scope)

    def prepare_function_tool_model_start(self, *, job_id, run_id, delegation_id, scope):
        from branespace.data_layer.agent_custody.model_start.facts import prepare_model_start

        return prepare_model_start(
            self,
            job_id=job_id,
            run_id=run_id,
            delegation_id=delegation_id,
            scope=scope,
            dialect="postgresql",
        )

    def apply_function_tool_model_start(self, command, *, scope):
        from branespace.data_layer.agent_custody.model_start.command import apply_model_move

        return apply_model_move(
            self, command, scope=scope, dialect="postgresql", write_program=_MODEL_SETTLEMENT
        )

    def apply_function_tool_model_settlement(self, command, *, scope):
        return _MODEL_SETTLEMENT.apply(self, command, scope=scope)

    def apply_function_tool_native_start(self, command, *, scope):
        from branespace.data_layer.agent_custody.model_start.native import apply_native_move

        return apply_native_move(self, command, scope=scope, dialect="postgresql")

    def inspect_model_move_receipt(self, request, *, scope):
        from branespace.data_layer.agent_custody.currentness.model_receipt import (
            inspect_model_receipt,
        )

        return inspect_model_receipt(self, request, scope=scope, dialect="postgresql")

    def can_observe_message_content(self, store):
        from branespace.data_layer.transactions.canonical_commands import current_message_content

        return current_message_content(self, store, dialect="postgresql")

    def observe_prompt_reads(self, *, dependency=None):
        from branespace.data_layer.transactions.observations import observe_prompt_reads

        return observe_prompt_reads(self, dialect="postgresql", dependency=dependency)

    def _observe_prompt_read_set(self, dependencies):
        from branespace.data_layer.transactions.observations import observe_prompt_read_set

        return observe_prompt_read_set(
            self,
            dialect="postgresql",
            dependencies=dependencies,
            original=_PROMPT_READ_OBSERVER,
        )

    def observe_core_writer_reads(self, *, scope):
        from branespace.data_layer.transactions.observations import observe_core_writer_reads

        return observe_core_writer_reads(self, scope=scope, dialect="postgresql")

    def require_coherent_read(self):
        from branespace.data_layer.postgresql.governance.composition.reads import authority_snapshot

        self._require_read_participants()
        phase = self.transactions._storage_phase
        if phase is not None:
            if phase.session is not self:
                raise TransactionScopeError("Storage observation belongs to another session.")
            phase.require_scope(phase.scope)
            return
        if self._connection.info.transaction_status != TransactionStatus.INTRANS:
            raise TransactionScopeError("Read joins require this session's active snapshot.")
        with authority_snapshot(self._connection, self.transactions):
            pass

    def observation_phase(self, acquire, confirm, *, writer=False, defer_unstarted=False):
        if type(defer_unstarted) is not bool or (defer_unstarted and not writer):
            raise TransactionScopeError("Only a writer can defer unstarted admission.")
        from branespace.data_layer.transactions.phase import native_observation_phase

        @contextmanager
        def read_boundary():
            with (
                postgresql_read_snapshot(self._connection, transactions=self.transactions),
                self.transactions.observed_snapshot(),
            ):
                yield

        return native_observation_phase(
            self,
            acquire,
            confirm,
            writer=writer,
            boundary=(
                (lambda: self.transactions.transaction(defer_unstarted=True))
                if defer_unstarted
                else self.transactions.transaction
            )
            if writer
            else read_boundary,
            read_active=lambda: (
                self._connection.info.transaction_status == TransactionStatus.INTRANS
            ),
            write_active=self.transactions.require_active,
        )

    @contextmanager
    def read_snapshot(self):
        if self._idle_proof is not None:
            self._idle_proof.begin_snapshot()
        try:
            self._require_read_participants()
            with (
                postgresql_read_snapshot(self._connection, transactions=self.transactions),
                self.transactions.observed_snapshot(),
            ):
                self._require_current_admission()
                self._preparation_snapshot_active = True
                try:
                    yield
                    self._require_read_participants()
                finally:
                    self._preparation_snapshot_active = False
        except BaseException:
            if self._idle_proof is not None:
                self._idle_proof.fail()
            raise
        else:
            if self._idle_proof is not None:
                self._idle_proof.settle_snapshot()

    def read_function_tool_invocation_currentness(self, request, *, scope, checkpoint=None):
        from branespace.data_layer.agent_custody.currentness.invocation import (
            read_invocation_currentness,
        )

        return read_invocation_currentness(
            self,
            request,
            scope=scope,
            checkpoint=checkpoint,
            dialect="postgresql",
            graph_adapter=_INVOCATION_GRAPH,
        )

    def _preparation_snapshot_current(self):
        return self._preparation_snapshot_active

    def pending_tool_approval_inputs(self, *, scope, **selectors):
        return _PENDING_REVIEW_INPUTS.open(self, scope=scope, **selectors)


_PROMPT_READ_OBSERVER = PostgreSQLConversationSession.observe_prompt_reads
_PROMPT_READ_SET_OBSERVER = PostgreSQLConversationSession._observe_prompt_read_set


_CONSENT_READS, _PENDING_REVIEW_INPUTS = conversation_adapters(PostgreSQLConversationSession)

_PLANNING_READERS = planning_reader_implementations("postgresql")


_MODEL_CLAIM_INPUTS = ModelClaimInputAdapter(
    PostgreSQLConversationSession,
    _INVOCATION_GRAPH,
    PostgreSQLPersonalPendingInputStore,
    PostgreSQLRuntimeStore,
    PostgreSQLSequentialRunDelegationStore,
)

_CONTEXT_MESSAGE_GRAPHS = PostgreSQLConversationSession.context_message_graphs
