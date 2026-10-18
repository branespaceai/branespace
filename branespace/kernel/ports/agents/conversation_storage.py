"""The persistence participants used by conversation creation and metadata reads.

This is a bounded composition contract, not a complete Core backend contract or
permission to expose a partially implemented backend through onboarding.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Literal, Protocol

from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionRecord
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission, CoreStorageUnavailable
from branespace.kernel.ports.agents.agent_run_composition_presets import (
    AgentRunCompositionPresetStore,
)
from branespace.kernel.ports.agents.conversation_deletions import ConversationDeletionStore
from branespace.kernel.ports.agents.direct_turns import (
    DirectConversationIntakeGuard,
    DirectConversationTurnStore,
)
from branespace.kernel.ports.agents.origin_attempts import OriginAttemptStore
from branespace.kernel.ports.agents.pending_inputs import (
    ManagedInputContentStore,
    PendingInputStore,
)
from branespace.kernel.ports.agents.personal_pending_inputs import PersonalPendingInputStore
from branespace.kernel.ports.agents.personal_turns import FunctionToolTurnStore, PersonalTurnStore
from branespace.kernel.ports.agents.routing import RoutingAttemptStore, RoutingProfileStore
from branespace.kernel.ports.agents.sequential_agent_run_composition_presets import (
    SequentialAgentRunCompositionPresetRevisionUse,
    SequentialAgentRunCompositionPresetStore,
)
from branespace.kernel.ports.agents.sequential_computer_executions import (
    SequentialRunComputerExecutionStore,
)
from branespace.kernel.ports.agents.sequential_computer_operation_approvals import (
    SequentialComputerOperationApprovalStore,
)
from branespace.kernel.ports.agents.sequential_run_challenges import SequentialRunChallengeStore
from branespace.kernel.ports.agents.sequential_run_delegations import SequentialRunDelegationStore
from branespace.kernel.ports.computer.artifact_approvals import ComputerArtifactApprovalStore
from branespace.kernel.ports.computer.computer_executions import (
    ComputerExecutionStore,
    ComputerQuarantineReader,
)
from branespace.kernel.ports.extensions.configuration import PluginConfigurationSettings
from branespace.kernel.ports.extensions.domain_records import (
    DomainRecordChangeStore,
    DomainRecordProjectionStore,
)
from branespace.kernel.ports.extensions.plugins import (
    PluginLifecycleActivityReader,
    PluginLifecycleStore,
)
from branespace.kernel.ports.extensions.preparation_changes import ProfilePreparationChangeQuery
from branespace.kernel.ports.extensions.record_fields import DomainRecordFieldStore
from branespace.kernel.ports.extensions.runtime import RuntimeStore
from branespace.kernel.ports.extensions.view_results import PluginViewResultStore
from branespace.kernel.ports.external_authorizations.ceremonies import (
    ExternalAuthorizationCeremonyStore,
)
from branespace.kernel.ports.external_authorizations.registrations import (
    ExternalClientSetupStore,
    ExternalRegistrationStore,
)
from branespace.kernel.ports.external_authorizations.resources import (
    ExternalResourceInvocationStore,
)
from branespace.kernel.ports.external_authorizations.selections import (
    ExternalRegistrationSelectionStore,
)
from branespace.kernel.ports.governance.agent_run_policy import AgentRunPolicyStore
from branespace.kernel.ports.governance.authority_storage import (
    AuthorityConnections,
    AuthorityScopedPermissions,
)
from branespace.kernel.ports.governance.command_idempotency import CommandIdempotencyRegistry
from branespace.kernel.ports.governance.computer_delegation_policy import (
    ComputerDelegationPolicyStore,
)
from branespace.kernel.ports.governance.enrolled_nodes import EnrolledNodeStore
from branespace.kernel.ports.governance.identity import LocalIdentityStore
from branespace.kernel.ports.governance.local_nodes import LocalNodeBindingStore
from branespace.kernel.ports.governance.managed_contexts import ManagedContextStore
from branespace.kernel.ports.governance.managed_identity import ManagedIdentityStore
from branespace.kernel.ports.governance.permissions import PermissionGrantCurrentReader
from branespace.kernel.ports.governance.remote_channels import RemoteChannelRecords
from branespace.kernel.ports.governance.resource_ownership import ResourceOwnershipStore
from branespace.kernel.ports.memory.corpus import MemoryCorpusStore
from branespace.kernel.ports.memory.memory_revectorizations import (
    MemoryRevectorizeJobAuthorizationStore,
)
from branespace.kernel.ports.models.model_embedding_target_presets import (
    ModelEmbeddingTargetPresetStore,
)
from branespace.kernel.ports.relevance.message_vectors import MessageVectorStore
from branespace.kernel.ports.relevance.projection_generations import (
    RelevanceProjectionGenerationStore,
)
from branespace.kernel.ports.relevance.projection_journal import RelevanceProjectionJournalStore
from branespace.kernel.ports.relevance.record_vectors import RecordVectorStore
from branespace.kernel.ports.relevance.relevance_projections import (
    RelevanceHostProjectionCoordinationStore,
)
from branespace.kernel.ports.relevance.relevance_queries import RelevanceQueryOperationStore
from branespace.kernel.ports.relevance.relevance_sources import RelevanceMessageSourceStore
from branespace.kernel.ports.relevance.spatial_candidates import SpatialSemanticCandidateReader
from branespace.kernel.ports.scheduling.store import ScheduleStore
from branespace.kernel.ports.substrate.branes import BraneStore
from branespace.kernel.ports.substrate.events import EventAppender, EventReadResult
from branespace.kernel.ports.substrate.feedback import FeedbackStore
from branespace.kernel.ports.substrate.notifications import (
    BackgroundWorkReader,
    NotificationRepository,
)
from branespace.kernel.ports.substrate.objects import StructuredContentStore
from branespace.kernel.ports.substrate.relations import RelationStore
from branespace.kernel.ports.substrate.settings import ResponseConstructionSelectionStore
from branespace.kernel.ports.substrate.status import OperationalFailureStore
from branespace.kernel.ports.substrate.storage import CoreHistoryReader
from branespace.kernel.ports.substrate.transactions import (
    RollbackVerifyingTransactionManager,
    TransactionScope,
)
from branespace.kernel.ports.tools.approvals import ToolOperationApprovalStore
from branespace.kernel.ports.tools.catalog_operations import CatalogOperationStore
from branespace.kernel.ports.tools.inspection import (
    ProfileHistoryReader,
    SequentialDiagnosticReader,
)
from branespace.kernel.ports.tools.invocations import ToolInvocationStore
from branespace.kernel.ports.tools.native_checks import NativeToolCheckStore
from branespace.kernel.ports.tools.recipient_acceptance import RecipientAcceptanceStore
from branespace.kernel.ports.tools.rejections import ToolProposalRejectionStore
from branespace.kernel.ports.tools.remote_client_selections import RemoteClientSelectionStore
from branespace.kernel.ports.tools.remote_sources import RemoteSourceStore


class ConversationStorageError(CoreStorageUnavailable):
    """Content-free failure to open or use the selected conversation storage."""


class ConversationEventStore(EventAppender, Protocol):
    def head_sequence(self) -> int:
        """Latest visible event sequence in the caller's snapshot, or zero if empty."""
        ...

    def read_results_after(
        self, *, after_sequence: int, limit: int, event_type: str | None = None
    ) -> tuple[EventReadResult, ...]:
        """Read at most 100 append-ordered rows, including invalid-row diagnostics."""
        ...

    def get_event(self, event_id: str) -> Event | None: ...

    def get_event_at_sequence(self, sequence: int) -> Event | None: ...

    def list_events(self) -> tuple[Event, ...]: ...

    def list_events_by_type(
        self,
        *,
        event_types: tuple[str, ...],
        limit: int | None = None,
        move_id: str | None = None,
        invocation_id: str | None = None,
        job_id: str | None = None,
        run_id: str | None = None,
        operation_id: str | None = None,
        parent_operation_id: str | None = None,
        capability_name: str | None = None,
        after_sequence: int | None = None,
    ) -> tuple[Event, ...]:
        """Append-ordered facts; supplied correlations match exact JSON strings before LIMIT."""
        ...

    def list_events_for_job_or_run(self, *, job_id: str, run_id: str) -> tuple[Event, ...]:
        """Complete append-ordered history with exact string correlation IDs."""
        ...

    def list_events_for_run_by_type(
        self, *, run_id: str, event_type: str, limit: int, operation_id: str | None = None
    ) -> tuple[Event, ...]:
        """Bounded append-ordered facts; exact Run/operation strings filter before LIMIT."""
        ...


