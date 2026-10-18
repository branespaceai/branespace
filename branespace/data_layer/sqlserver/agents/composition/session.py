"""Explicitly composed SQLServer conversation proof; no default host selection."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

from pyodbc import Connection

from branespace.data_layer.sqlserver.agents.conversations.debugging import (
    SQLServerProfileHistoryReader,
)
from branespace.data_layer.sqlserver.agents.conversations.deletions import (
    SQLServerAgentSessionDeletionStore,
)
from branespace.data_layer.sqlserver.agents.conversations.intake import SQLServerDirectIntakeGuard
from branespace.data_layer.sqlserver.agents.conversations.metadata import (
    SQLServerConversationMetadataStore,
)
from branespace.data_layer.sqlserver.agents.conversations.personal import SQLServerPersonalTurnStore
from branespace.data_layer.sqlserver.agents.conversations.turns import (
    SQLServerAgentSessionTurnStore,
)
from branespace.data_layer.sqlserver.agents.inputs.content import SQLServerManagedInputContentStore
from branespace.data_layer.sqlserver.agents.inputs.managed import SQLServerPendingInputStore
from branespace.data_layer.sqlserver.agents.inputs.origin import SQLServerOriginAttemptStore
from branespace.data_layer.sqlserver.agents.inputs.personal import (
    SQLServerPersonalPendingInputStore,
)
from branespace.data_layer.sqlserver.agents.inspection.diagnostics import (
    SQLServerSequentialDiagnosticReader,
)
from branespace.data_layer.sqlserver.agents.profiles.model_only import (
    SQLServerAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlserver.agents.profiles.revisions import (
    SQLServerSequentialPresetRevisionUse,
)
from branespace.data_layer.sqlserver.agents.profiles.routing import SQLServerRoutingProfileStore
from branespace.data_layer.sqlserver.agents.profiles.sequential import (
    SQLServerSequentialAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlserver.agents.routing.attempts import SQLServerRoutingAttemptStore
from branespace.data_layer.sqlserver.agents.scheduling.store import SQLServerScheduleStore
from branespace.data_layer.sqlserver.computer.approvals import (
    SQLServerSequentialComputerApprovalStore,
)
from branespace.data_layer.sqlserver.computer.direct_store import SQLServerComputerExecutionStore
from branespace.data_layer.sqlserver.computer.operations import (
    SQLServerSequentialComputerOperationStore,
)
from branespace.data_layer.sqlserver.computer.quarantine import SQLServerComputerQuarantineReader
from branespace.data_layer.sqlserver.database.connection import (
    SQLServerCleanupReceipt,
    SQLServerDestination,
    open_connection,
)
from branespace.data_layer.sqlserver.database.statements import row as native_row
from branespace.data_layer.sqlserver.extensions.agent_activity import (
    SQLServerPluginLifecycleActivityReader,
)
from branespace.data_layer.sqlserver.extensions.domain_records import (
    SQLServerDomainRecordFieldStore,
    SQLServerDomainRecordProjectionStore,
)
from branespace.data_layer.sqlserver.extensions.plugin_registry_sources import (
    SQLServerPluginRegistrySourceStore,
)
from branespace.data_layer.sqlserver.extensions.plugins import SQLServerPluginLifecycleStore
from branespace.data_layer.sqlserver.extensions.preparation_changes import (
    SQLServerProfilePreparationChangeReader,
    SQLServerProfilePreparationSessionReader,
)
from branespace.data_layer.sqlserver.extensions.runtime import SQLServerRuntimeStore
from branespace.data_layer.sqlserver.extensions.settings import (
    SQLServerPluginSettingsSchemaCurrentReader,
    SQLServerPluginSettingsStore,
)
from branespace.data_layer.sqlserver.extensions.view_results import SQLServerPluginViewResultStore
from branespace.data_layer.sqlserver.governance.authority.commands import (
    SQLServerCommandIdempotencyRegistry,
)
from branespace.data_layer.sqlserver.governance.authority.policies import (
    SQLServerAgentRunPolicyStore,
    SQLServerComputerDelegationPolicyStore,
    SQLServerResponseConstructionSelectionStore,
)
from branespace.data_layer.sqlserver.governance.channels.records import (
    SQLServerRemoteChannelRecords,
)
from branespace.data_layer.sqlserver.governance.connections.store import SQLServerConnectionStore
from branespace.data_layer.sqlserver.governance.identity.contexts import (
    SQLServerManagedContextStore,
)
from branespace.data_layer.sqlserver.governance.identity.enrolled_nodes import (
    SQLServerEnrolledNodeStore,
)
from branespace.data_layer.sqlserver.governance.identity.local_identity import (
    SQLServerLocalIdentityStore,
)
from branespace.data_layer.sqlserver.governance.identity.local_nodes import (
    SQLServerLocalNodeBindingStore,
)
from branespace.data_layer.sqlserver.governance.identity.managed_identity import (
    SQLServerManagedIdentityStore,
)
from branespace.data_layer.sqlserver.governance.identity.ownership import (
    SQLServerResourceOwnershipStore,
)
from branespace.data_layer.sqlserver.governance.permissions.grants import (
    SQLServerPermissionGrantStore,
)
from branespace.data_layer.sqlserver.governance.permissions.scoped import (
    SQLServerScopedPermissionGrantStore,
)
from branespace.data_layer.sqlserver.models.embedding_presets import (
    SQLServerModelEmbeddingTargetPresetStore,
)
from branespace.data_layer.sqlserver.models.message_vectors import SQLServerMessageVectorStore
from branespace.data_layer.sqlserver.models.native_tool_checks import SQLServerNativeToolCheckStore
from branespace.data_layer.sqlserver.models.projection_generations import (
    SQLServerRelevanceProjectionGenerationStore,
)
from branespace.data_layer.sqlserver.models.projection_journal import (
    SQLServerRelevanceProjectionJournalStore,
)
from branespace.data_layer.sqlserver.models.record_vectors import SQLServerRecordVectorStore
from branespace.data_layer.sqlserver.operational_failures.store import (
    SQLServerOperationalFailureStore,
)
from branespace.data_layer.sqlserver.relevance.domain_record_changes import (
    SQLServerDomainRecordRelevanceChangeStore,
)
from branespace.data_layer.sqlserver.relevance.feedback import SQLServerFeedbackStore
from branespace.data_layer.sqlserver.relevance.messages import SQLServerMessageRelevanceSource
from branespace.data_layer.sqlserver.relevance.projections import (
    SQLServerRelevanceHostProjectionCoordinationStore,
)
from branespace.data_layer.sqlserver.relevance.queries import SQLServerRelevanceQueryOperationStore
from branespace.data_layer.sqlserver.relevance.spatial_candidates import (
    SQLServerSpatialCandidateReader,
)
from branespace.data_layer.sqlserver.runtime.history import SQLServerHistoryReader
from branespace.data_layer.sqlserver.runtime.provider_selection import require_session_admission
from branespace.data_layer.sqlserver.sequential.artifact_approvals import (
    SQLServerComputerArtifactApprovalStore,
)
from branespace.data_layer.sqlserver.sequential.challenges import (
    SQLServerSequentialRunChallengeStore,
)
from branespace.data_layer.sqlserver.sequential.delegations import (
    SQLServerSequentialRunDelegationStore,
)
from branespace.data_layer.sqlserver.sequential.initialization import (
    SQLServerSequentialInitializationRuntimeStore,
)
from branespace.data_layer.sqlserver.sequential.turn_binding import SQLServerFunctionToolTurnStore
from branespace.data_layer.sqlserver.substrate.branes import SQLServerBraneStore
from branespace.data_layer.sqlserver.substrate.content import SQLServerStructuredContentStore
from branespace.data_layer.sqlserver.substrate.events import SQLServerEventStore
from branespace.data_layer.sqlserver.substrate.memory_corpus import SQLServerMemoryCorpusStore
from branespace.data_layer.sqlserver.substrate.memory_jobs import (
    SQLServerMemoryRevectorizeJobAuthorizationStore,
)
from branespace.data_layer.sqlserver.substrate.notifications import SQLServerNotificationRepository
from branespace.data_layer.sqlserver.substrate.relations import SQLServerRelationStore
from branespace.data_layer.sqlserver.substrate.settings import SQLServerSettingsStore
from branespace.data_layer.sqlserver.substrate.work import SQLServerBackgroundWorkReader
from branespace.data_layer.sqlserver.tools.approvals import SQLServerToolOperationApprovalStore
from branespace.data_layer.sqlserver.tools.catalog_operations import SQLServerCatalogOperationStore
from branespace.data_layer.sqlserver.tools.direct_invocations import (
    SQLServerDirectResourceInvocationStore,
)
from branespace.data_layer.sqlserver.tools.invocations import SQLServerToolInvocationStore
from branespace.data_layer.sqlserver.tools.recipient_acceptance import (
    SQLServerRecipientAcceptanceStore,
)
from branespace.data_layer.sqlserver.tools.registration_selections import (
    SQLServerAuthorizationRegistrationSelectionStore,
)
from branespace.data_layer.sqlserver.tools.registrations import (
    SQLServerAuthorizationRegistrationStore,
    SQLServerOAuthClientSetupStore,
)
from branespace.data_layer.sqlserver.tools.rejections import SQLServerToolProposalRejectionStore
from branespace.data_layer.sqlserver.tools.remote_client_selections import (
    SQLServerRemoteClientSelectionStore,
)
from branespace.data_layer.sqlserver.tools.remote_sources import SQLServerRemoteSourceStore
from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
from branespace.data_layer.turn_custody.idle_proof import NoWorkProof
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission, CoreStorageRevision
from branespace.kernel.ports.substrate.transactions import TransactionScope, TransactionScopeError


class SQLServerConversationSession:
    @property
    def admitted_history(self):
        return self._expected_history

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
        self.transactions = SQLServerUnitOfWork(
            connection, readonly=readonly, wait_for_locks=wait_for_locks
        )
        self.agent_run_policy = SQLServerAgentRunPolicyStore(
            connection, transactions=self.transactions
        )
        self.computer_delegation_policy = SQLServerComputerDelegationPolicyStore(
            connection, transactions=self.transactions
        )
        self.response_construction_selection = SQLServerResponseConstructionSelectionStore(
            connection, transactions=self.transactions
        )
        self._expected_history = expected_history
        self.history = SQLServerHistoryReader(
            connection, self.transactions, expected_store_id=expected_store_id
        )
        self.deletions = SQLServerAgentSessionDeletionStore(connection, self.transactions)
        self.events = SQLServerEventStore(connection, self.transactions)
        self.preparation_changes = SQLServerProfilePreparationSessionReader(
            connection,
            expected_store_id,
            is_snapshot_active=lambda: self._preparation_snapshot_active,
            transactions=self.transactions,
            expected_revision=expected_revision,
            expected_history=expected_history,
        )
        self.branes = SQLServerBraneStore(connection, self.transactions)
        self.structured_content = SQLServerStructuredContentStore(
            connection, self.transactions, require_readable=self.require_coherent_read
        )
        self.relations = SQLServerRelationStore(connection, self.transactions)
        self.notifications = SQLServerNotificationRepository(connection, self.transactions)
        self.idempotency = SQLServerCommandIdempotencyRegistry(connection, self.transactions)
        self.ownership = SQLServerResourceOwnershipStore(connection, self.transactions)
        self.domain_records = SQLServerDomainRecordProjectionStore(
            connection, transactions=self.transactions, ownership=self.ownership
        )
        self.record_fields = SQLServerDomainRecordFieldStore(
            connection,
            transactions=self.transactions,
            ownership=self.ownership,
        )
        self.local_identity = SQLServerLocalIdentityStore(
            connection, transactions=self.transactions
        )
        self.origin_attempts = SQLServerOriginAttemptStore(
            connection, transactions=self.transactions
        )
        self.managed_contexts = SQLServerManagedContextStore(
            connection, transactions=self.transactions
        )
        self.local_node_bindings = SQLServerLocalNodeBindingStore(
            connection, transactions=self.transactions
        )
        self.managed_identities = SQLServerManagedIdentityStore(
            connection, transactions=self.transactions
        )
        self.conversations = SQLServerConversationMetadataStore(
            connection, self.transactions, self.ownership
        )
        self.turns = SQLServerAgentSessionTurnStore(
            connection,
            self.transactions,
            self.conversations,
            history=self.history,
            expected_history=expected_history,
        )
        self.personal_turns = SQLServerPersonalTurnStore(
            connection,
            self.transactions,
            turns=self.turns,
            identities=self.local_identity,
            ownership=self.ownership,
            history=self.history,
            no_work_proof=idle_proof,
            expected_history=expected_history,
        )
        self.profile_history = SQLServerProfileHistoryReader(connection, self.transactions)
        self.presets = SQLServerAgentRunCompositionPresetStore(connection, self.transactions)
        self.managed_input_content = SQLServerManagedInputContentStore(
            connection,
            self.transactions,
            content=self.structured_content,
            presets=self.presets,
            require_readable=self.require_coherent_read,
        )
        self.embedding_presets = SQLServerModelEmbeddingTargetPresetStore(
            connection, self.transactions
        )
        self.sequential_presets = SQLServerSequentialAgentRunCompositionPresetStore(
            connection, self.transactions, legacy_only=True
        )
        self.agent_profile_presets = SQLServerSequentialAgentRunCompositionPresetStore(
            connection, self.transactions
        )
        self.sequential_revision_use = SQLServerSequentialPresetRevisionUse(
            connection,
            self.transactions,
            turns=self.turns,
            history=self.history,
            expected_history=expected_history,
        )
        self.computer_quarantine = SQLServerComputerQuarantineReader(connection, self.transactions)
        self.computer_executions = SQLServerComputerExecutionStore(
            connection, transactions=self.transactions
        )
        self.sequential_challenges = SQLServerSequentialRunChallengeStore(
            connection, transactions=self.transactions
        )
        self.function_tool_turns = SQLServerFunctionToolTurnStore(
            connection,
            self.transactions,
            turns=self.turns,
            events=self.events,
            branes=self.branes,
            relations=self.relations,
            challenges=self.sequential_challenges,
        )
        self.runtime = SQLServerRuntimeStore(connection, self.transactions)
        self.memory_authorizations = SQLServerMemoryRevectorizeJobAuthorizationStore(
            connection, self.transactions
        )
        self.artifact_approvals = SQLServerComputerArtifactApprovalStore(
            connection,
            self.transactions,
            events=self.events,
            branes=self.branes,
            history=self.history,
            expected_history=expected_history,
        )
        self.sequential_diagnostics = SQLServerSequentialDiagnosticReader(
            self._connection, self.transactions
        )
        self.client_setups = SQLServerOAuthClientSetupStore(self._connection, self.transactions)
        self.native_tool_checks = SQLServerNativeToolCheckStore(
            self._connection, transactions=self.transactions
        )
        self.tool_approvals = SQLServerToolOperationApprovalStore(
            connection, transactions=self.transactions
        )
        self.tool_invocations = SQLServerToolInvocationStore(
            connection, transactions=self.transactions
        )
        self.plugin_view_results = SQLServerPluginViewResultStore(
            connection,
            self.transactions,
            turns=self.function_tool_turns,
            invocations=self.tool_invocations,
            conversations=self.conversations,
            events=self.events,
            branes=self.branes,
            relations=self.relations,
        )
        self.direct_resource_invocations = SQLServerDirectResourceInvocationStore(
            self._connection, transactions=self.transactions
        )
        self.catalog_operations = SQLServerCatalogOperationStore(
            connection, transactions=self.transactions
        )
        self.recipient_acceptance = SQLServerRecipientAcceptanceStore(
            connection, transactions=self.transactions
        )
        self.remote_client_selections = SQLServerRemoteClientSelectionStore(
            connection, transactions=self.transactions
        )
        self.remote_sources = SQLServerRemoteSourceStore(connection, transactions=self.transactions)
        self.tool_rejections = SQLServerToolProposalRejectionStore(
            connection, transactions=self.transactions
        )
        self.sequential_delegations = SQLServerSequentialRunDelegationStore(
            connection, transactions=self.transactions
        )
        self.sequential_computer_operations = SQLServerSequentialComputerOperationStore(
            connection,
            self.transactions,
            delegations=self.sequential_delegations,
            runtime=self.runtime,
            events=self.events,
            history=self.history,
            expected_history=expected_history,
        )
        self.sequential_computer_approvals = SQLServerSequentialComputerApprovalStore(
            connection,
            self.transactions,
            delegations=self.sequential_delegations,
            quarantine=self.computer_quarantine,
            history=self.history,
            expected_history=expected_history,
        )
        self.plugin_activity = SQLServerPluginLifecycleActivityReader(
            connection,
            self.transactions,
            turns=self.turns,
            history=self.history,
            expected_history=expected_history,
        )
        self.routing_profiles = SQLServerRoutingProfileStore(connection, self.transactions)
        self.routing_attempts = SQLServerRoutingAttemptStore(connection, self.transactions)
        self.schedules = SQLServerScheduleStore(
            connection,
            self.transactions,
            content=self.structured_content,
            models=self.managed_input_content,
            require_readable=self.require_coherent_read,
        )
        self.channel_records = SQLServerRemoteChannelRecords(connection, self.transactions)
        self.lifecycle = SQLServerPluginLifecycleStore(connection, self.transactions)
        self.settings = SQLServerPluginSettingsStore(connection, self.transactions)
        self.settings_registry = SQLServerSettingsStore(connection, self.transactions)
        self.registry_sources = SQLServerPluginRegistrySourceStore(connection, self.transactions)
        self.operational_failures = SQLServerOperationalFailureStore(connection, self.transactions)
        self.relevance_projections = SQLServerRelevanceHostProjectionCoordinationStore(
            connection, transactions=self.transactions
        )
        self.background_work = SQLServerBackgroundWorkReader(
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
        self.relevance_queries = SQLServerRelevanceQueryOperationStore(
            connection, self.transactions
        )
        self.relevance_messages = SQLServerMessageRelevanceSource(connection)
        self.relevance_journal = SQLServerRelevanceProjectionJournalStore(
            connection,
            self.transactions,
            coordination=self.relevance_projections,
            require_readable=self.require_coherent_read,
        )
        self.relevance_generations = SQLServerRelevanceProjectionGenerationStore(
            connection,
            self.transactions,
            coordination=self.relevance_projections,
            journal=self.relevance_journal,
            require_readable=self.require_coherent_read,
        )
        self.message_vectors = SQLServerMessageVectorStore(
            connection,
            self.transactions,
            coordination=self.relevance_projections,
            require_readable=self.require_coherent_read,
        )
        self.record_vectors = SQLServerRecordVectorStore(self.message_vectors)
        self.memory_corpus = SQLServerMemoryCorpusStore(
            connection, self.transactions, require_readable=self.require_coherent_read
        )
        self.spatial_candidates = SQLServerSpatialCandidateReader(
            connection, ownership=self.ownership
        )
        self.domain_record_changes = SQLServerDomainRecordRelevanceChangeStore(connection)
        self.feedback = SQLServerFeedbackStore(connection, self.transactions)
        self.pending_inputs = SQLServerPendingInputStore(
            connection,
            self.transactions,
            content=self.managed_input_content,
            turns=self.turns,
            history=self.history,
            expected_history=expected_history,
        )
        self.intake = SQLServerDirectIntakeGuard(connection, self.transactions, self.pending_inputs)
        self.personal_inputs = SQLServerPersonalPendingInputStore(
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
        self.permissions = SQLServerPermissionGrantStore(connection, self.transactions)
        self.scoped_permissions = SQLServerScopedPermissionGrantStore(connection, self.transactions)
        self.connections = SQLServerConnectionStore(connection, self.transactions)
        self.enrolled_nodes = SQLServerEnrolledNodeStore(connection, transactions=self.transactions)

    def transaction(self):
        return self._transaction()

    def admission_transaction(self):
        return self._transaction(defer_unstarted=True)

    @contextmanager
    def _transaction(self, *, defer_unstarted=False):
        try:
            with self.transactions.transaction(defer_unstarted=defer_unstarted) as scope:
                self.require_participants(scope)
                yield scope
                self.require_participants(scope)
        except BaseException:
            if self._idle_proof is not None:
                self._idle_proof.fail()
            raise

    def transaction_utc_timestamp(self, scope):
        self.require_participants(scope)
        return native_row(
            self._connection,
            "SELECT CONVERT(nvarchar(19),SYSUTCDATETIME(),126)+N'Z' AS value ",
        )["value"]

    def sequential_initialization_runtime(self, *, scope, job_id, run_id):
        self.require_participants(scope)
        return SQLServerSequentialInitializationRuntimeStore(
            self._connection,
            transactions=self.transactions,
            scope=scope,
            job_id=job_id,
            run_id=run_id,
        )

    def require_active(self, scope):
        self.require_participants(scope)

    def require_rolled_back(self, scope):
        if self.transactions._connection is not self._connection:
            raise TransactionScopeError("Rollback proof belongs to another storage session.")
        self.transactions.require_rolled_back(scope)

    def settings_schema_reader(self, resolver):
        return SQLServerPluginSettingsSchemaCurrentReader(
            connection=self._connection, transactions=self.transactions, resolver=resolver
        )

    def authorization_ceremony_store(
        self, *, require_parents_current, require_presenter_decision, require_coordinator_start
    ):
        from branespace.data_layer.sqlserver.tools.authorization_ceremonies import (
            SQLServerAuthorizationCeremonyStore,
        )

        return SQLServerAuthorizationCeremonyStore(
            self._connection,
            transactions=self.transactions,
            require_parents_current=require_parents_current,
            require_presenter_decision=require_presenter_decision,
            require_coordinator_start=require_coordinator_start,
        )

    def registration_store(self, *, require_origin_current):
        return SQLServerAuthorizationRegistrationStore(
            self._connection,
            transactions=self.transactions,
            require_origin_current=require_origin_current,
        )

    def registration_selection_store(self, *, require_choice_current):
        return SQLServerAuthorizationRegistrationSelectionStore(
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
            self.conversations,
            self.ownership,
            self.local_identity,
            self.managed_identities,
            self.managed_contexts,
            self.local_node_bindings,
            self.origin_attempts,
        ):
            self.transactions.require_active_for_connection(
                scope, connection=participant._connection
            )
        self.history.require_current(self._expected_history, scope=scope)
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
        from branespace.data_layer.sqlserver.database.snapshots import authority_snapshot

        self._require_read_participants()
        self.transactions.require_readable(self._connection)
        with authority_snapshot(self._connection, self.transactions):
            pass

    @contextmanager
    def read_snapshot(self):
        if self._idle_proof is not None:
            self._idle_proof.begin_snapshot()
        try:
            self._require_read_participants()
            with self.transactions.read_snapshot():
                self.history.require_current(self._expected_history)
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


@dataclass(frozen=True, slots=True)
class SQLServerConversationProofProvider:
    destination: SQLServerDestination
    expected_store_id: str
    expected_revision: CoreStorageRevision | None = None
    expected_history: CoreHistoryAdmission | None = None
    _no_work_proof: NoWorkProof = field(
        default_factory=NoWorkProof, init=False, repr=False, compare=False
    )

    @contextmanager
    def session(
        self, *, readonly: bool = False, wait_for_locks: bool = True
    ) -> Iterator[SQLServerConversationSession]:
        proof = self._no_work_proof.lease(readonly=readonly)
        cleanup = SQLServerCleanupReceipt()
        try:
            with open_connection(self.destination, cleanup_receipt=cleanup) as connection:
                require_session_admission(
                    connection,
                    expected_store_id=self.expected_store_id,
                    expected_revision=self.expected_revision,
                    expected_history=self.expected_history,
                )
                yield SQLServerConversationSession(
                    connection,
                    self.expected_store_id,
                    expected_revision=self.expected_revision,
                    expected_history=self.expected_history,
                    idle_proof=proof,
                    readonly=readonly,
                    wait_for_locks=wait_for_locks,
                )
        except BaseException:
            proof.fail()
            raise
        else:
            proof.finish_session(clean=cleanup.confirmed)

    def runtime_session(self, *, readonly: bool = False):
        return self.session(readonly=readonly)

    def preparation_reader(self):
        return SQLServerProfilePreparationChangeReader(
            self.destination,
            self.expected_store_id,
            expected_revision=self.expected_revision,
            expected_history=self.expected_history,
        )
