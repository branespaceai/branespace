"""Explicitly composed Oracle conversation proof; no default host selection."""

from __future__ import annotations

from contextlib import contextmanager

from oracledb import Connection

from branespace.data_layer.agent_custody.context_currentness import (
    conversation as conversation_reads,
)
from branespace.data_layer.agent_custody.context_currentness import (
    history_graph as history_graph_reads,
)
from branespace.data_layer.agent_custody.context_currentness import read as context_writer_reads
from branespace.data_layer.agent_custody.context_currentness import sources as context_source_reads
from branespace.data_layer.agent_custody.context_currentness.graph import ContextGraphAdapter
from branespace.data_layer.agent_custody.context_journal import begin as context_begin
from branespace.data_layer.agent_custody.context_journal import publication as context_publication
from branespace.data_layer.agent_custody.context_journal import tool_sources as context_tool_sources
from branespace.data_layer.agent_custody.context_journal.progress_reads import (
    NativeContextJournalReads,
)
from branespace.data_layer.agent_custody.currentness.invocation_graph import InvocationGraphAdapter
from branespace.data_layer.agent_custody.memory_currentness import read as memory_authority
from branespace.data_layer.agent_custody.model_start.inputs import ModelClaimInputAdapter
from branespace.data_layer.agent_custody.terminal.command import TerminalCommandAdapter
from branespace.data_layer.agent_custody.terminal.model_settlement import ModelSettlementAdapter
from branespace.data_layer.agent_custody.tool_invocations.pending_inputs import PendingReviewAdapter
from branespace.data_layer.agent_custody.turns.consent_reads import ConsentReadAdapter
from branespace.data_layer.agent_custody.turns.personal_reads import PersonalTurnReadAdapter
from branespace.data_layer.oracle.agents.conversations.debugging import OracleProfileHistoryReader
from branespace.data_layer.oracle.agents.conversations.deletions import (
    OracleAgentSessionDeletionStore,
)
from branespace.data_layer.oracle.agents.conversations.intake import OracleDirectIntakeGuard
from branespace.data_layer.oracle.agents.conversations.metadata import (
    OracleConversationMetadataStore,
)
from branespace.data_layer.oracle.agents.conversations.personal import OraclePersonalTurnStore
from branespace.data_layer.oracle.agents.conversations.turns import OracleAgentSessionTurnStore
from branespace.data_layer.oracle.agents.inputs.content import OracleManagedInputContentStore
from branespace.data_layer.oracle.agents.inputs.managed import OraclePendingInputStore
from branespace.data_layer.oracle.agents.inputs.origin import OracleOriginAttemptStore
from branespace.data_layer.oracle.agents.inputs.personal import OraclePersonalPendingInputStore
from branespace.data_layer.oracle.agents.inspection.diagnostics import (
    OracleSequentialDiagnosticReader,
)
from branespace.data_layer.oracle.agents.profiles.model_only import (
    OracleAgentRunCompositionPresetStore,
)
from branespace.data_layer.oracle.agents.profiles.revisions import OracleSequentialPresetRevisionUse
from branespace.data_layer.oracle.agents.profiles.routing import OracleRoutingProfileStore
from branespace.data_layer.oracle.agents.profiles.sequential import (
    OracleSequentialAgentRunCompositionPresetStore,
)
from branespace.data_layer.oracle.agents.routing.attempts import OracleRoutingAttemptStore
from branespace.data_layer.oracle.agents.scheduling.store import OracleScheduleStore
from branespace.data_layer.oracle.computer.approvals import OracleSequentialComputerApprovalStore
from branespace.data_layer.oracle.computer.direct_store import OracleComputerExecutionStore
from branespace.data_layer.oracle.computer.operations import OracleSequentialComputerOperationStore
from branespace.data_layer.oracle.computer.quarantine import OracleComputerQuarantineReader
from branespace.data_layer.oracle.database import mutations as terminal_mutations
from branespace.data_layer.oracle.database import statements as terminal_statements
from branespace.data_layer.oracle.database.statements import row as native_row
from branespace.data_layer.oracle.extensions.agent_activity import (
    OraclePluginLifecycleActivityReader,
)
from branespace.data_layer.oracle.extensions.domain_records import (
    OracleDomainRecordFieldStore,
    OracleDomainRecordProjectionStore,
)
from branespace.data_layer.oracle.extensions.plugin_registry_sources import (
    OraclePluginRegistrySourceStore,
)
from branespace.data_layer.oracle.extensions.plugins import OraclePluginLifecycleStore
from branespace.data_layer.oracle.extensions.preparation_changes import (
    OracleProfilePreparationSessionReader,
)
from branespace.data_layer.oracle.extensions.runtime import OracleRuntimeStore
from branespace.data_layer.oracle.extensions.settings import (
    OraclePluginSettingsSchemaCurrentReader,
    OraclePluginSettingsStore,
)
from branespace.data_layer.oracle.extensions.view_results import OraclePluginViewResultStore
from branespace.data_layer.oracle.governance.authority.commands import (
    OracleCommandIdempotencyRegistry,
)
from branespace.data_layer.oracle.governance.authority.policies import (
    OracleAgentRunPolicyStore,
    OracleComputerDelegationPolicyStore,
    OracleResponseConstructionSelectionStore,
)
from branespace.data_layer.oracle.governance.channels.records import OracleRemoteChannelRecords
from branespace.data_layer.oracle.governance.connections.store import OracleConnectionStore
from branespace.data_layer.oracle.governance.identity.contexts import OracleManagedContextStore
from branespace.data_layer.oracle.governance.identity.enrolled_nodes import OracleEnrolledNodeStore
from branespace.data_layer.oracle.governance.identity.local_identity import OracleLocalIdentityStore
from branespace.data_layer.oracle.governance.identity.local_nodes import OracleLocalNodeBindingStore
from branespace.data_layer.oracle.governance.identity.managed_identity import (
    OracleManagedIdentityStore,
)
from branespace.data_layer.oracle.governance.identity.ownership import OracleResourceOwnershipStore
from branespace.data_layer.oracle.governance.permissions.grants import OraclePermissionGrantStore
from branespace.data_layer.oracle.governance.permissions.scoped import (
    OracleScopedPermissionGrantStore,
)
from branespace.data_layer.oracle.models.embedding_presets import (
    OracleModelEmbeddingTargetPresetStore,
)
from branespace.data_layer.oracle.models.message_vectors import OracleMessageVectorStore
from branespace.data_layer.oracle.models.native_tool_checks import OracleNativeToolCheckStore
from branespace.data_layer.oracle.models.projection_generations import (
    OracleRelevanceProjectionGenerationStore,
)
from branespace.data_layer.oracle.models.projection_journal import (
    OracleRelevanceProjectionJournalStore,
)
from branespace.data_layer.oracle.models.record_vectors import OracleRecordVectorStore
from branespace.data_layer.oracle.operational_failures.store import OracleOperationalFailureStore
from branespace.data_layer.oracle.relevance.domain_record_changes import (
    OracleDomainRecordRelevanceChangeStore,
)
from branespace.data_layer.oracle.relevance.feedback import OracleFeedbackStore
from branespace.data_layer.oracle.relevance.messages import OracleMessageRelevanceSource
from branespace.data_layer.oracle.relevance.projections import (
    OracleRelevanceHostProjectionCoordinationStore,
)
from branespace.data_layer.oracle.relevance.queries import OracleRelevanceQueryOperationStore
from branespace.data_layer.oracle.relevance.spatial_candidates import OracleSpatialCandidateReader
from branespace.data_layer.oracle.runtime.history import OracleHistoryReader
from branespace.data_layer.oracle.runtime.provider_selection import (
    require_current_session_admission,
)
from branespace.data_layer.oracle.sequential.artifact_approvals import (
    OracleComputerArtifactApprovalStore,
)
from branespace.data_layer.oracle.sequential.challenges import OracleSequentialRunChallengeStore
from branespace.data_layer.oracle.sequential.delegations import OracleSequentialRunDelegationStore
from branespace.data_layer.oracle.sequential.initialization import (
    OracleSequentialInitializationRuntimeStore,
)
from branespace.data_layer.oracle.sequential.turn_binding import OracleFunctionToolTurnStore
from branespace.data_layer.oracle.substrate.branes import OracleBraneStore
from branespace.data_layer.oracle.substrate.content import OracleStructuredContentStore
from branespace.data_layer.oracle.substrate.events import OracleEventStore
from branespace.data_layer.oracle.substrate.memory_corpus import OracleMemoryCorpusStore
from branespace.data_layer.oracle.substrate.memory_jobs import (
    OracleMemoryRevectorizeJobAuthorizationStore,
)
from branespace.data_layer.oracle.substrate.notifications import OracleNotificationRepository
from branespace.data_layer.oracle.substrate.relations import OracleRelationStore
from branespace.data_layer.oracle.substrate.settings import OracleSettingsStore
from branespace.data_layer.oracle.substrate.work import OracleBackgroundWorkReader
from branespace.data_layer.oracle.tools.approvals import OracleToolOperationApprovalStore
from branespace.data_layer.oracle.tools.catalog_operations import OracleCatalogOperationStore
from branespace.data_layer.oracle.tools.direct_invocations import (
    OracleDirectResourceInvocationStore,
)
from branespace.data_layer.oracle.tools.invocations import OracleToolInvocationStore
from branespace.data_layer.oracle.tools.recipient_acceptance import OracleRecipientAcceptanceStore
from branespace.data_layer.oracle.tools.registration_selections import (
    OracleAuthorizationRegistrationSelectionStore,
)
from branespace.data_layer.oracle.tools.registrations import (
    OracleAuthorizationRegistrationStore,
    OracleOAuthClientSetupStore,
)
from branespace.data_layer.oracle.tools.rejections import OracleToolProposalRejectionStore
from branespace.data_layer.oracle.tools.remote_client_selections import (
    OracleRemoteClientSelectionStore,
)
from branespace.data_layer.oracle.tools.remote_sources import OracleRemoteSourceStore
from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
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