class ConversationMetadataStore(Protocol):
    def corpus_revision_watermarks(
        self,
        *,
        event_types: tuple[str, ...],
        feedback_event_type: str,
        projection_job_type: str,
    ) -> tuple[int, int]:
        """Coherent (overall, non-feedback) event watermarks for presentation invalidation.

        Non-feedback includes the supplied event types and kernel runtime Job
        creation/state facts for the supplied projection Job type. Feedback
        contributes only to overall. Empty populations have watermark zero.
        """
        ...

    def latest_metadata_events(self, conversation_id: str) -> tuple[Event, ...]: ...

    def private_message_relation_ids(
        self,
        principal_scope: PrincipalScope,
        *,
        event_id: str,
        relation_type: str,
        limit: int,
    ) -> tuple[str, ...]:
        """Scope message-to-event candidates before LIMIT, ordered by creation and ID.

        The caller must validate canonical relation and parent facts before disclosure.
        """
        ...

    def update_session_metadata(
        self,
        *,
        conversation_id: str,
        expected_revision: int,
        title_override: str | None,
        archived: bool,
        event_id: str,
        event_sequence: int,
        timestamp: str,
    ) -> AgentSessionRecord: ...

    def insert_session_metadata(
        self,
        *,
        conversation_id: str,
        source_event_id: str,
        source_event_sequence: int,
        timestamp: str,
    ) -> AgentSessionRecord: ...

    def get_session(self, conversation_id: str) -> AgentSessionRecord | None: ...

    def list_sessions(
        self, *, limit: int, include_archived: bool = False
    ) -> tuple[AgentSessionRecord, ...]: ...

    def get_private_session(
        self, conversation_id: str, principal_scope: PrincipalScope
    ) -> AgentSessionRecord | None: ...

    def list_private_sessions(
        self,
        principal_scope: PrincipalScope,
        *,
        limit: int,
        include_archived: bool = False,
        order_by: Literal["updated_desc", "created_asc"] = "updated_desc",
    ) -> tuple[AgentSessionRecord, ...]:
        """Scope before LIMIT; exact IDs break timestamp ties in the selected direction."""
        ...


