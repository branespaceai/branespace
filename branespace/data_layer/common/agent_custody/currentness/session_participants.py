"""Connection and history custody shared by the native conversation session adapters."""

from __future__ import annotations

from branespace.data_layer.common.transactions.admission import observed_participant_history
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission, CoreStorageUnavailable
from branespace.kernel.ports.substrate.transactions import TransactionScope, TransactionScopeError


class ConversationSessionParticipants:
    """Verify every participant against the connection that owns a conversation session."""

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

    def require_rolled_back(self, scope):
        if self.transactions._connection is not self._connection:
            raise TransactionScopeError("Rollback proof belongs to another storage session.")
        self.transactions.require_rolled_back(scope)
