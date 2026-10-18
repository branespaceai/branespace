"""SQLite's coherent participants for the conversation metadata boundary."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from pathlib import Path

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
from branespace.data_layer.sqlite.agents.conversation_turns.debugging import (
    SQLiteProfileHistoryReader,
)
from branespace.data_layer.sqlite.agents.conversation_turns.intake import SQLiteDirectIntakeGuard
from branespace.data_layer.sqlite.agents.conversation_turns.personal import SQLitePersonalTurnStore
from branespace.data_layer.sqlite.agents.conversation_turns.private_metadata import (
    SQLitePrivateConversationMetadataStore,
)
from branespace.data_layer.sqlite.agents.conversation_turns.sequential_revision_use import (
    SQLiteSequentialPresetRevisionUse,
)
from branespace.data_layer.sqlite.agents.conversation_turns.store import SQLiteAgentSessionTurnStore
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
from branespace.data_layer.sqlite.database.manager import (
    DatabaseSessionError,
    SQLiteDatabaseSessionFactory,
)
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
from branespace.data_layer.sqlite.runtime.initialization import require_core_store_identity
from branespace.data_layer.sqlite.runtime.provider_selection import require_selected_revision
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.content.store import SQLiteStructuredContentStore
from branespace.data_layer.sqlite.substrate.events.profile_preparation_changes import (
    SQLiteProfilePreparationChangeReader,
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
    sqlite_read_snapshot,
    sqlite_transaction_utc_timestamp,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.data_layer.turn_custody.idle_proof import NoWorkProof
from branespace.kernel.domain.substrate.storage import (
    CoreHistoryAdmission,
    CoreStorageRevision,
    CoreStorageUnavailable,
    CoreStoreIdentity,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionError,
    TransactionScope,
    TransactionScopeError,
)


class SQLiteConversationSession:
    @property
    def admitted_history(self):
        return self._expected_history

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
        self._expected_revision = expected_revision
        self._expected_history = expected_history
        self._idle_proof = idle_proof
        self._preparation_snapshot_active = False
        self.transactions = (
            transactions if transactions is not None else SQLiteUnitOfWork(connection)
        )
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
        self.events = SQLiteEventStore(connection)
        self.preparation_changes = SQLiteProfilePreparationSessionReader(
            connection,
            is_snapshot_active=lambda: self._preparation_snapshot_active,
            transactions=self.transactions,
            expected_identity=expected_identity,
            expected_revision=expected_revision,
            expected_history=expected_history,
        )
        self.branes = SQLiteBraneStore(connection)
        self.relations = SQLiteRelationStore(connection)
        self.notifications = SQLiteNotificationRepository(connection)
        self.idempotency = SQLiteCommandIdempotencyRegistry(connection)
        self.local_identity = SQLiteLocalIdentityStore(connection, transactions=self.transactions)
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
        self.ownership = SQLiteResourceOwnershipStore(connection, transactions=self.transactions)
        self.domain_records = SQLiteDomainRecordProjectionStore(
            connection, transactions=self.transactions, ownership=self.ownership
        )
        self.record_fields = SQLiteDomainRecordFieldStore(
            connection, transactions=self.transactions, ownership=self.ownership
        )
        self.conversations = SQLitePrivateConversationMetadataStore(connection, self.ownership)
        self.turns = SQLiteAgentSessionTurnStore(connection)
        self.function_tool_turns = SQLiteFunctionToolTurnStore(connection, self.transactions)
        self.personal_turns = SQLitePersonalTurnStore(
            connection,
            self.transactions,
            turns=self.turns,
            identities=self.local_identity,
            ownership=self.ownership,
            history=self.history,
            no_work_proof=idle_proof,
            expected_history=expected_history,
        )
        self.profile_history = SQLiteProfileHistoryReader(connection, self.transactions)
        self.presets = SQLiteAgentRunCompositionPresetStore(connection)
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
        self.runtime = SQLiteRuntimeStore(connection)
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
        self.routing_profiles = SQLiteRoutingProfileStore(connection)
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
        self.registry_sources = SQLitePluginRegistrySourceStore(connection)
        self.operational_failures = SQLiteOperationalFailureStore(connection)
        self.relevance_projections = SQLiteRelevanceHostProjectionCoordinationStore(
            connection, transactions=self.transactions
        )
        self.relevance_queries = SQLiteRelevanceQueryOperationStore(connection)
        self.relevance_messages = SQLiteMessageRelevanceSource(connection)
        self.relevance_journal = SQLiteRelevanceProjectionJournalStore(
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
            require_readable=self.require_coherent_read,
        )
        self.message_vectors = SQLiteMessageVectorStore(
            connection,
            self.transactions,
            coordination=self.relevance_projections,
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
        )
        self.permissions = SQLitePermissionGrantStore(connection)
        self.scoped_permissions = SQLiteScopedPermissionGrantStore(connection)
        self.connections = SQLiteConnectionStore(connection)
        self.enrolled_nodes = SQLiteEnrolledNodeStore(connection, transactions=self.transactions)

    @contextmanager
    def transaction(self):
        from branespace.data_layer.sqlite.transactions.write_queue import (
            SQLiteWriterAdmissionTimeout,
        )

        try:
            with ExitStack() as lifetime:
                try:
                    scope = lifetime.enter_context(self.transactions.transaction())
                except SQLiteWriterAdmissionTimeout as error:
                    if type(error) is not SQLiteWriterAdmissionTimeout:
                        raise
                    raise TransactionAdmissionBusy("Core write admission is busy.") from error
                self.require_participants(scope)
                yield scope
                self.require_participants(scope)
        except BaseException:
            if self._idle_proof is not None:
                self._idle_proof.fail()
            raise

    @contextmanager
    def admission_transaction(self):
        with ExitStack() as lifetime:
            try:
                with defer_unstarted_write(self._connection):
                    scope = lifetime.enter_context(self.transaction())
            except SQLiteWriteAdmissionBusy as error:
                raise TransactionAdmissionBusy("Core write admission is busy.") from error
            try:
                yield scope
            except TransactionAdmissionBusy as error:
                raise TransactionError("Transaction body failed after admission.") from error

    def transaction_utc_timestamp(self, scope):
        self.require_participants(scope)
        return sqlite_transaction_utc_timestamp(self._connection)

    def sequential_initialization_runtime(self, *, scope, job_id, run_id):
        self.require_participants(scope)
        return SQLiteSequentialInitializationRuntimeStore(
            self._connection,
            job_id=job_id,
            run_id=run_id,
            transactions=self.transactions,
            scope=scope,
        )

    def require_active(self, scope):
        self.require_participants(scope)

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

    def require_participants(self, scope: TransactionScope) -> None:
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
            self.transactions.require_active_for_connection(
                scope, connection=participant._connection
            )

        self.transactions.require_active_for_connection(
            scope, connection=self.tool_approvals.remembered._db
        )
        self.transactions.require_active_for_connection(
            scope, connection=self.tool_approvals.delegations._db
        )
        self.transactions.require_active_for_connection(
            scope, connection=self.native_tool_checks._db
        )
        self.transactions.require_active_for_connection(scope, connection=self.client_setups._db)
        self.transactions.require_active_for_connection(
            scope, connection=self.sequential_diagnostics._db
        )
        self._require_selection(scope=scope)

    def _require_selection(self, *, scope=None):
        if self._expected_identity is not None:
            require_core_store_identity(self._connection, self._expected_identity)
        if self._expected_revision is not None:
            require_selected_revision(
                self._connection, self._expected_revision, expected_history=self._expected_history
            )
        if any(
            value is not None
            for value in (self._expected_identity, self._expected_revision, self._expected_history)
        ):
            self.history.require_current(self._expected_history, scope=scope)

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

    def require_coherent_read(self):
        self._require_read_participants()
        if not self._connection.in_transaction:
            raise TransactionScopeError("Read joins require this session's active snapshot.")

    @contextmanager
    def read_snapshot(self):
        if self._idle_proof is not None:
            self._idle_proof.begin_snapshot()
        try:
            self._require_read_participants()
            with sqlite_read_snapshot(self._connection):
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


@dataclass(frozen=True, slots=True)
class SQLiteConversationStorageProvider:
    path: Path
    expected_identity: CoreStoreIdentity | None = None
    expected_revision: CoreStorageRevision | None = None
    expected_history: CoreHistoryAdmission | None = None

    _no_work_proof: NoWorkProof = field(
        default_factory=NoWorkProof, init=False, repr=False, compare=False
    )

    @contextmanager
    def session(
        self, *, readonly: bool = False, wait_for_locks: bool = True
    ) -> Iterator[SQLiteConversationSession]:
        sessions = SQLiteDatabaseSessionFactory(self.path)
        proof = self._no_work_proof.lease(readonly=readonly)
        try:
            opener = (
                sessions.readonly(wait_for_locks=wait_for_locks)
                if readonly
                else sessions.existing()
                if wait_for_locks
                else sessions.nonblocking_existing()
            )
            with opener as connection:
                with sqlite_read_snapshot(connection):
                    identity = self.expected_identity
                    if identity is None:
                        identity = (
                            SQLiteHistoryReader(connection, SQLiteUnitOfWork(connection))
                            .require_current(self.expected_history)
                            .identity
                        )
                    session = SQLiteConversationSession(
                        connection,
                        identity,
                        self.expected_revision,
                        expected_history=self.expected_history,
                        idle_proof=proof,
                    )
                    session._require_selection()
                yield session
        except DatabaseSessionError, CoreStorageUnavailable:
            proof.fail()
            raise ConversationStorageError("conversation storage is unavailable.") from None
        except BaseException:
            proof.fail()
            raise
        else:
            proof.finish_session(clean=True)

    def runtime_session(self, *, readonly: bool = False):
        return self.session(readonly=readonly)

    def preparation_reader(self):
        return SQLiteProfilePreparationChangeReader(
            self.path,
            expected_identity=self.expected_identity,
            expected_revision=self.expected_revision,
            expected_history=self.expected_history,
        )