class ConversationStorageSession(Protocol):
    def authorization_ceremony_store(
        self,
        *,
        require_parents_current: Callable[..., None],
        require_presenter_decision: Callable[..., None],
        require_coordinator_start: Callable[..., None],
    ) -> ExternalAuthorizationCeremonyStore: ...

    def registration_selection_store(
        self, *, require_choice_current: Callable[[object, TransactionScope], None]
    ) -> ExternalRegistrationSelectionStore: ...

    def registration_store(
        self, *, require_origin_current: Callable[[object, TransactionScope], None]
    ) -> ExternalRegistrationStore:
        """Bind validated registration publication to this exact session and transaction owner."""
        ...

    domain_records: DomainRecordProjectionStore
    record_fields: DomainRecordFieldStore
    structured_content: StructuredContentStore
    message_vectors: MessageVectorStore
    record_vectors: RecordVectorStore
    memory_corpus: MemoryCorpusStore
    relevance_journal: RelevanceProjectionJournalStore
    relevance_generations: RelevanceProjectionGenerationStore
    managed_input_content: ManagedInputContentStore
    domain_record_changes: DomainRecordChangeStore
    local_identity: LocalIdentityStore
    agent_run_policy: AgentRunPolicyStore
    computer_delegation_policy: ComputerDelegationPolicyStore
    response_construction_selection: ResponseConstructionSelectionStore
    history: CoreHistoryReader

    @property
    def admitted_history(self) -> CoreHistoryAdmission | None:
        """Exact caller-supplied pin, never discovered or renewed from database state.

        None retains the unenrolled-initial-history requirement. Consumers may use
        this pin as their default expectation; an explicitly retained pin still wins.
        """
        ...

    deletions: ConversationDeletionStore
    transactions: RollbackVerifyingTransactionManager
    plugin_activity: PluginLifecycleActivityReader
    lifecycle: PluginLifecycleStore
    settings: PluginConfigurationSettings
    turns: DirectConversationTurnStore
    function_tool_turns: FunctionToolTurnStore
    personal_turns: PersonalTurnStore
    personal_inputs: PersonalPendingInputStore
    presets: AgentRunCompositionPresetStore
    routing_profiles: RoutingProfileStore
    routing_attempts: RoutingAttemptStore
    channel_records: RemoteChannelRecords
    schedules: ScheduleStore
    embedding_presets: ModelEmbeddingTargetPresetStore
    sequential_presets: SequentialAgentRunCompositionPresetStore
    agent_profile_presets: SequentialAgentRunCompositionPresetStore
    sequential_revision_use: SequentialAgentRunCompositionPresetRevisionUse
    computer_executions: ComputerExecutionStore
    computer_quarantine: ComputerQuarantineReader
    sequential_computer_operations: SequentialRunComputerExecutionStore
    sequential_computer_approvals: SequentialComputerOperationApprovalStore
    runtime: RuntimeStore
    memory_authorizations: MemoryRevectorizeJobAuthorizationStore
    tool_approvals: ToolOperationApprovalStore
    native_tool_checks: NativeToolCheckStore
    client_setups: ExternalClientSetupStore
    sequential_diagnostics: SequentialDiagnosticReader
    artifact_approvals: ComputerArtifactApprovalStore
    tool_invocations: ToolInvocationStore
    plugin_view_results: PluginViewResultStore
    direct_resource_invocations: ExternalResourceInvocationStore
    tool_rejections: ToolProposalRejectionStore
    remote_sources: RemoteSourceStore
    recipient_acceptance: RecipientAcceptanceStore
    catalog_operations: CatalogOperationStore
    remote_client_selections: RemoteClientSelectionStore
    sequential_delegations: SequentialRunDelegationStore
    sequential_challenges: SequentialRunChallengeStore
    operational_failures: OperationalFailureStore
    relevance_projections: RelevanceHostProjectionCoordinationStore
    relevance_queries: RelevanceQueryOperationStore
    relevance_messages: RelevanceMessageSourceStore
    spatial_candidates: SpatialSemanticCandidateReader
    feedback: FeedbackStore
    notifications: NotificationRepository
    background_work: BackgroundWorkReader
    profile_history: ProfileHistoryReader
    preparation_changes: ProfilePreparationChangeQuery
    intake: DirectConversationIntakeGuard
    pending_inputs: PendingInputStore
    permissions: PermissionGrantCurrentReader
    scoped_permissions: AuthorityScopedPermissions
    connections: AuthorityConnections
    enrolled_nodes: EnrolledNodeStore
    events: ConversationEventStore
    branes: BraneStore
    relations: RelationStore
    idempotency: CommandIdempotencyRegistry
    managed_identities: ManagedIdentityStore
    managed_contexts: ManagedContextStore
    local_node_bindings: LocalNodeBindingStore
    origin_attempts: OriginAttemptStore
    conversations: ConversationMetadataStore
    ownership: ResourceOwnershipStore

    def transaction_utc_timestamp(self, scope: TransactionScope) -> str:
        """Read database UTC in seconds after this exact writer is admitted."""
        ...

    def sequential_initialization_runtime(
        self, *, scope: TransactionScope, job_id: str, run_id: str
    ) -> RuntimeStore:
        """One-use preallocated lifecycle IDs on this exact writer."""
        ...

    def require_participants(self, scope: TransactionScope) -> None:
        """Validate that the scope protects every exact session participant."""
        ...

    def transaction(self) -> AbstractContextManager[TransactionScope]: ...

    def admission_transaction(self) -> AbstractContextManager[TransactionScope]:
        """Admit the same writer, with optional proven pre-body contention deferral.

        Only TransactionAdmissionBusy certifies that the caller body never began
        and admission changed no durable state. Body, commit and uncertain
        rollback failures retain their ordinary outcomes; this grants no retry.
        """
        ...

    def require_active(self, scope: TransactionScope) -> None: ...

    def require_rolled_back(self, scope: TransactionScope | None) -> None:
        """Prove this exact session's writer confirmed abort; never infer absence."""
        ...

    def read_snapshot(self) -> AbstractContextManager[None]: ...

    def require_coherent_read(self) -> None:
        """Require this session's existing writer or stable read; never open a new snapshot."""
        ...


class ConversationStorageProvider(Protocol):
    def session(
        self, *, readonly: bool = False, wait_for_locks: bool = True
    ) -> AbstractContextManager[ConversationStorageSession]:
        """False declines lock contention promptly; it does not bound network I/O."""
        ...
