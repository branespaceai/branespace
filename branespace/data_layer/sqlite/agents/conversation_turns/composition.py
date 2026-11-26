"""SQLite's coherent participants for the conversation metadata boundary."""

from __future__ import annotations

import sqlite3
from contextlib import ExitStack, contextmanager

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
from branespace.data_layer.agent_custody.model_start import command as model_start_command
from branespace.data_layer.agent_custody.model_start import facts as model_start_facts
from branespace.data_layer.agent_custody.model_start import native as model_start_native
from branespace.data_layer.agent_custody.model_start.inputs import ModelClaimInputAdapter
from branespace.data_layer.agent_custody.terminal import command as terminal_command
from branespace.data_layer.agent_custody.terminal import facts as terminal_facts
from branespace.data_layer.agent_custody.terminal.model_settlement import ModelSettlementAdapter
from branespace.data_layer.agent_custody.tool_invocations.pending_inputs import PendingReviewAdapter
from branespace.data_layer.agent_custody.turns.consent_reads import ConsentReadAdapter
from branespace.data_layer.agent_custody.turns.personal_reads import PersonalTurnReadAdapter
from branespace.data_layer.relevance.planning import owned as planning_owned
from branespace.data_layer.relevance.planning.owned import planning_reader_implementations
from branespace.data_layer.relevance.query import messages as query_messages
from branespace.data_layer.sqlite.agents.artifact_approvals.store import (
    SQLiteComputerArtifactApprovalStore,
)
from branespace.data_layer.sqlite.agents.challenges.store import SQLiteSequentialRunChallengeStore
from branespace.data_layer.sqlite.agents.composition_presets.store import (
    SQLiteAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.agents.conversation_deletions.store import (
    SQLiteAgentSessionDeletionStore,
)
from branespace.data_layer.sqlite.agents.delegations.computer_operation_approvals import (
    SQLiteSequentialComputerOperationApprovalStore,
)
from branespace.data_layer.sqlite.agents.delegations.function_tool_turns import (
    SQLiteFunctionToolTurnStore,
)
from branespace.data_layer.sqlite.agents.delegations.inspection import (
    SQLiteSequentialDiagnosticReader,
)
from branespace.data_layer.sqlite.agents.delegations.store import (
    SQLiteSequentialInitializationRuntimeStore,
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.agents.delegations.tool_invocations import (
    SQLiteToolInvocationStore,
)
from branespace.data_layer.sqlite.agents.delegations.tool_operation_approvals import (
    SQLiteToolOperationApprovalStore,
)
from branespace.data_layer.sqlite.agents.delegations.tool_proposal_rejections import (
    SQLiteToolProposalRejectionStore,
)
from branespace.data_layer.sqlite.agents.native_tools.checks import SQLiteNativeToolCheckStore
from branespace.data_layer.sqlite.agents.origin_custody.store import SQLiteOriginAttemptStore
from branespace.data_layer.sqlite.agents.pending_inputs.content import (
    SQLiteManagedInputContentStore,
)
from branespace.data_layer.sqlite.agents.pending_inputs.managed import (
    SQLiteManagedPendingInputStore,
)
from branespace.data_layer.sqlite.agents.pending_inputs.personal import (
    SQLitePersonalPendingInputStore,
)
from branespace.data_layer.sqlite.agents.routing.attempts import SQLiteRoutingAttemptStore
from branespace.data_layer.sqlite.agents.routing_presets.store import SQLiteRoutingProfileStore
from branespace.data_layer.sqlite.agents.scheduling.store import SQLiteScheduleStore
from branespace.data_layer.sqlite.agents.sequential_presets.store import (
    SQLiteSequentialAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.computer_executions.sequential_operations import (
    SQLiteSequentialRunComputerExecutionStore,
)
from branespace.data_layer.sqlite.computer_executions.store import SQLiteComputerExecutionStore
from branespace.data_layer.sqlite.extensions.domain_records.session import (
    SQLiteDomainRecordFieldStore,
)
from branespace.data_layer.sqlite.extensions.domain_records.store import (
    SQLiteDomainRecordProjectionStore,
)
from branespace.data_layer.sqlite.extensions.plugin_registry_sources.store import (
    SQLitePluginRegistrySourceStore,
)
from branespace.data_layer.sqlite.extensions.plugin_settings.schema_current import (
    SQLitePluginSettingsSchemaCurrentReader,
)
from branespace.data_layer.sqlite.extensions.plugin_settings.store import SQLitePluginSettingsStore
from branespace.data_layer.sqlite.extensions.plugins.agent_activity import (
    SQLitePluginLifecycleActivityReader,
)
from branespace.data_layer.sqlite.extensions.plugins.store import SQLitePluginLifecycleStore
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.extensions.views.results import SQLitePluginViewResultStore
from branespace.data_layer.sqlite.feedback.store import SQLiteFeedbackStore
from branespace.data_layer.sqlite.governance.agent_run_policy.store import SQLiteAgentRunPolicyStore
from branespace.data_layer.sqlite.governance.authorizations.direct_invocations import (
    SQLiteDirectResourceInvocationStore,
)
from branespace.data_layer.sqlite.governance.command_idempotency.store import (
    SQLiteCommandIdempotencyRegistry,
)
from branespace.data_layer.sqlite.governance.computer_delegation_policy.store import (
    SQLiteComputerDelegationPolicyStore,
)
from branespace.data_layer.sqlite.governance.connections.oauth_client_setup import (
    SQLiteOAuthClientSetupStore,
)
from branespace.data_layer.sqlite.governance.connections.oauth_registration_selections import (
    SQLiteAuthorizationRegistrationSelectionStore,
)
from branespace.data_layer.sqlite.governance.connections.oauth_registrations import (
    SQLiteAuthorizationRegistrationStore,
)
from branespace.data_layer.sqlite.governance.connections.recipient_acceptance import (
    SQLiteRecipientAcceptanceStore,
)
from branespace.data_layer.sqlite.governance.connections.remote_catalog import (
    SQLiteCatalogOperationStore,
)
from branespace.data_layer.sqlite.governance.connections.remote_client_selections import (
    SQLiteRemoteClientSelectionStore,
)
from branespace.data_layer.sqlite.governance.connections.remote_sources import (
    SQLiteRemoteSourceStore,
)
from branespace.data_layer.sqlite.governance.connections.store import SQLiteConnectionStore
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.governance.permissions.store import SQLitePermissionGrantStore
from branespace.data_layer.sqlite.governance.remote_channels.records import (
    SQLiteRemoteChannelRecords,
)
from branespace.data_layer.sqlite.memory.corpus.store import SQLiteMemoryCorpusStore
from branespace.data_layer.sqlite.memory.embedding_target_presets.store import (
    SQLiteModelEmbeddingTargetPresetStore,
)
from branespace.data_layer.sqlite.memory.revectorizations.store import (
    SQLiteMemoryRevectorizeJobAuthorizationStore,
)
from branespace.data_layer.sqlite.operational_failures.store import SQLiteOperationalFailureStore
from branespace.data_layer.sqlite.relevance.projections.domain_record_changes import (
    SQLiteDomainRecordRelevanceChangeStore,
)
from branespace.data_layer.sqlite.relevance.projections.message_source import (
    SQLiteMessageRelevanceSource,
)
from branespace.data_layer.sqlite.relevance.projections.store import (
    SQLiteRelevanceHostProjectionCoordinationStore,
)
from branespace.data_layer.sqlite.relevance.queries.store import SQLiteRelevanceQueryOperationStore
from branespace.data_layer.sqlite.relevance.spatial_neighborhoods.store import (
    SQLiteSpatialCandidateReader,
)
from branespace.data_layer.sqlite.relevance.vectors.generations import (
    SQLiteRelevanceProjectionGenerationStore,
)
from branespace.data_layer.sqlite.relevance.vectors.journal import (
    SQLiteRelevanceProjectionJournalStore,
)
from branespace.data_layer.sqlite.relevance.vectors.records import SQLiteRecordVectorStore
from branespace.data_layer.sqlite.relevance.vectors.store import SQLiteMessageVectorStore
from branespace.data_layer.sqlite.runtime.history import SQLiteHistoryReader
from branespace.data_layer.sqlite.runtime.provider_selection import (
    require_current_session_admission,
)
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.content.store import SQLiteStructuredContentStore
from branespace.data_layer.sqlite.substrate.events.profile_preparation_changes import (
    SQLiteProfilePreparationSessionReader,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.identity.contexts import SQLiteManagedContextStore
from branespace.data_layer.sqlite.substrate.identity.local_nodes import SQLiteLocalNodeBindingStore
from branespace.data_layer.sqlite.substrate.identity.managed import SQLiteManagedIdentityStore
from branespace.data_layer.sqlite.substrate.identity.nodes import SQLiteEnrolledNodeStore
from branespace.data_layer.sqlite.substrate.identity.ownership import SQLiteResourceOwnershipStore
from branespace.data_layer.sqlite.substrate.identity.store import SQLiteLocalIdentityStore
from branespace.data_layer.sqlite.substrate.notifications.repository import (
    SQLiteNotificationRepository,
)
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.substrate.settings.response_construction_selection import (
    SQLiteResponseConstructionSelectionStore,
)
from branespace.data_layer.sqlite.substrate.settings.store import SQLiteSettingsStore
from branespace.data_layer.sqlite.substrate.work.queries import SQLiteBackgroundWorkReader
from branespace.data_layer.sqlite.transactions.admission import (
    SQLiteWriteAdmissionBusy,
    defer_unstarted_write,
)
from branespace.data_layer.sqlite.transactions.snapshots import (
    sqlite_observation_phase,
    sqlite_read_snapshot,
    sqlite_transaction_utc_timestamp,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.data_layer.transactions.admission import (
    observed_participant_history,
    participant_admission,
    require_admitted_participants,
)
from branespace.data_layer.transactions.canonical_commands import (
    ObservedBraneCommands,
    ObservedRuntimeCommands,
)
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission, CoreStorageUnavailable
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionError,
    TransactionScope,
    TransactionScopeError,
)

from .debugging import SQLiteProfileHistoryReader
from .intake import SQLiteDirectIntakeGuard
from .personal import SQLitePersonalTurnStore
from .private_metadata import SQLitePrivateConversationMetadataStore
from .sequential_revision_use import SQLiteSequentialPresetRevisionUse
from .store import SQLiteAgentSessionTurnStore


class SQLiteConversationSession(NativeContextJournalReads):
    _context_journal_dialect = "sqlite"

    def read_browser_binding(self, binding_id):
        from branespace.data_layer.sqlite.governance.local_shell_browser_bindings.store import (
            _verified_binding_by_column,
        )

        self.require_coherent_read()
        history = self.require_observed_history(self._expected_history)
        return _verified_binding_by_column(
            self._connection, "binding_id", binding_id, cutoff=history.transition_sequence or 0
        )

    def oauth_resource_reader(self):
        from branespace.data_layer.authorization_journal.phase.components import components
        from branespace.data_layer.authorization_journal.resource.observation import (
            ResourcePhaseReader,
        )

        return ResourcePhaseReader(self, components(dialect="sqlite"))

    def oauth_source_reader(self):
        """Bind native sign-in input routines to this session's captured admission."""
        from branespace.data_layer.authorization_journal.phase.components import components
        from branespace.data_layer.authorization_journal.phase.source_observation import (
            SourcePhaseReader,
        )

        return SourcePhaseReader(self, components(dialect="sqlite"))

    def oauth_refresh_reader(self):
        """Bind closed native refresh routines to this session's captured admission."""
        from branespace.data_layer.authorization_journal.phase.acquisition import RefreshPhaseReader
        from branespace.data_layer.authorization_journal.phase.components import components

        return RefreshPhaseReader(self, components(dialect="sqlite"))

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
        connection: sqlite3.Connection,
        expected_identity=None,
        expected_revision=None,
        *,
        expected_history=None,
        idle_proof=None,
        transactions=None,
    ) -> None:
        self._connection = connection
        self._expected_identity = expected_identity
        self._checked_admission = None
        self._checked_writer_state = None
        self._expected_revision = expected_revision
        self._expected_history = expected_history
        self._idle_proof = idle_proof
        self._preparation_snapshot_active = False
        self.transactions = (
            transactions if transactions is not None else SQLiteUnitOfWork(connection)
        )
        self.transactions._prompt_session = self
        self.transactions._prompt_dialect = "sqlite"
        self.agent_run_policy = SQLiteAgentRunPolicyStore(
            connection, transactions=self.transactions
        )
        self.computer_delegation_policy = SQLiteComputerDelegationPolicyStore(
            connection, transactions=self.transactions
        )
        self.response_construction_selection = SQLiteResponseConstructionSelectionStore(
            connection, transactions=self.transactions
        )
        self.history = SQLiteHistoryReader(connection, self.transactions)
        self.structured_content = SQLiteStructuredContentStore(
            connection, self.transactions, require_readable=self.require_coherent_read
        )
        self.deletions = SQLiteAgentSessionDeletionStore(connection, self.transactions)
        self.events = SQLiteEventStore(connection, transactions=self.transactions)
        self.preparation_changes = SQLiteProfilePreparationSessionReader(
            connection,
            is_snapshot_active=self._preparation_snapshot_current,
            transactions=self.transactions,
            expected_identity=expected_identity,
            expected_revision=expected_revision,
            expected_history=expected_history,
        )
        self.branes = SQLiteBraneStore(connection)
        self.relations = SQLiteRelationStore(connection, self.transactions)
        self.notifications = SQLiteNotificationRepository(connection)
        self.idempotency = SQLiteCommandIdempotencyRegistry(connection, self.transactions)
        self.origin_attempts = SQLiteOriginAttemptStore(connection, transactions=self.transactions)
        self.managed_contexts = SQLiteManagedContextStore(
            connection, transactions=self.transactions
        )
        self.local_node_bindings = SQLiteLocalNodeBindingStore(
            connection, transactions=self.transactions
        )
        self.managed_identities = SQLiteManagedIdentityStore(
            connection, transactions=self.transactions
        )
        self.local_identity = SQLiteLocalIdentityStore(connection, transactions=self.transactions)
        self.ownership = SQLiteResourceOwnershipStore(
            connection, transactions=self.transactions, local_identity=self.local_identity
        )
        self.domain_records = SQLiteDomainRecordProjectionStore(
            connection, transactions=self.transactions, ownership=self.ownership
        )
        self.record_fields = SQLiteDomainRecordFieldStore(
            connection, transactions=self.transactions, ownership=self.ownership
        )
        self.conversations = SQLitePrivateConversationMetadataStore(connection, self.ownership)
        self.turns = SQLiteAgentSessionTurnStore(connection, transactions=self.transactions)
        self.function_tool_turns = SQLiteFunctionToolTurnStore(
            connection, self.transactions, consent_reader=(self, _CONSENT_READS)
        )
        self.personal_turns = SQLitePersonalTurnStore(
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
        self.profile_history = SQLiteProfileHistoryReader(connection, self.transactions)
        self.presets = SQLiteAgentRunCompositionPresetStore(connection, self.transactions)
        self.managed_input_content = SQLiteManagedInputContentStore(
            connection,
            self.transactions,
            content=self.structured_content,
            presets=self.presets,
            require_readable=self.require_coherent_read,
        )
        self.embedding_presets = SQLiteModelEmbeddingTargetPresetStore(
            connection, transactions=self.transactions
        )
        self.sequential_presets = SQLiteSequentialAgentRunCompositionPresetStore(
            connection, transactions=self.transactions, legacy_only=True
        )
        self.agent_profile_presets = SQLiteSequentialAgentRunCompositionPresetStore(
            connection, transactions=self.transactions
        )
        self.sequential_revision_use = SQLiteSequentialPresetRevisionUse(
            connection,
            self.transactions,
            turns=self.turns,
            history=self.history,
            expected_history=expected_history,
        )
        self.computer_quarantine = SQLiteComputerExecutionStore(
            connection, transactions=self.transactions
        )
        self.computer_executions = SQLiteComputerExecutionStore(
            connection, transactions=self.transactions
        )
        self.sequential_computer_operations = SQLiteSequentialRunComputerExecutionStore(
            connection, transactions=self.transactions
        )
        self.sequential_computer_approvals = SQLiteSequentialComputerOperationApprovalStore(
            connection, transactions=self.transactions
        )
        self.sequential_challenges = SQLiteSequentialRunChallengeStore(
            connection, transactions=self.transactions
        )
        self.runtime = SQLiteRuntimeStore(connection, transactions=self.transactions)
        self.runtime_commands = ObservedRuntimeCommands(
            runtime=self.runtime,
            events=self.events,
            transactions=self.transactions,
            dialect="sqlite",
        )
        self.brane_commands = ObservedBraneCommands(
            branes=self.branes,
            relations=self.relations,
            events=self.events,
            transactions=self.transactions,
            dialect="sqlite",
            write_program=_MODEL_SETTLEMENT,
        )
        self.memory_authorizations = SQLiteMemoryRevectorizeJobAuthorizationStore(connection)
        self.background_work = SQLiteBackgroundWorkReader(
            connection, identities=self.local_identity, conversations=self.conversations
        )
        self.artifact_approvals = SQLiteComputerArtifactApprovalStore(
            connection, transactions=self.transactions
        )
        self.sequential_diagnostics = SQLiteSequentialDiagnosticReader(
            self._connection, self.transactions
        )
        self.client_setups = SQLiteOAuthClientSetupStore(self._connection, self.transactions)
        self.native_tool_checks = SQLiteNativeToolCheckStore(
            self._connection, transactions=self.transactions
        )
        self.tool_approvals = SQLiteToolOperationApprovalStore(
            connection, transactions=self.transactions
        )
        self.tool_invocations = SQLiteToolInvocationStore(
            connection, transactions=self.transactions
        )
        self.plugin_view_results = SQLitePluginViewResultStore(
            connection,
            self.transactions,
            turns=self.function_tool_turns,
            invocations=self.tool_invocations,
            conversations=self.conversations,
            events=self.events,
            branes=self.branes,
            relations=self.relations,
        )
        self.direct_resource_invocations = SQLiteDirectResourceInvocationStore(
            self._connection, transactions=self.transactions
        )
        self.catalog_operations = SQLiteCatalogOperationStore(
            connection, transactions=self.transactions
        )
        self.recipient_acceptance = SQLiteRecipientAcceptanceStore(
            connection, transactions=self.transactions
        )
        self.remote_client_selections = SQLiteRemoteClientSelectionStore(
            connection, transactions=self.transactions
        )
        self.remote_sources = SQLiteRemoteSourceStore(connection, transactions=self.transactions)
        self.tool_rejections = SQLiteToolProposalRejectionStore(
            connection, transactions=self.transactions
        )
        self.sequential_delegations = SQLiteSequentialRunDelegationStore(
            connection, transactions=self.transactions
        )
        self.plugin_activity = SQLitePluginLifecycleActivityReader(
            connection,
            self.transactions,
            turns=self.turns,
            history=self.history,
            expected_history=expected_history,
        )
        self.routing_profiles = SQLiteRoutingProfileStore(
            connection, transactions=self.transactions
        )
        self.routing_attempts = SQLiteRoutingAttemptStore(connection, self.transactions)
        self.schedules = SQLiteScheduleStore(
            connection,
            self.transactions,
            content=self.structured_content,
            models=self.managed_input_content,
            require_readable=self.require_coherent_read,
        )
        self.channel_records = SQLiteRemoteChannelRecords(connection, self.transactions)
        self.lifecycle = SQLitePluginLifecycleStore(connection)
        self.settings = SQLitePluginSettingsStore(connection)
        self.settings_registry = SQLiteSettingsStore(connection)
        self.registry_sources = SQLitePluginRegistrySourceStore(
            connection, transactions=self.transactions
        )
        self.operational_failures = SQLiteOperationalFailureStore(connection, self.transactions)
        self.relevance_projections = SQLiteRelevanceHostProjectionCoordinationStore(
            connection, transactions=self.transactions
        )
        self.relevance_queries = SQLiteRelevanceQueryOperationStore(
            connection, transactions=self.transactions
        )
        self.relevance_messages = SQLiteMessageRelevanceSource(
            connection, transactions=self.transactions
        )
        self.relevance_journal = SQLiteRelevanceProjectionJournalStore(
            connection,
            self.transactions,
            coordination=self.relevance_projections,
            require_readable=self.require_coherent_read,
        )
        self.message_vectors = SQLiteMessageVectorStore(
            connection,
            self.transactions,
            coordination=self.relevance_projections,
            require_readable=self.require_coherent_read,
        )
        self.relevance_generations = SQLiteRelevanceProjectionGenerationStore(
            connection,
            self.transactions,
            coordination=self.relevance_projections,
            journal=self.relevance_journal,
            vectors=self.message_vectors,
            require_readable=self.require_coherent_read,
        )
        self.record_vectors = SQLiteRecordVectorStore(self.message_vectors)
        self.memory_corpus = SQLiteMemoryCorpusStore(
            connection, self.transactions, require_readable=self.require_coherent_read
        )
        self.spatial_candidates = SQLiteSpatialCandidateReader(connection, ownership=self.ownership)
        self.domain_record_changes = SQLiteDomainRecordRelevanceChangeStore(connection)
        self.feedback = SQLiteFeedbackStore(connection)
        self.pending_inputs = SQLiteManagedPendingInputStore(
            connection, self.transactions, content=self.managed_input_content, turns=self.turns
        )
        self.intake = SQLiteDirectIntakeGuard(connection, self.transactions, self.pending_inputs)
        self.personal_inputs = SQLitePersonalPendingInputStore(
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
        self.permissions = SQLitePermissionGrantStore(connection, transactions=self.transactions)
        self.scoped_permissions = SQLiteScopedPermissionGrantStore(
            connection, transactions=self.transactions
        )
        self.connections = SQLiteConnectionStore(connection, transactions=self.transactions)
        self.enrolled_nodes = SQLiteEnrolledNodeStore(connection, transactions=self.transactions)

    def transaction(self):
        return self._transaction()

    @contextmanager
    def _transaction(self, *, defer_unstarted=False):
        from branespace.data_layer.sqlite.transactions.write_queue import (
            SQLiteWriterAdmissionTimeout,
        )

        try:
            with ExitStack() as lifetime:
                try:
                    scope = lifetime.enter_context(
                        self.transactions.transaction(defer_unstarted=defer_unstarted)
                    )
                except SQLiteWriterAdmissionTimeout as error:
                    if type(error) is not SQLiteWriterAdmissionTimeout:
                        raise
                    raise TransactionAdmissionBusy("Core write admission is busy.") from error
                with participant_admission(self, scope):
                    yield scope
        except BaseException:
            if self._idle_proof is not None:
                self._idle_proof.fail()
            raise

    @contextmanager
    def admission_transaction(self):
        with ExitStack() as lifetime:
            try:
                with defer_unstarted_write(self._connection):
                    scope = lifetime.enter_context(self._transaction(defer_unstarted=True))
            except SQLiteWriteAdmissionBusy as error:
                raise TransactionAdmissionBusy("Core write admission is busy.") from error
            try:
                yield scope
            except TransactionAdmissionBusy as error:
                raise TransactionError("Transaction body failed after admission.") from error

    def transaction_utc_timestamp(self, scope):
        self.require_active(scope)
        return sqlite_transaction_utc_timestamp(self._connection)

    def sequential_initialization_commands(self, *, scope, job_id, run_id):
        self.require_active(scope)
        runtime = SQLiteSequentialInitializationRuntimeStore(
            self._connection,
            job_id=job_id,
            run_id=run_id,
            transactions=self.transactions,
            scope=scope,
        )
        return ObservedRuntimeCommands(
            runtime=runtime, events=self.events, transactions=self.transactions, dialect="sqlite"
        )

    def require_active(self, scope):
        if not require_admitted_participants(self, scope):
            self.require_participants(scope)
        else:
            self.transactions._confirm_dirty_writer_participants(self, scope)

    def require_rolled_back(self, scope):
        if self.transactions._connection is not self._connection:
            raise TransactionScopeError("Rollback proof belongs to another storage session.")
        self.transactions.require_rolled_back(scope)

    def settings_schema_reader(self, resolver):
        return SQLitePluginSettingsSchemaCurrentReader(
            connection=self._connection, resolver=resolver
        )

    def authorization_ceremony_store(
        self, *, require_parents_current, require_presenter_decision, require_coordinator_start
    ):
        from branespace.data_layer.sqlite.governance.authorizations.ceremonies import (
            SQLiteAuthorizationCeremonyStore,
        )

        return SQLiteAuthorizationCeremonyStore(
            self._connection,
            transactions=self.transactions,
            require_parents_current=require_parents_current,
            require_presenter_decision=require_presenter_decision,
            require_coordinator_start=require_coordinator_start,
        )

    def registration_store(self, *, require_origin_current):
        return SQLiteAuthorizationRegistrationStore(
            self._connection,
            transactions=self.transactions,
            require_origin_current=require_origin_current,
        )

    def registration_selection_store(self, *, require_choice_current):
        return SQLiteAuthorizationRegistrationSelectionStore(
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
            self._expected_identity,
            self._expected_revision,
            self._expected_history,
        )
        if self._checked_admission != key or not self.transactions.pristine_writer(scope):
            self._checked_admission = None
            self._require_selection(scope=scope)
            self._checked_admission = key

    def _require_selection(self, *, scope=None):
        phase = self.transactions._storage_phase
        if phase is not None:
            if phase.session is not self:
                raise TransactionScopeError("Storage observation belongs to another session.")
            phase.require_scope(scope)
            return
        if any(
            value is not None
            for value in (self._expected_identity, self._expected_revision, self._expected_history)
        ):
            require_current_session_admission(
                self._connection,
                expected_identity=self._expected_identity,
                expected_revision=self._expected_revision,
                expected_history=self._expected_history,
                transactions=self.transactions,
                scope=scope,
            )

    def _require_read_participants(self):
        if self.transactions._retired:
            raise TransactionScopeError("The SQLite storage session is no longer active.")
        for participant in (
            self.sequential_diagnostics,
            self.client_setups,
            self.native_tool_checks,
            self.tool_approvals.delegations,
            self.tool_approvals.remembered,
        ):
            if participant._db is not self._connection:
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
        return planning_owned.acquire_owned_planning_fixed(
            self, request, dialect="sqlite", implementations=_PLANNING_READERS, scope=scope
        )

    def relevance_query_message_facts(self, request):
        return query_messages.read_relevance_query_messages(self, request, dialect="sqlite")

    def memory_pair_authority_facts(self, request, *, scope=None):
        return memory_authority.read_memory_pair_authority(
            self, request, dialect="sqlite", scope=scope
        )

    def memory_participant_facts(self, request, *, scope=None):
        return memory_authority.read_memory_participant_facts(
            self, request, dialect="sqlite", scope=scope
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
            self, request, scope=scope, dialect="sqlite", graph_adapter=_CONTEXT_GRAPH
        )

    def apply_context_begin(self, command, *, scope):
        return context_begin.apply_context_begin(self, command, scope=scope, dialect="sqlite")

    def prepare_context_publication(self, request, *, scope):
        return context_publication.prepare_publication(self, request, scope=scope, dialect="sqlite")

    def apply_context_publication(self, command, *, scope):
        return context_publication.apply_publication(self, command, scope=scope, dialect="sqlite")

    def apply_context_tool_sources(self, command, *, scope):
        return context_tool_sources.apply_tool_sources(self, command, scope=scope, dialect="sqlite")

    def prepare_sequential_terminal(
        self, *, job_id, run_id, delegation_id, expected_move_count, scope
    ):
        return terminal_facts.prepare_sequential_terminal(
            self,
            job_id=job_id,
            run_id=run_id,
            delegation_id=delegation_id,
            expected_move_count=expected_move_count,
            scope=scope,
            dialect="sqlite",
        )

    def read_terminal_run_receipt(self, locator, *, scope):
        from branespace.data_layer.agent_custody.terminal.validation import (
            read_terminal_run_receipt,
        )

        return read_terminal_run_receipt(self, locator, scope, dialect="sqlite")

    def apply_sequential_terminal(self, command, *, scope):
        return terminal_command.apply_sequential_terminal(self, command, scope=scope)

    def prepare_function_tool_model_start(self, *, job_id, run_id, delegation_id, scope):
        return model_start_facts.prepare_model_start(
            self,
            job_id=job_id,
            run_id=run_id,
            delegation_id=delegation_id,
            scope=scope,
            dialect="sqlite",
        )

    def apply_function_tool_model_start(self, command, *, scope):
        return model_start_command.apply_model_move(
            self, command, scope=scope, dialect="sqlite", write_program=_MODEL_SETTLEMENT
        )

    def apply_function_tool_model_settlement(self, command, *, scope):
        return _MODEL_SETTLEMENT.apply(self, command, scope=scope)

    def apply_function_tool_native_start(self, command, *, scope):
        return model_start_native.apply_native_move(self, command, scope=scope, dialect="sqlite")

    def inspect_model_move_receipt(self, request, *, scope):
        from branespace.data_layer.agent_custody.currentness.model_receipt import (
            inspect_model_receipt,
        )

        return inspect_model_receipt(self, request, scope=scope, dialect="sqlite")

    def can_observe_message_content(self, store):
        from branespace.data_layer.transactions.canonical_commands import current_message_content

        return current_message_content(self, store, dialect="sqlite")

    def observe_prompt_reads(self, *, dependency=None):
        from branespace.data_layer.transactions.observations import observe_prompt_reads

        return observe_prompt_reads(self, dialect="sqlite", dependency=dependency)

    def _observe_prompt_read_set(self, dependencies):
        from branespace.data_layer.transactions.observations import observe_prompt_read_set

        return observe_prompt_read_set(
            self,
            dialect="sqlite",
            dependencies=dependencies,
            original=_PROMPT_READ_OBSERVER,
        )

    def observe_core_writer_reads(self, *, scope):
        from branespace.data_layer.transactions.observations import observe_core_writer_reads

        return observe_core_writer_reads(self, scope=scope, dialect="sqlite")

    def require_coherent_read(self):
        self._require_read_participants()
        phase = self.transactions._storage_phase
        if phase is not None:
            if phase.session is not self:
                raise TransactionScopeError("Storage observation belongs to another session.")
            phase.require_scope(phase.scope)
            return
        if not self._connection.in_transaction:
            raise TransactionScopeError("Read joins require this session's active snapshot.")

    def observation_phase(self, acquire, confirm, *, writer=False, defer_unstarted=False):
        if type(defer_unstarted) is not bool or (defer_unstarted and not writer):
            raise TransactionScopeError("Only a writer can defer unstarted admission.")
        return sqlite_observation_phase(
            self, acquire, confirm, writer=writer, defer_unstarted=defer_unstarted
        )

    @contextmanager
    def read_snapshot(self):
        if self._idle_proof is not None:
            self._idle_proof.begin_snapshot()
        try:
            self._require_read_participants()
            with (
                sqlite_read_snapshot(self._connection, transactions=self.transactions),
                self.transactions.observed_snapshot(),
            ):
                self._require_selection()
                self._preparation_snapshot_active = True
                try:
                    yield
                    self._require_read_participants()
                    self._require_selection()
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
            dialect="sqlite",
            graph_adapter=_INVOCATION_GRAPH,
        )

    def _preparation_snapshot_current(self):
        return self._preparation_snapshot_active

    def pending_tool_approval_inputs(self, *, scope, **selectors):
        return _PENDING_REVIEW_INPUTS.open(self, scope=scope, **selectors)


_PROMPT_READ_OBSERVER = SQLiteConversationSession.observe_prompt_reads
_PROMPT_READ_SET_OBSERVER = SQLiteConversationSession._observe_prompt_read_set


_INVOCATION_GRAPH = InvocationGraphAdapter(
    "sqlite",
    SQLiteFunctionToolTurnStore,
    SQLiteAgentSessionTurnStore,
    SQLiteLocalIdentityStore,
    SQLiteSequentialRunChallengeStore,
    SQLitePersonalTurnStore,
    SQLiteHistoryReader,
    SQLiteResourceOwnershipStore,
)

_CONTEXT_GRAPH = ContextGraphAdapter(
    "sqlite",
    SQLitePersonalTurnStore,
    SQLiteAgentSessionTurnStore,
    SQLiteLocalIdentityStore,
    SQLiteHistoryReader,
    SQLiteResourceOwnershipStore,
    SQLiteBraneStore,
    SQLiteEventStore,
    SQLiteFunctionToolTurnStore,
    relation_class=SQLiteRelationStore,
    profile_class=SQLiteSequentialAgentRunCompositionPresetStore,
    model_preset_class=SQLiteAgentRunCompositionPresetStore,
)

_PERSONAL_READS = PersonalTurnReadAdapter(
    "sqlite",
    SQLitePersonalTurnStore,
    SQLiteAgentSessionTurnStore,
    SQLiteLocalIdentityStore,
    SQLiteResourceOwnershipStore,
    SQLiteHistoryReader,
)

_MODEL_SETTLEMENT = ModelSettlementAdapter(
    "sqlite",
    SQLiteRuntimeStore,
    SQLiteEventStore,
    SQLiteRelationStore,
    SQLiteBraneStore,
    SQLiteUnitOfWork,
)


_CONSENT_READS = ConsentReadAdapter(
    SQLiteConversationSession,
    SQLiteUnitOfWork,
    _INVOCATION_GRAPH,
    _PERSONAL_READS,
    SQLiteBraneStore,
    SQLiteEventStore,
    SQLiteRelationStore,
)


_PLANNING_READERS = planning_reader_implementations("sqlite")


_PENDING_REVIEW_INPUTS = PendingReviewAdapter(
    "sqlite",
    SQLiteConversationSession,
    SQLiteUnitOfWork,
    SQLiteRuntimeStore,
    SQLiteScopedPermissionGrantStore,
    SQLiteProfilePreparationSessionReader,
    SQLiteToolInvocationStore,
)


_MODEL_CLAIM_INPUTS = ModelClaimInputAdapter(
    SQLiteConversationSession,
    _INVOCATION_GRAPH,
    SQLitePersonalPendingInputStore,
    SQLiteRuntimeStore,
    SQLiteSequentialRunDelegationStore,
)

_CONTEXT_MESSAGE_GRAPHS = SQLiteConversationSession.context_message_graphs
