"""Explicitly composed MySQL conversation proof; no default host selection."""

from __future__ import annotations

from contextlib import contextmanager

from pymysql import Connection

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
from branespace.data_layer.mysql.agents.conversations.debugging import MySQLProfileHistoryReader
from branespace.data_layer.mysql.agents.conversations.deletions import (
    MySQLAgentSessionDeletionStore,
)
from branespace.data_layer.mysql.agents.conversations.intake import MySQLDirectIntakeGuard
from branespace.data_layer.mysql.agents.conversations.metadata import MySQLConversationMetadataStore
from branespace.data_layer.mysql.agents.conversations.personal import MySQLPersonalTurnStore
from branespace.data_layer.mysql.agents.conversations.turns import MySQLAgentSessionTurnStore
from branespace.data_layer.mysql.agents.inputs.content import MySQLManagedInputContentStore
from branespace.data_layer.mysql.agents.inputs.managed import MySQLPendingInputStore
from branespace.data_layer.mysql.agents.inputs.origin import MySQLOriginAttemptStore
from branespace.data_layer.mysql.agents.inputs.personal import MySQLPersonalPendingInputStore
from branespace.data_layer.mysql.agents.inspection.diagnostics import (
    MySQLSequentialDiagnosticReader,
)
from branespace.data_layer.mysql.agents.profiles.model_only import (
    MySQLAgentRunCompositionPresetStore,
)
from branespace.data_layer.mysql.agents.profiles.revisions import MySQLSequentialPresetRevisionUse
from branespace.data_layer.mysql.agents.profiles.routing import MySQLRoutingProfileStore
from branespace.data_layer.mysql.agents.profiles.sequential import (
    MySQLSequentialAgentRunCompositionPresetStore,
)
from branespace.data_layer.mysql.agents.routing.attempts import MySQLRoutingAttemptStore
from branespace.data_layer.mysql.agents.scheduling.store import MySQLScheduleStore
from branespace.data_layer.mysql.computer.approvals import MySQLSequentialComputerApprovalStore
from branespace.data_layer.mysql.computer.direct_store import MySQLComputerExecutionStore
from branespace.data_layer.mysql.computer.operations import MySQLSequentialComputerOperationStore
from branespace.data_layer.mysql.computer.quarantine import MySQLComputerQuarantineReader
from branespace.data_layer.mysql.database import mutations as terminal_mutations
from branespace.data_layer.mysql.database import statements as terminal_statements
from branespace.data_layer.mysql.database.statements import row as native_row
from branespace.data_layer.mysql.extensions.agent_activity import MySQLPluginLifecycleActivityReader
from branespace.data_layer.mysql.extensions.domain_records import (
    MySQLDomainRecordFieldStore,
    MySQLDomainRecordProjectionStore,
)
from branespace.data_layer.mysql.extensions.plugin_registry_sources import (
    MySQLPluginRegistrySourceStore,
)
from branespace.data_layer.mysql.extensions.plugins import MySQLPluginLifecycleStore
from branespace.data_layer.mysql.extensions.preparation_changes import (
    MySQLProfilePreparationSessionReader,
)
from branespace.data_layer.mysql.extensions.runtime import MySQLRuntimeStore
from branespace.data_layer.mysql.extensions.settings import (
    MySQLPluginSettingsSchemaCurrentReader,
    MySQLPluginSettingsStore,
)
from branespace.data_layer.mysql.extensions.view_results import MySQLPluginViewResultStore
from branespace.data_layer.mysql.governance.authority.commands import (
    MySQLCommandIdempotencyRegistry,
)
from branespace.data_layer.mysql.governance.authority.policies import (
    MySQLAgentRunPolicyStore,
    MySQLComputerDelegationPolicyStore,
    MySQLResponseConstructionSelectionStore,
)
from branespace.data_layer.mysql.governance.channels.records import MySQLRemoteChannelRecords
from branespace.data_layer.mysql.governance.connections.store import MySQLConnectionStore
from branespace.data_layer.mysql.governance.identity.contexts import MySQLManagedContextStore
from branespace.data_layer.mysql.governance.identity.enrolled_nodes import MySQLEnrolledNodeStore
from branespace.data_layer.mysql.governance.identity.local_identity import MySQLLocalIdentityStore
from branespace.data_layer.mysql.governance.identity.local_nodes import MySQLLocalNodeBindingStore
from branespace.data_layer.mysql.governance.identity.managed_identity import (
    MySQLManagedIdentityStore,
)
from branespace.data_layer.mysql.governance.identity.ownership import MySQLResourceOwnershipStore
from branespace.data_layer.mysql.governance.permissions.grants import MySQLPermissionGrantStore
from branespace.data_layer.mysql.governance.permissions.scoped import (
    MySQLScopedPermissionGrantStore,
)
from branespace.data_layer.mysql.models.embedding_presets import (
    MySQLModelEmbeddingTargetPresetStore,
)
from branespace.data_layer.mysql.models.message_vectors import MySQLMessageVectorStore
from branespace.data_layer.mysql.models.native_tool_checks import MySQLNativeToolCheckStore
from branespace.data_layer.mysql.models.projection_generations import (
    MySQLRelevanceProjectionGenerationStore,
)
from branespace.data_layer.mysql.models.projection_journal import (
    MySQLRelevanceProjectionJournalStore,
)
from branespace.data_layer.mysql.models.record_vectors import MySQLRecordVectorStore
from branespace.data_layer.mysql.operational_failures.store import MySQLOperationalFailureStore
from branespace.data_layer.mysql.relevance.domain_record_changes import (
    MySQLDomainRecordRelevanceChangeStore,
)
from branespace.data_layer.mysql.relevance.feedback import MySQLFeedbackStore
from branespace.data_layer.mysql.relevance.messages import MySQLMessageRelevanceSource
from branespace.data_layer.mysql.relevance.projections import (
    MySQLRelevanceHostProjectionCoordinationStore,
)
from branespace.data_layer.mysql.relevance.queries import MySQLRelevanceQueryOperationStore
from branespace.data_layer.mysql.relevance.spatial_candidates import MySQLSpatialCandidateReader
from branespace.data_layer.mysql.runtime.history import MySQLHistoryReader
from branespace.data_layer.mysql.runtime.provider_selection import require_current_session_admission
from branespace.data_layer.mysql.sequential.artifact_approvals import (
    MySQLComputerArtifactApprovalStore,
)
from branespace.data_layer.mysql.sequential.challenges import MySQLSequentialRunChallengeStore
from branespace.data_layer.mysql.sequential.delegations import MySQLSequentialRunDelegationStore
from branespace.data_layer.mysql.sequential.initialization import (
    MySQLSequentialInitializationRuntimeStore,
)
from branespace.data_layer.mysql.sequential.turn_binding import MySQLFunctionToolTurnStore
from branespace.data_layer.mysql.substrate.branes import MySQLBraneStore
from branespace.data_layer.mysql.substrate.content import MySQLStructuredContentStore
from branespace.data_layer.mysql.substrate.events import MySQLEventStore
from branespace.data_layer.mysql.substrate.memory_corpus import MySQLMemoryCorpusStore
from branespace.data_layer.mysql.substrate.memory_jobs import (
    MySQLMemoryRevectorizeJobAuthorizationStore,
)
from branespace.data_layer.mysql.substrate.notifications import MySQLNotificationRepository
from branespace.data_layer.mysql.substrate.relations import MySQLRelationStore
from branespace.data_layer.mysql.substrate.settings import MySQLSettingsStore
from branespace.data_layer.mysql.substrate.work import MySQLBackgroundWorkReader
from branespace.data_layer.mysql.tools.approvals import MySQLToolOperationApprovalStore
from branespace.data_layer.mysql.tools.catalog_operations import MySQLCatalogOperationStore
from branespace.data_layer.mysql.tools.direct_invocations import MySQLDirectResourceInvocationStore
from branespace.data_layer.mysql.tools.invocations import MySQLToolInvocationStore
from branespace.data_layer.mysql.tools.recipient_acceptance import MySQLRecipientAcceptanceStore
from branespace.data_layer.mysql.tools.registration_selections import (
    MySQLAuthorizationRegistrationSelectionStore,
)
from branespace.data_layer.mysql.tools.registrations import (
    MySQLAuthorizationRegistrationStore,
    MySQLOAuthClientSetupStore,
)
from branespace.data_layer.mysql.tools.rejections import MySQLToolProposalRejectionStore
from branespace.data_layer.mysql.tools.remote_client_selections import (
    MySQLRemoteClientSelectionStore,
)
from branespace.data_layer.mysql.tools.remote_sources import MySQLRemoteSourceStore
from branespace.data_layer.mysql.transactions.unit_of_work import MySQLUnitOfWork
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