class OracleConversationSession(NativeContextJournalReads):
    _context_journal_dialect = "oracle"

    def read_browser_binding(self, binding_id):
        from branespace.data_layer.oracle.governance.identity.browser_bindings import (
            _verified_binding_by_column,
        )

        self.require_coherent_read()
        history = self.require_observed_history(self._expected_history)
        if history.history_id != history.identity.history_id:
            raise CoreStorageUnavailable("Restored browser authority is not admitted.")
        return _verified_binding_by_column(
            self._connection, self.transactions, "binding_id", binding_id
        )

    def oauth_resource_reader(self):
        from branespace.data_layer.authorization_journal.phase.components import components
        from branespace.data_layer.authorization_journal.resource.observation import (
            ResourcePhaseReader,
        )

        return ResourcePhaseReader(self, components(dialect="oracle"))

    def oauth_source_reader(self):
        """Bind native sign-in input routines to this session's captured admission."""
        from branespace.data_layer.authorization_journal.phase.components import components
        from branespace.data_layer.authorization_journal.phase.source_observation import (
            SourcePhaseReader,
        )

        return SourcePhaseReader(self, components(dialect="oracle"))

    def oauth_refresh_reader(self):
        """Bind closed native refresh routines to this session's captured admission."""
        from branespace.data_layer.authorization_journal.phase.acquisition import RefreshPhaseReader
        from branespace.data_layer.authorization_journal.phase.components import components

        return RefreshPhaseReader(self, components(dialect="oracle"))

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
        readonly=False,
        wait_for_locks=True,
    ) -> None:
        self._connection = connection
        self._idle_proof = idle_proof
        self._preparation_snapshot_active = False
        self.transactions = OracleUnitOfWork(
            connection, readonly=readonly, wait_for_locks=wait_for_locks
        )
        self.transactions._prompt_session = self
        self.transactions._prompt_dialect = "oracle"
        self.agent_run_policy = OracleAgentRunPolicyStore(
            connection, transactions=self.transactions
        )
        self.computer_delegation_policy = OracleComputerDelegationPolicyStore(
            connection, transactions=self.transactions
        )
        self.response_construction_selection = OracleResponseConstructionSelectionStore(
            connection, transactions=self.transactions
        )
        self._expected_store_id = expected_store_id
        self._expected_history = expected_history
        self._expected_revision = expected_revision
        self._checked_admission = None
        self.history = OracleHistoryReader(
            connection, self.transactions, expected_store_id=expected_store_id
        )
        self.deletions = OracleAgentSessionDeletionStore(connection, self.transactions)
        self.events = OracleEventStore(connection, self.transactions)
        self.preparation_changes = OracleProfilePreparationSessionReader(
            connection,
            expected_store_id,
            is_snapshot_active=self._preparation_snapshot_current,
            transactions=self.transactions,
            expected_revision=expected_revision,
            expected_history=expected_history,
        )
        self.branes = OracleBraneStore(connection, self.transactions)
        self.structured_content = OracleStructuredContentStore(
            connection, self.transactions, require_readable=self.require_coherent_read
        )
        self.relations = OracleRelationStore(connection, self.transactions)
        self.notifications = OracleNotificationRepository(connection, self.transactions)
        self.idempotency = OracleCommandIdempotencyRegistry(connection, self.transactions)
        self.local_identity = OracleLocalIdentityStore(connection, transactions=self.transactions)
        self.ownership = OracleResourceOwnershipStore(
            connection, self.transactions, local_identity=self.local_identity
        )
        self.domain_records = OracleDomainRecordProjectionStore(
            connection, transactions=self.transactions, ownership=self.ownership
        )
        self.record_fields = OracleDomainRecordFieldStore(
            connection, transactions=self.transactions, ownership=self.ownership
        )
        self.origin_attempts = OracleOriginAttemptStore(connection, transactions=self.transactions)
        self.managed_contexts = OracleManagedContextStore(
            connection, transactions=self.transactions
        )
        self.local_node_bindings = OracleLocalNodeBindingStore(
            connection, transactions=self.transactions
        )
        self.managed_identities = OracleManagedIdentityStore(
            connection, transactions=self.transactions
        )
        self.conversations = OracleConversationMetadataStore(
            connection, self.transactions, self.ownership
        )
        self.turns = OracleAgentSessionTurnStore(
            connection,
            self.transactions,
            self.conversations,
            history=self.history,
            expected_history=expected_history,
        )
        self.personal_turns = OraclePersonalTurnStore(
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
        self.profile_history = OracleProfileHistoryReader(connection, self.transactions)
        self.presets = OracleAgentRunCompositionPresetStore(connection, self.transactions)
        self.managed_input_content = OracleManagedInputContentStore(
            connection,
            self.transactions,
            content=self.structured_content,
            presets=self.presets,
            require_readable=self.require_coherent_read,
        )
        self.embedding_presets = OracleModelEmbeddingTargetPresetStore(
            connection, self.transactions
        )
        self.sequential_presets = OracleSequentialAgentRunCompositionPresetStore(
            connection, self.transactions, legacy_only=True
        )
        self.agent_profile_presets = OracleSequentialAgentRunCompositionPresetStore(
            connection, self.transactions
        )
        self.sequential_revision_use = OracleSequentialPresetRevisionUse(
            connection,
            self.transactions,
            turns=self.turns,
            history=self.history,
            expected_history=expected_history,
        )
        self.computer_quarantine = OracleComputerQuarantineReader(connection, self.transactions)
        self.computer_executions = OracleComputerExecutionStore(
            connection, transactions=self.transactions
        )
        self.sequential_challenges = OracleSequentialRunChallengeStore(
            connection, transactions=self.transactions
        )
        self.function_tool_turns = OracleFunctionToolTurnStore(
            connection,
            self.transactions,
            turns=self.turns,
            events=self.events,
            branes=self.branes,
            relations=self.relations,
            challenges=self.sequential_challenges,
            consent_reader=(self, _CONSENT_READS),
        )
        self.runtime = OracleRuntimeStore(connection, self.transactions)
        self.runtime_commands = ObservedRuntimeCommands(
            runtime=self.runtime,
            events=self.events,
            transactions=self.transactions,
            dialect="oracle",
        )
        self.brane_commands = ObservedBraneCommands(
            branes=self.branes,
            relations=self.relations,
            events=self.events,
            transactions=self.transactions,
            dialect="oracle",
            write_program=_MODEL_SETTLEMENT,
        )
        self.memory_authorizations = OracleMemoryRevectorizeJobAuthorizationStore(
            connection, self.transactions
        )
        self.artifact_approvals = OracleComputerArtifactApprovalStore(
            connection,
            self.transactions,
            events=self.events,
            branes=self.branes,
            history=self.history,
            expected_history=expected_history,
        )
        self.sequential_diagnostics = OracleSequentialDiagnosticReader(
            self._connection, self.transactions
        )
        self.client_setups = OracleOAuthClientSetupStore(self._connection, self.transactions)
        self.native_tool_checks = OracleNativeToolCheckStore(
            self._connection, transactions=self.transactions
        )
        self.tool_approvals = OracleToolOperationApprovalStore(
            connection, transactions=self.transactions
        )
        self.tool_invocations = OracleToolInvocationStore(
            connection, transactions=self.transactions
        )
        self.plugin_view_results = OraclePluginViewResultStore(
            connection,
            self.transactions,
            turns=self.function_tool_turns,
            invocations=self.tool_invocations,
            conversations=self.conversations,
            events=self.events,
            branes=self.branes,
            relations=self.relations,
        )
        self.direct_resource_invocations = OracleDirectResourceInvocationStore(
            self._connection, transactions=self.transactions
        )
        self.catalog_operations = OracleCatalogOperationStore(
            connection, transactions=self.transactions
        )
        self.recipient_acceptance = OracleRecipientAcceptanceStore(
            connection, transactions=self.transactions
        )
        self.remote_client_selections = OracleRemoteClientSelectionStore(
            connection, transactions=self.transactions
        )
        self.remote_sources = OracleRemoteSourceStore(connection, transactions=self.transactions)
        self.tool_rejections = OracleToolProposalRejectionStore(
            connection, transactions=self.transactions
        )
        self.sequential_delegations = OracleSequentialRunDelegationStore(
            connection, transactions=self.transactions
        )
        self.sequential_computer_operations = OracleSequentialComputerOperationStore(
            connection,
            self.transactions,
            delegations=self.sequential_delegations,
            runtime=self.runtime,
            events=self.events,
            history=self.history,
            expected_history=expected_history,
        )
        self.sequential_computer_approvals = OracleSequentialComputerApprovalStore(
            connection,
            self.transactions,
            delegations=self.sequential_delegations,
            quarantine=self.computer_quarantine,
            history=self.history,
            expected_history=expected_history,
        )
        self.plugin_activity = OraclePluginLifecycleActivityReader(
            connection,
            self.transactions,
            turns=self.turns,
            history=self.history,
            expected_history=expected_history,
        )
        self.routing_profiles = OracleRoutingProfileStore(connection, self.transactions)
        self.routing_attempts = OracleRoutingAttemptStore(connection, self.transactions)
        self.schedules = OracleScheduleStore(
            connection,
            self.transactions,
            content=self.structured_content,
            models=self.managed_input_content,
            require_readable=self.require_coherent_read,
        )
        self.channel_records = OracleRemoteChannelRecords(connection, self.transactions)
        self.lifecycle = OraclePluginLifecycleStore(connection, self.transactions)
        self.settings = OraclePluginSettingsStore(connection, self.transactions)
        self.settings_registry = OracleSettingsStore(connection, self.transactions)
        self.registry_sources = OraclePluginRegistrySourceStore(connection, self.transactions)
        self.operational_failures = OracleOperationalFailureStore(connection, self.transactions)
        self.relevance_projections = OracleRelevanceHostProjectionCoordinationStore(
            connection, transactions=self.transactions
        )
        self.background_work = OracleBackgroundWorkReader(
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
        self.relevance_queries = OracleRelevanceQueryOperationStore(connection, self.transactions)
        self.relevance_messages = OracleMessageRelevanceSource(
            connection, transactions=self.transactions
        )
        self.relevance_journal = OracleRelevanceProjectionJournalStore(
            connection,
            self.transactions,
            coordination=self.relevance_projections,
            require_readable=self.require_coherent_read,
        )
        self.relevance_generations = OracleRelevanceProjectionGenerationStore(
            connection,
            self.transactions,
            coordination=self.relevance_projections,
            journal=self.relevance_journal,
            require_readable=self.require_coherent_read,
        )
        self.message_vectors = OracleMessageVectorStore(
            connection,
            self.transactions,
            coordination=self.relevance_projections,
            generations=self.relevance_generations,
            require_readable=self.require_coherent_read,
        )
        self.record_vectors = OracleRecordVectorStore(self.message_vectors)
        self.memory_corpus = OracleMemoryCorpusStore(
            connection, self.transactions, require_readable=self.require_coherent_read
        )
        self.spatial_candidates = OracleSpatialCandidateReader(connection, ownership=self.ownership)
        self.domain_record_changes = OracleDomainRecordRelevanceChangeStore(connection)
        self.feedback = OracleFeedbackStore(connection, self.transactions)
        self.pending_inputs = OraclePendingInputStore(
            connection,
            self.transactions,
            content=self.managed_input_content,
            turns=self.turns,
            history=self.history,
            expected_history=expected_history,
        )
        self.intake = OracleDirectIntakeGuard(connection, self.transactions, self.pending_inputs)
        self.personal_inputs = OraclePersonalPendingInputStore(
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
        self.permissions = OraclePermissionGrantStore(connection, self.transactions)
        self.scoped_permissions = OracleScopedPermissionGrantStore(connection, self.transactions)
        self.connections = OracleConnectionStore(connection, self.transactions)
        self.enrolled_nodes = OracleEnrolledNodeStore(connection, transactions=self.transactions)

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
        return native_row(
            self._connection,
            'SELECT TO_CHAR(SYS_EXTRACT_UTC(SYSTIMESTAMP), \'YYYY-MM-DD"T"HH24:MI:SS"Z"\') AS value FROM dual',
        )["value"]

    def sequential_initialization_commands(self, *, scope, job_id, run_id):
        self.require_active(scope)
        runtime = OracleSequentialInitializationRuntimeStore(
            self._connection,
            transactions=self.transactions,
            scope=scope,
            job_id=job_id,
            run_id=run_id,
        )
        return ObservedRuntimeCommands(
            runtime=runtime, events=self.events, transactions=self.transactions, dialect="oracle"
        )

    def require_active(self, scope):
        if not require_admitted_participants(self, scope):
            self.require_participants(scope)

    def require_rolled_back(self, scope):
        if self.transactions._connection is not self._connection:
            raise TransactionScopeError("Rollback proof belongs to another storage session.")
        self.transactions.require_rolled_back(scope)

    def settings_schema_reader(self, resolver):
        return OraclePluginSettingsSchemaCurrentReader(
            connection=self._connection, transactions=self.transactions, resolver=resolver
        )

    def authorization_ceremony_store(
        self, *, require_parents_current, require_presenter_decision, require_coordinator_start
    ):
        from branespace.data_layer.oracle.tools.authorization_ceremonies import (
            OracleAuthorizationCeremonyStore,
        )

        return OracleAuthorizationCeremonyStore(
            self._connection,
            transactions=self.transactions,
            require_parents_current=require_parents_current,
            require_presenter_decision=require_presenter_decision,
            require_coordinator_start=require_coordinator_start,
        )

    def registration_store(self, *, require_origin_current):
        return OracleAuthorizationRegistrationStore(
            self._connection,
            transactions=self.transactions,
            require_origin_current=require_origin_current,
        )

    def registration_selection_store(self, *, require_choice_current):
        return OracleAuthorizationRegistrationSelectionStore(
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
            expected_store_id=self._expected_store_id,
            expected_revision=self._expected_revision,
            expected_history=self._expected_history,
            transactions=self.transactions,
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

    def projection_planning_fixed_facts(self, request, *, scope=None):
        from branespace.data_layer.relevance.planning.owned import acquire_owned_planning_fixed

        return acquire_owned_planning_fixed(
            self, request, dialect="oracle", implementations=_PLANNING_READERS, scope=scope
        )

    def relevance_query_message_facts(self, request):
        from branespace.data_layer.relevance.query.messages import read_relevance_query_messages

        return read_relevance_query_messages(self, request, dialect="oracle")

    def memory_pair_authority_facts(self, request, *, scope=None):
        return memory_authority.read_memory_pair_authority(
            self, request, dialect="oracle", scope=scope
        )

    def memory_participant_facts(self, request, *, scope=None):
        return memory_authority.read_memory_participant_facts(
            self, request, dialect="oracle", scope=scope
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
            self, request, scope=scope, dialect="oracle", graph_adapter=_CONTEXT_GRAPH
        )

    def apply_context_begin(self, command, *, scope):
        return context_begin.apply_context_begin(self, command, scope=scope, dialect="oracle")

    def prepare_context_publication(self, request, *, scope):
        return context_publication.prepare_publication(self, request, scope=scope, dialect="oracle")

    def apply_context_publication(self, command, *, scope):
        return context_publication.apply_publication(self, command, scope=scope, dialect="oracle")

    def apply_context_tool_sources(self, command, *, scope):
        return context_tool_sources.apply_tool_sources(self, command, scope=scope, dialect="oracle")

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
            dialect="oracle",
        )

    def read_terminal_run_receipt(self, locator, *, scope):
        from branespace.data_layer.agent_custody.terminal.validation import (
            read_terminal_run_receipt,
        )

        return read_terminal_run_receipt(self, locator, scope, dialect="oracle")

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
            dialect="oracle",
        )

    def apply_function_tool_model_start(self, command, *, scope):
        from branespace.data_layer.agent_custody.model_start.command import apply_model_move

        return apply_model_move(
            self, command, scope=scope, dialect="oracle", write_program=_MODEL_SETTLEMENT
        )

    def apply_function_tool_model_settlement(self, command, *, scope):
        return _MODEL_SETTLEMENT.apply(self, command, scope=scope)

    def apply_function_tool_native_start(self, command, *, scope):
        from branespace.data_layer.agent_custody.model_start.native import apply_native_move

        return apply_native_move(self, command, scope=scope, dialect="oracle")

    def inspect_model_move_receipt(self, request, *, scope):
        from branespace.data_layer.agent_custody.currentness.model_receipt import (
            inspect_model_receipt,
        )

        return inspect_model_receipt(self, request, scope=scope, dialect="oracle")

    def can_observe_message_content(self, store):
        from branespace.data_layer.transactions.canonical_commands import current_message_content

        return current_message_content(self, store, dialect="oracle")

    def observe_prompt_reads(self, *, dependency=None):
        from branespace.data_layer.transactions.observations import observe_prompt_reads

        return observe_prompt_reads(self, dialect="oracle", dependency=dependency)

    def _observe_prompt_read_set(self, dependencies):
        from branespace.data_layer.transactions.observations import observe_prompt_read_set

        return observe_prompt_read_set(
            self,
            dialect="oracle",
            dependencies=dependencies,
            original=_PROMPT_READ_OBSERVER,
        )

    def observe_core_writer_reads(self, *, scope):
        from branespace.data_layer.transactions.observations import observe_core_writer_reads

        return observe_core_writer_reads(self, scope=scope, dialect="oracle")

    def require_coherent_read(self):
        from branespace.data_layer.oracle.database.snapshots import authority_snapshot

        self._require_read_participants()
        phase = self.transactions._storage_phase
        if phase is not None:
            if phase.session is not self:
                raise TransactionScopeError("Storage observation belongs to another session.")
            phase.require_scope(phase.scope)
            return
        self.transactions.require_readable(self._connection)
        with authority_snapshot(self._connection, self.transactions):
            pass

    def observation_phase(self, acquire, confirm, *, writer=False, defer_unstarted=False):
        from functools import partial

        if type(defer_unstarted) is not bool or (defer_unstarted and not writer):
            raise TransactionScopeError("Only a writer can defer unstarted admission.")
        from branespace.data_layer.transactions.phase import native_observation_phase

        return native_observation_phase(
            self,
            acquire,
            confirm,
            writer=writer,
            boundary=(
                partial(self.transactions.transaction, defer_unstarted=True)
                if defer_unstarted
                else self.transactions.transaction
            )
            if writer
            else self.transactions.read_snapshot,
            read_active=lambda: self.transactions._reading,
            write_active=self.transactions.require_active,
        )

    @contextmanager
    def read_snapshot(self):
        if self._idle_proof is not None:
            self._idle_proof.begin_snapshot()
        try:
            self._require_read_participants()
            with self.transactions.read_snapshot():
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
            dialect="oracle",
            graph_adapter=_INVOCATION_GRAPH,
        )

    def _preparation_snapshot_current(self):
        return self._preparation_snapshot_active

    def pending_tool_approval_inputs(self, *, scope, **selectors):
        return _PENDING_REVIEW_INPUTS.open(self, scope=scope, **selectors)


_PROMPT_READ_OBSERVER = OracleConversationSession.observe_prompt_reads
_PROMPT_READ_SET_OBSERVER = OracleConversationSession._observe_prompt_read_set


_INVOCATION_GRAPH = InvocationGraphAdapter(
    "oracle",
    OracleFunctionToolTurnStore,
    OracleAgentSessionTurnStore,
    OracleLocalIdentityStore,
    OracleSequentialRunChallengeStore,
    OraclePersonalTurnStore,
    OracleHistoryReader,
    OracleResourceOwnershipStore,
)

_CONTEXT_GRAPH = ContextGraphAdapter(
    "oracle",
    OraclePersonalTurnStore,
    OracleAgentSessionTurnStore,
    OracleLocalIdentityStore,
    OracleHistoryReader,
    OracleResourceOwnershipStore,
    OracleBraneStore,
    OracleEventStore,
    OracleFunctionToolTurnStore,
    relation_class=OracleRelationStore,
    profile_class=OracleSequentialAgentRunCompositionPresetStore,
    model_preset_class=OracleAgentRunCompositionPresetStore,
)

_PERSONAL_READS = PersonalTurnReadAdapter(
    "oracle",
    OraclePersonalTurnStore,
    OracleAgentSessionTurnStore,
    OracleLocalIdentityStore,
    OracleResourceOwnershipStore,
    OracleHistoryReader,
)

_TERMINAL_COMMAND = TerminalCommandAdapter(
    OracleRuntimeStore,
    OracleEventStore,
    OracleSequentialRunDelegationStore,
    OracleUnitOfWork,
    native_helpers=(terminal_mutations, terminal_statements),
)

_MODEL_SETTLEMENT = ModelSettlementAdapter(
    "oracle",
    OracleRuntimeStore,
    OracleEventStore,
    OracleRelationStore,
    OracleBraneStore,
    OracleUnitOfWork,
)


_CONSENT_READS = ConsentReadAdapter(
    OracleConversationSession,
    OracleUnitOfWork,
    _INVOCATION_GRAPH,
    _PERSONAL_READS,
    OracleBraneStore,
    OracleEventStore,
    OracleRelationStore,
)


_PLANNING_READERS = planning_reader_implementations("oracle")


_PENDING_REVIEW_INPUTS = PendingReviewAdapter(
    "oracle",
    OracleConversationSession,
    OracleUnitOfWork,
    OracleRuntimeStore,
    OracleScopedPermissionGrantStore,
    OracleProfilePreparationSessionReader,
    OracleToolInvocationStore,
)


_MODEL_CLAIM_INPUTS = ModelClaimInputAdapter(
    OracleConversationSession,
    _INVOCATION_GRAPH,
    OraclePersonalPendingInputStore,
    OracleRuntimeStore,
    OracleSequentialRunDelegationStore,
)

_CONTEXT_MESSAGE_GRAPHS = OracleConversationSession.context_message_graphs