class MySQLConversationSession(NativeContextJournalReads):
    _context_journal_dialect = "mysql"

    def read_browser_binding(self, binding_id):
        from branespace.data_layer.mysql.governance.identity.browser_bindings import (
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

        return ResourcePhaseReader(self, components(dialect="mysql"))

    def oauth_source_reader(self):
        """Bind native sign-in input routines to this session's captured admission."""
        from branespace.data_layer.authorization_journal.phase.components import components
        from branespace.data_layer.authorization_journal.phase.source_observation import (
            SourcePhaseReader,
        )

        return SourcePhaseReader(self, components(dialect="mysql"))

    def oauth_refresh_reader(self):
        """Bind closed native refresh routines to this session's captured admission."""
        from branespace.data_layer.authorization_journal.phase.acquisition import RefreshPhaseReader
        from branespace.data_layer.authorization_journal.phase.components import components

        return RefreshPhaseReader(self, components(dialect="mysql"))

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
        transactions=None,
    ) -> None:
        self._connection = connection
        self._idle_proof = idle_proof
        self._preparation_snapshot_active = False
        self.transactions = (
            transactions
            if transactions is not None
            else MySQLUnitOfWork(connection, readonly=readonly, wait_for_locks=wait_for_locks)
        )
        self.transactions._prompt_session = self
        self.transactions._prompt_dialect = "mysql"
        self.agent_run_policy = MySQLAgentRunPolicyStore(connection, transactions=self.transactions)
        self.computer_delegation_policy = MySQLComputerDelegationPolicyStore(
            connection, transactions=self.transactions
        )
        self.response_construction_selection = MySQLResponseConstructionSelectionStore(
            connection, transactions=self.transactions
        )
        self._expected_store_id = expected_store_id
        self._expected_history = expected_history
        self._expected_revision = expected_revision
        self._checked_admission = None
        self.history = MySQLHistoryReader(
            connection, self.transactions, expected_store_id=expected_store_id
        )
        self.deletions = MySQLAgentSessionDeletionStore(connection, self.transactions)
        self.events = MySQLEventStore(connection, self.transactions)
        self.preparation_changes = MySQLProfilePreparationSessionReader(
            connection,
            expected_store_id,
            is_snapshot_active=self._preparation_snapshot_current,
            transactions=self.transactions,
            expected_revision=expected_revision,
            expected_history=expected_history,
        )
        self.branes = MySQLBraneStore(connection, self.transactions)
        self.structured_content = MySQLStructuredContentStore(
            connection, self.transactions, require_readable=self.require_coherent_read
        )
        self.relations = MySQLRelationStore(connection, self.transactions)
        self.notifications = MySQLNotificationRepository(connection, self.transactions)
        self.idempotency = MySQLCommandIdempotencyRegistry(connection, self.transactions)
        self.local_identity = MySQLLocalIdentityStore(connection, transactions=self.transactions)
        self.ownership = MySQLResourceOwnershipStore(
            connection, self.transactions, local_identity=self.local_identity
        )
        self.domain_records = MySQLDomainRecordProjectionStore(
            connection, transactions=self.transactions, ownership=self.ownership
        )
        self.record_fields = MySQLDomainRecordFieldStore(
            connection, transactions=self.transactions, ownership=self.ownership
        )
        self.origin_attempts = MySQLOriginAttemptStore(connection, transactions=self.transactions)
        self.managed_contexts = MySQLManagedContextStore(connection, transactions=self.transactions)
        self.local_node_bindings = MySQLLocalNodeBindingStore(
            connection, transactions=self.transactions
        )
        self.managed_identities = MySQLManagedIdentityStore(
            connection, transactions=self.transactions
        )
        self.conversations = MySQLConversationMetadataStore(
            connection, self.transactions, self.ownership
        )
        self.turns = MySQLAgentSessionTurnStore(
            connection,
            self.transactions,
            self.conversations,
            history=self.history,
            expected_history=expected_history,
        )
        self.personal_turns = MySQLPersonalTurnStore(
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
        self.profile_history = MySQLProfileHistoryReader(connection, self.transactions)
        self.presets = MySQLAgentRunCompositionPresetStore(connection, self.transactions)
        self.managed_input_content = MySQLManagedInputContentStore(
            connection,
            self.transactions,
            content=self.structured_content,
            presets=self.presets,
            require_readable=self.require_coherent_read,
        )
        self.embedding_presets = MySQLModelEmbeddingTargetPresetStore(connection, self.transactions)
        self.sequential_presets = MySQLSequentialAgentRunCompositionPresetStore(
            connection, self.transactions, legacy_only=True
        )
        self.agent_profile_presets = MySQLSequentialAgentRunCompositionPresetStore(
            connection, self.transactions
        )
        self.sequential_revision_use = MySQLSequentialPresetRevisionUse(
            connection,
            self.transactions,
            turns=self.turns,
            history=self.history,
            expected_history=expected_history,
        )
        self.computer_quarantine = MySQLComputerQuarantineReader(connection, self.transactions)
        self.computer_executions = MySQLComputerExecutionStore(
            connection, transactions=self.transactions
        )
        self.sequential_challenges = MySQLSequentialRunChallengeStore(
            connection, transactions=self.transactions
        )
        self.function_tool_turns = MySQLFunctionToolTurnStore(
            connection,
            self.transactions,
            turns=self.turns,
            events=self.events,
            branes=self.branes,
            relations=self.relations,
            challenges=self.sequential_challenges,
            consent_reader=(self, _CONSENT_READS),
        )
        self.runtime = MySQLRuntimeStore(connection, self.transactions)
        self.runtime_commands = ObservedRuntimeCommands(
            runtime=self.runtime,
            events=self.events,
            transactions=self.transactions,
            dialect="mysql",
        )
        self.brane_commands = ObservedBraneCommands(
            branes=self.branes,
            relations=self.relations,
            events=self.events,
            transactions=self.transactions,
            dialect="mysql",
            write_program=_MODEL_SETTLEMENT,
        )
        self.memory_authorizations = MySQLMemoryRevectorizeJobAuthorizationStore(
            connection, self.transactions
        )
        self.artifact_approvals = MySQLComputerArtifactApprovalStore(
            connection,
            self.transactions,
            events=self.events,
            branes=self.branes,
            history=self.history,
            expected_history=expected_history,
        )
        self.sequential_diagnostics = MySQLSequentialDiagnosticReader(
            self._connection, self.transactions
        )
        self.client_setups = MySQLOAuthClientSetupStore(self._connection, self.transactions)
        self.native_tool_checks = MySQLNativeToolCheckStore(
            self._connection, transactions=self.transactions
        )
        self.tool_approvals = MySQLToolOperationApprovalStore(
            connection, transactions=self.transactions
        )
        self.tool_invocations = MySQLToolInvocationStore(connection, transactions=self.transactions)
        self.plugin_view_results = MySQLPluginViewResultStore(
            connection,
            self.transactions,
            turns=self.function_tool_turns,
            invocations=self.tool_invocations,
            conversations=self.conversations,
            events=self.events,
            branes=self.branes,
            relations=self.relations,
        )
        self.direct_resource_invocations = MySQLDirectResourceInvocationStore(
            self._connection, transactions=self.transactions
        )
        self.catalog_operations = MySQLCatalogOperationStore(
            connection, transactions=self.transactions
        )
        self.recipient_acceptance = MySQLRecipientAcceptanceStore(
            connection, transactions=self.transactions
        )
        self.remote_client_selections = MySQLRemoteClientSelectionStore(
            connection, transactions=self.transactions
        )
        self.remote_sources = MySQLRemoteSourceStore(connection, transactions=self.transactions)
        self.tool_rejections = MySQLToolProposalRejectionStore(
            connection, transactions=self.transactions
        )
        self.sequential_delegations = MySQLSequentialRunDelegationStore(
            connection, transactions=self.transactions
        )
        self.sequential_computer_operations = MySQLSequentialComputerOperationStore(
            connection,
            self.transactions,
            delegations=self.sequential_delegations,
            runtime=self.runtime,
            events=self.events,
            history=self.history,
            expected_history=expected_history,
        )
        self.sequential_computer_approvals = MySQLSequentialComputerApprovalStore(
            connection,
            self.transactions,
            delegations=self.sequential_delegations,
            quarantine=self.computer_quarantine,
            history=self.history,
            expected_history=expected_history,
        )
        self.plugin_activity = MySQLPluginLifecycleActivityReader(
            connection,
            self.transactions,
            turns=self.turns,
            history=self.history,
            expected_history=expected_history,
        )
        self.routing_profiles = MySQLRoutingProfileStore(connection, self.transactions)
        self.routing_attempts = MySQLRoutingAttemptStore(connection, self.transactions)
        self.schedules = MySQLScheduleStore(
            connection,
            self.transactions,
            content=self.structured_content,
            models=self.managed_input_content,
            require_readable=self.require_coherent_read,
        )
        self.channel_records = MySQLRemoteChannelRecords(connection, self.transactions)
        self.lifecycle = MySQLPluginLifecycleStore(connection, self.transactions)
        self.settings = MySQLPluginSettingsStore(connection, self.transactions)
        self.settings_registry = MySQLSettingsStore(connection, self.transactions)
        self.registry_sources = MySQLPluginRegistrySourceStore(connection, self.transactions)
        self.operational_failures = MySQLOperationalFailureStore(connection, self.transactions)
        self.relevance_projections = MySQLRelevanceHostProjectionCoordinationStore(
            connection, transactions=self.transactions
        )
        self.background_work = MySQLBackgroundWorkReader(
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
        self.relevance_queries = MySQLRelevanceQueryOperationStore(connection, self.transactions)
        self.relevance_messages = MySQLMessageRelevanceSource(
            connection, transactions=self.transactions
        )
        self.relevance_journal = MySQLRelevanceProjectionJournalStore(
            connection,
            self.transactions,
            coordination=self.relevance_projections,
            require_readable=self.require_coherent_read,
        )
        self.message_vectors = MySQLMessageVectorStore(
            connection,
            self.transactions,
            coordination=self.relevance_projections,
            require_readable=self.require_coherent_read,
        )
        self.relevance_generations = MySQLRelevanceProjectionGenerationStore(
            connection,
            self.transactions,
            coordination=self.relevance_projections,
            journal=self.relevance_journal,
            vectors=self.message_vectors,
            require_readable=self.require_coherent_read,
        )
        self.record_vectors = MySQLRecordVectorStore(self.message_vectors)
        self.memory_corpus = MySQLMemoryCorpusStore(
            connection, self.transactions, require_readable=self.require_coherent_read
        )
        self.spatial_candidates = MySQLSpatialCandidateReader(connection, ownership=self.ownership)
        self.domain_record_changes = MySQLDomainRecordRelevanceChangeStore(connection)
        self.feedback = MySQLFeedbackStore(connection, self.transactions)
        self.pending_inputs = MySQLPendingInputStore(
            connection,
            self.transactions,
            content=self.managed_input_content,
            turns=self.turns,
            history=self.history,
            expected_history=expected_history,
        )
        self.intake = MySQLDirectIntakeGuard(connection, self.transactions, self.pending_inputs)
        self.personal_inputs = MySQLPersonalPendingInputStore(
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
        self.permissions = MySQLPermissionGrantStore(connection, self.transactions)
        self.scoped_permissions = MySQLScopedPermissionGrantStore(connection, self.transactions)
        self.connections = MySQLConnectionStore(connection, self.transactions)
        self.enrolled_nodes = MySQLEnrolledNodeStore(connection, transactions=self.transactions)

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
            "SELECT CONCAT(REPLACE(CAST(UTC_TIMESTAMP(0) AS CHAR), ' ', 'T'), 'Z') AS value FROM dual",
        )["value"]

    def sequential_initialization_commands(self, *, scope, job_id, run_id):
        self.require_active(scope)
        runtime = MySQLSequentialInitializationRuntimeStore(
            self._connection,
            transactions=self.transactions,
            scope=scope,
            job_id=job_id,
            run_id=run_id,
        )
        return ObservedRuntimeCommands(
            runtime=runtime, events=self.events, transactions=self.transactions, dialect="mysql"
        )

    def require_active(self, scope):
        if not require_admitted_participants(self, scope):
            self.require_participants(scope)

    def require_rolled_back(self, scope):
        if self.transactions._connection is not self._connection:
            raise TransactionScopeError("Rollback proof belongs to another storage session.")
        self.transactions.require_rolled_back(scope)

    def settings_schema_reader(self, resolver):
        return MySQLPluginSettingsSchemaCurrentReader(
            connection=self._connection, transactions=self.transactions, resolver=resolver
        )

    def authorization_ceremony_store(
        self, *, require_parents_current, require_presenter_decision, require_coordinator_start
    ):
        from branespace.data_layer.mysql.tools.authorization_ceremonies import (
            MySQLAuthorizationCeremonyStore,
        )

        return MySQLAuthorizationCeremonyStore(
            self._connection,
            transactions=self.transactions,
            require_parents_current=require_parents_current,
            require_presenter_decision=require_presenter_decision,
            require_coordinator_start=require_coordinator_start,
        )

    def registration_store(self, *, require_origin_current):
        return MySQLAuthorizationRegistrationStore(
            self._connection,
            transactions=self.transactions,
            require_origin_current=require_origin_current,
        )

    def registration_selection_store(self, *, require_choice_current):
        return MySQLAuthorizationRegistrationSelectionStore(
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

    def relevance_query_message_facts(self, request):
        from branespace.data_layer.relevance.query.messages import read_relevance_query_messages

        return read_relevance_query_messages(self, request, dialect="mysql")

    def memory_pair_authority_facts(self, request, *, scope=None):
        return memory_authority.read_memory_pair_authority(
            self, request, dialect="mysql", scope=scope
        )

    def memory_participant_facts(self, request, *, scope=None):
        return memory_authority.read_memory_participant_facts(
            self, request, dialect="mysql", scope=scope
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
            self, request, scope=scope, dialect="mysql", graph_adapter=_CONTEXT_GRAPH
        )

    def apply_context_begin(self, command, *, scope):
        return context_begin.apply_context_begin(self, command, scope=scope, dialect="mysql")

    def prepare_context_publication(self, request, *, scope):
        return context_publication.prepare_publication(self, request, scope=scope, dialect="mysql")

    def apply_context_publication(self, command, *, scope):
        return context_publication.apply_publication(self, command, scope=scope, dialect="mysql")

    def apply_context_tool_sources(self, command, *, scope):
        return context_tool_sources.apply_tool_sources(self, command, scope=scope, dialect="mysql")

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
            dialect="mysql",
        )

    def read_terminal_run_receipt(self, locator, *, scope):
        from branespace.data_layer.agent_custody.terminal.validation import (
            read_terminal_run_receipt,
        )

        return read_terminal_run_receipt(self, locator, scope, dialect="mysql")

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
            dialect="mysql",
        )

    def apply_function_tool_model_start(self, command, *, scope):
        from branespace.data_layer.agent_custody.model_start.command import apply_model_move

        return apply_model_move(
            self, command, scope=scope, dialect="mysql", write_program=_MODEL_SETTLEMENT
        )

    def apply_function_tool_model_settlement(self, command, *, scope):
        return _MODEL_SETTLEMENT.apply(self, command, scope=scope)

    def apply_function_tool_native_start(self, command, *, scope):
        from branespace.data_layer.agent_custody.model_start.native import apply_native_move

        return apply_native_move(self, command, scope=scope, dialect="mysql")

    def inspect_model_move_receipt(self, request, *, scope):
        from branespace.data_layer.agent_custody.currentness.model_receipt import (
            inspect_model_receipt,
        )

        return inspect_model_receipt(self, request, scope=scope, dialect="mysql")

    def can_observe_message_content(self, store):
        from branespace.data_layer.transactions.canonical_commands import current_message_content

        return current_message_content(self, store, dialect="mysql")

    def observe_prompt_reads(self, *, dependency=None):
        from branespace.data_layer.transactions.observations import observe_prompt_reads

        return observe_prompt_reads(self, dialect="mysql", dependency=dependency)

    def _observe_prompt_read_set(self, dependencies):
        from branespace.data_layer.transactions.observations import observe_prompt_read_set

        return observe_prompt_read_set(
            self,
            dialect="mysql",
            dependencies=dependencies,
            original=_PROMPT_READ_OBSERVER,
        )

    def observe_core_writer_reads(self, *, scope):
        from branespace.data_layer.transactions.observations import observe_core_writer_reads

        return observe_core_writer_reads(self, scope=scope, dialect="mysql")

    def require_coherent_read(self):
        from branespace.data_layer.mysql.database.snapshots import authority_snapshot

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
        if type(defer_unstarted) is not bool or (defer_unstarted and not writer):
            raise TransactionScopeError("Only a writer can defer unstarted admission.")
        from branespace.data_layer.transactions.phase import native_observation_phase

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
            dialect="mysql",
            graph_adapter=_INVOCATION_GRAPH,
        )

    def _preparation_snapshot_current(self):
        return self._preparation_snapshot_active

    def pending_tool_approval_inputs(self, *, scope, **selectors):
        return _PENDING_REVIEW_INPUTS.open(self, scope=scope, **selectors)


_PROMPT_READ_OBSERVER = MySQLConversationSession.observe_prompt_reads
_PROMPT_READ_SET_OBSERVER = MySQLConversationSession._observe_prompt_read_set


_INVOCATION_GRAPH = InvocationGraphAdapter(
    "mysql",
    MySQLFunctionToolTurnStore,
    MySQLAgentSessionTurnStore,
    MySQLLocalIdentityStore,
    MySQLSequentialRunChallengeStore,
    MySQLPersonalTurnStore,
    MySQLHistoryReader,
    MySQLResourceOwnershipStore,
)

_CONTEXT_GRAPH = ContextGraphAdapter(
    "mysql",
    MySQLPersonalTurnStore,
    MySQLAgentSessionTurnStore,
    MySQLLocalIdentityStore,
    MySQLHistoryReader,
    MySQLResourceOwnershipStore,
    MySQLBraneStore,
    MySQLEventStore,
    MySQLFunctionToolTurnStore,
    relation_class=MySQLRelationStore,
    profile_class=MySQLSequentialAgentRunCompositionPresetStore,
    model_preset_class=MySQLAgentRunCompositionPresetStore,
)

_PERSONAL_READS = PersonalTurnReadAdapter(
    "mysql",
    MySQLPersonalTurnStore,
    MySQLAgentSessionTurnStore,
    MySQLLocalIdentityStore,
    MySQLResourceOwnershipStore,
    MySQLHistoryReader,
)

_TERMINAL_COMMAND = TerminalCommandAdapter(
    MySQLRuntimeStore,
    MySQLEventStore,
    MySQLSequentialRunDelegationStore,
    MySQLUnitOfWork,
    native_helpers=(terminal_mutations, terminal_statements),
)

_MODEL_SETTLEMENT = ModelSettlementAdapter(
    "mysql",
    MySQLRuntimeStore,
    MySQLEventStore,
    MySQLRelationStore,
    MySQLBraneStore,
    MySQLUnitOfWork,
)


_CONSENT_READS = ConsentReadAdapter(
    MySQLConversationSession,
    MySQLUnitOfWork,
    _INVOCATION_GRAPH,
    _PERSONAL_READS,
    MySQLBraneStore,
    MySQLEventStore,
    MySQLRelationStore,
)


_PENDING_REVIEW_INPUTS = PendingReviewAdapter(
    "mysql",
    MySQLConversationSession,
    MySQLUnitOfWork,
    MySQLRuntimeStore,
    MySQLScopedPermissionGrantStore,
    MySQLProfilePreparationSessionReader,
    MySQLToolInvocationStore,
)


_MODEL_CLAIM_INPUTS = ModelClaimInputAdapter(
    MySQLConversationSession,
    _INVOCATION_GRAPH,
    MySQLPersonalPendingInputStore,
    MySQLRuntimeStore,
    MySQLSequentialRunDelegationStore,
)

_CONTEXT_MESSAGE_GRAPHS = MySQLConversationSession.context_message_graphs
