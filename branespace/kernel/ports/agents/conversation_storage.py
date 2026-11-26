"""The persistence participants used by conversation creation and metadata reads.

This is a bounded composition contract, not a complete Core backend contract or
permission to expose a partially implemented backend through onboarding.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from typing import Any, Protocol

from branespace.kernel.domain.agents.scheduling.collections import ScheduleWorkAvailability
from branespace.kernel.domain.extensions.preparation_changes import ProfilePreparationChangeCursor
from branespace.kernel.domain.governance.http_command_authority import LocalShellBrowserBinding
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant
from branespace.kernel.domain.model_context.compaction import CompactionProgress
from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionBaseGeneration,
)
from branespace.kernel.domain.relevance.query_operations import RelevanceQueryOperationRecord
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
from branespace.kernel.ports.agents.personal_turns import (
    AgentWorkAvailability as AgentWorkAvailability,
)
from branespace.kernel.ports.agents.personal_turns import (
    ConversationMetadataStore,
    FunctionToolTurnStore,
    PersonalTurnStore,
)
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
from branespace.kernel.ports.agents.sequential_run_delegations import (
    SequentialRunDelegationStore,
    SequentialRunTerminalCommand,
    SequentialRunTerminalFacts,
    SequentialRunTerminalResult,
)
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
from branespace.kernel.ports.extensions.runtime import RuntimeCommands, RuntimeStore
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
    OAuthResourceReadOwner,
)
from branespace.kernel.ports.external_authorizations.selections import (
    ExternalRegistrationSelectionStore,
)
from branespace.kernel.ports.governance.agent_run_policy import AgentRunPolicyStore
from branespace.kernel.ports.governance.authority_storage import (
    AuthorityConnections,
    AuthorityScopedPermissions,
    RuntimeAuthorityFacts,
    RuntimeAuthorityRequest,
)
from branespace.kernel.ports.governance.command_idempotency import CommandIdempotencyRegistry
from branespace.kernel.ports.governance.computer_delegation_policy import (
    ComputerDelegationPolicyStore,
)
from branespace.kernel.ports.governance.enrolled_nodes import EnrolledNodeStore
from branespace.kernel.ports.governance.identity import LocalIdentityStore
from branespace.kernel.ports.governance.local_nodes import LocalNodeBindingStore
from branespace.kernel.ports.governance.managed_contexts import ManagedContextStore
from branespace.kernel.ports.governance.managed_identity import (
    ManagedConversationInspection,
    ManagedConversationInspectionRequest,
    ManagedIdentityStore,
)
from branespace.kernel.ports.governance.permissions import PermissionGrantCurrentReader
from branespace.kernel.ports.governance.remote_channels import RemoteChannelRecords
from branespace.kernel.ports.governance.resource_ownership import ResourceOwnershipStore
from branespace.kernel.ports.memory.corpus import MemoryCorpusStore
from branespace.kernel.ports.memory.currentness import (
    MemoryCurrentnessStorageProvider,
    MemoryParticipantFacts,
    MemoryParticipantFactsRequest,
)
from branespace.kernel.ports.memory.memory_revectorizations import (
    MemoryRevectorizeJobAuthorizationStore,
)
from branespace.kernel.ports.models.context_journal import (
    ContextBeginCommand,
    ContextProgressCommand,
    ContextStorageSession,
)
from branespace.kernel.ports.models.currentness import (
    ContextCurrentnessFacts,
    ContextCurrentnessRequest,
)
from branespace.kernel.ports.models.model_embedding_target_presets import (
    ModelEmbeddingTargetPresetStore,
)
from branespace.kernel.ports.relevance.message_vectors import MessageVectorStore
from branespace.kernel.ports.relevance.planning_current import (
    ProjectionPlanningCurrentFacts,
    ProjectionPlanningCurrentRequest,
    ProjectionPlanningFixedFacts,
)
from branespace.kernel.ports.relevance.projection_commands import (
    ProjectionJobAcquisition,
    ProjectionReceiptSettlement,
)
from branespace.kernel.ports.relevance.projection_current import (
    ProjectionOperationCurrentRequest,
    ProjectionOperationObservation,
)
from branespace.kernel.ports.relevance.projection_generations import (
    RelevanceProjectionGenerationStore,
)
from branespace.kernel.ports.relevance.projection_journal import RelevanceProjectionJournalStore
from branespace.kernel.ports.relevance.query_commands import (
    QueryAuthorityBinding,
    QueryNonceConsumption,
    QueryOperationCreation,
)
from branespace.kernel.ports.relevance.record_vectors import RecordVectorStore
from branespace.kernel.ports.relevance.relevance_projections import (
    RelevanceHostProjectionCoordinationRecord,
    RelevanceHostProjectionCoordinationStore,
)
from branespace.kernel.ports.relevance.relevance_queries import (
    RelevanceCompletedFocusFacts,
    RelevanceCompletedFocusRequest,
    RelevanceQueryAuthorityFacts,
    RelevanceQueryAuthorityRequest,
    RelevanceQueryOperationStore,
    _RelevanceSessionFacts,
)
from branespace.kernel.ports.relevance.relevance_sources import RelevanceMessageSourceStore
from branespace.kernel.ports.relevance.spatial_candidates import SpatialSemanticCandidateReader
from branespace.kernel.ports.scheduling.store import ScheduleStore
from branespace.kernel.ports.substrate.branes import BraneCommands, BraneStore
from branespace.kernel.ports.substrate.events import (
    CanonicalEventAppend,
    EventAppender,
    EventReadResult,
    EventReadWindow,
)
from branespace.kernel.ports.substrate.feedback import FeedbackStore
from branespace.kernel.ports.substrate.notifications import (
    BackgroundWorkReader,
    NotificationRepository,
)
from branespace.kernel.ports.substrate.objects import StructuredContentStore
from branespace.kernel.ports.substrate.relations import RelationStore
from branespace.kernel.ports.substrate.settings import (
    ResponseConstructionSelectionStore,
    SettingsStore,
)
from branespace.kernel.ports.substrate.status import OperationalFailureStore
from branespace.kernel.ports.substrate.storage import CoreHistoryReader
from branespace.kernel.ports.substrate.transactions import (
    CoreWriterReadObservation,
    RollbackVerifyingTransactionManager,
    TransactionScope,
)
from branespace.kernel.ports.tools.approvals import ToolOperationApprovalStore
from branespace.kernel.ports.tools.catalog_operations import CatalogOperationStore
from branespace.kernel.ports.tools.currentness import (
    FunctionToolCurrentnessFacts,
    FunctionToolCurrentnessRequest,
    FunctionToolInvocationCurrentnessFacts,
    FunctionToolInvocationCurrentnessRequest,
    FunctionToolMoveCurrentnessRequest,
    ModelMoveReceiptFacts,
    ModelMoveReceiptRequest,
)
from branespace.kernel.ports.tools.inspection import (
    ProfileHistoryReader,
    SequentialDiagnosticReader,
)
from branespace.kernel.ports.tools.invocations import ToolInvocationStore
from branespace.kernel.ports.tools.model_settlement import FunctionToolModelSettlementWriter
from branespace.kernel.ports.tools.model_start import (
    FunctionToolModelStartCommand,
    FunctionToolModelStartFacts,
    FunctionToolModelStartResult,
)
from branespace.kernel.ports.tools.native_checks import NativeToolCheckStore
from branespace.kernel.ports.tools.native_start import (
    FunctionToolNativeStartCommand,
    FunctionToolNativeStartResult,
)
from branespace.kernel.ports.tools.recipient_acceptance import RecipientAcceptanceStore
from branespace.kernel.ports.tools.rejections import ToolProposalRejectionStore
from branespace.kernel.ports.tools.remote_client_selections import RemoteClientSelectionStore
from branespace.kernel.ports.tools.remote_sources import RemoteSourceStore


class ConversationStorageError(CoreStorageUnavailable):
    """Content-free failure to open or use the selected conversation storage."""


class ConversationEventStore(EventAppender, Protocol):
    def append_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        event_type: str,
        actor_id: str | None,
        source: str,
        payload: Mapping[str, Any],
    ) -> Event:
        """Append one canonical fact as an owned command within the exact supplied writer."""
        ...

    def head_sequence(self) -> int:
        """Latest visible event sequence in the caller's snapshot, or zero if empty."""
        ...

    def read_results_after(
        self, *, after_sequence: int, limit: int, event_type: str | None = None
    ) -> tuple[EventReadResult, ...]:
        """Read at most 100 append-ordered rows, including invalid-row diagnostics."""
        ...

    def get_event(self, event_id: str) -> Event | None: ...

    def get_events(self, event_ids: tuple[str, ...]) -> tuple[Event | None, ...]:
        """Aligned exact-ID rows in the caller's snapshot/writer, in fixed native chunks.

        Missing IDs remain None, duplicate inputs retain every position, and
        existing Event decoding failures remain errors. No total-history cap,
        canonical-row deduplication, authorization or retained cache is implied.
        """
        ...

    def read_event_windows(
        self, windows: tuple[EventReadWindow, ...]
    ) -> tuple[tuple[Event, ...], ...]:
        """Aligned bounded windows in this owner; fixed chunks, no acquisition/cache."""
        ...

    def get_event_at_sequence(self, sequence: int) -> Event | None: ...

    def list_events(self) -> tuple[Event, ...]: ...

    def read_context_record_window(
        self, *, namespace: str, event_type: str, before_sequence: int | None = None
    ) -> tuple[Event, ...]:
        """At most 33 newest canonical generation/selection records in this snapshot.

        Namespace is only a metadata selector. Readers verify complete ancestry;
        this query grants no source, history or model-disclosure authority.
        """
        ...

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


class ConversationStorageSession(
    ContextStorageSession,
    FunctionToolModelSettlementWriter,
    _RelevanceSessionFacts,
    Protocol,
):
    def read_browser_binding(self, binding_id: str) -> LocalShellBrowserBinding | None:
        """Canonical local-browser binding in this operation's admitted read or writer."""
        ...

    def oauth_resource_reader(self) -> object:
        """Acquire ordinary OAuth facts within the selected observation phase.

        Only immutable selectors survive a call. The host performs current policy
        checks from the acquired facts, then independently confirms the phase.
        """
        ...

    def oauth_source_reader(self) -> object:
        """Acquire current sign-in inputs inside the existing owned storage phase.

        This host-only reader carries adapter routines and immutable selectors;
        it retains no observed facts or permission decision across phases.
        """
        ...

    def oauth_refresh_reader(self) -> object:
        """Create the closed host reader for explicit OAuth refresh phases.

        The reader retains captured storage pins and immutable query coordinates,
        never observed authority. Each acquisition supplies fresh validated facts
        to observation_phase; its confirmation runs on an independent transport.
        This factory exposes neither native SQL nor a public plugin callback.
        """
        ...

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

    def require_observed_history(
        self, expected: CoreHistoryAdmission | None
    ) -> CoreHistoryAdmission:
        """Require exact history in this active observation, without another storage read.

        Outside an observation phase, inspect current history using the ordinary
        admission rules. An active phase never adopts a missing or different pin.
        """
        ...

    def memory_participant_facts(
        self,
        request: MemoryParticipantFactsRequest,
        *,
        scope: TransactionScope | None = None,
    ) -> MemoryParticipantFacts:
        """Read raw facts inside this admitted read or exact serialized writer.

        The parent retains callback, snapshot and cleanup custody. Writers must
        supply their exact scope. No result carries authority or advances a
        publication frontier before the enclosing owner settles successfully.
        """
        ...

    deletions: ConversationDeletionStore
    transactions: RollbackVerifyingTransactionManager
    plugin_activity: PluginLifecycleActivityReader
    lifecycle: PluginLifecycleStore
    settings: PluginConfigurationSettings
    settings_registry: SettingsStore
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
    runtime_commands: RuntimeCommands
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
    brane_commands: BraneCommands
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

    def sequential_initialization_commands(
        self, *, scope: TransactionScope, job_id: str, run_id: str
    ) -> RuntimeCommands:
        """Canonical commands with one-use preallocated IDs on this writer."""
        ...

    def require_participants(self, scope: TransactionScope) -> None:
        """Validate that the scope protects every exact session participant."""
        ...

    def require_participant_lifetime(self, scope: TransactionScope) -> None:
        """Check local scope/thread and same-session membership without SQL.

        This grants no storage admission, native identity proof or authority.
        The operation owner must retain boundary admission and history checks;
        callback mutation guards and effect authorization remain independent.
        """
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

    def observation_phase(
        self, acquire, confirm, *, writer: bool = False, defer_unstarted: bool = False
    ):
        """Own a fresh phase with trusted acquisition and explicit confirmation.

        The native owner validates caller-pinned admission before yielding facts.
        These host participants are never public request or plugin callbacks.
        A read may omit confirmation; supplied read confirmation runs after cleanup.
        A writer may request proven pre-admission contention as safe deferral.
        """
        ...

    def prepare_sequential_terminal(
        self,
        *,
        job_id: str,
        run_id: str,
        delegation_id: str,
        expected_move_count: int,
        scope: TransactionScope,
    ) -> SequentialRunTerminalFacts:
        """Acquire bounded terminal roots once in the original serialized writer.

        The fixed terminal command consumes an exact private copy. Neither
        caller mutation nor any intervening writer/callback change is admitted.
        """
        ...

    def read_terminal_run_receipt(self, locator, *, scope: TransactionScope):
        """Classify this single-Move Run and confirm the writer at the same post-write cut."""
        return NotImplemented

    def apply_sequential_terminal(
        self,
        command: SequentialRunTerminalCommand,
        *,
        scope: TransactionScope,
    ) -> SequentialRunTerminalResult:
        """Apply fixed terminal writes in the original admitted writer.

        Host checks precede this callback-free tail; any fragment failure poisons
        the whole owner. Result remains provisional through commit and cleanup.
        """
        ...

    def prepare_function_tool_model_start(
        self,
        *,
        job_id: str,
        run_id: str,
        delegation_id: str,
        scope: TransactionScope,
    ) -> FunctionToolModelStartFacts:
        """Acquire claim facts once inside their original serialized writer."""
        ...

    def apply_function_tool_model_start(
        self,
        command: FunctionToolModelStartCommand,
        *,
        scope: TransactionScope,
    ) -> FunctionToolModelStartResult:
        """Apply one fixed model start under this exact original admitted writer.

        The result remains provisional until the owner confirms commit and native
        cleanup. Failure poisons the whole writer, including a caught failure.
        No callback runs during application and generic exit guards remain.
        """
        ...

    def apply_function_tool_native_start(
        self,
        command: FunctionToolNativeStartCommand,
        *,
        scope: TransactionScope,
    ) -> FunctionToolNativeStartResult:
        """Fixed Web/Image intent tail; provisional until owner cleanup and readback.

        Host admission precedes this tail under the original native witness.
        Any failure poisons the whole writer, including a caught failure.
        """
        ...

    def inspect_model_move_receipt(
        self,
        request: ModelMoveReceiptRequest,
        *,
        scope: TransactionScope,
    ) -> ModelMoveReceiptFacts:
        """Inspect exact receipt facts inside this writer without another acquisition.

        The caller validates these provisional facts before commit. They grant no
        continuation until the writer confirms commit and native cleanup.
        """
        ...

    def observe_core_writer_reads(self, *, scope: TransactionScope) -> CoreWriterReadObservation:
        """Compare fixed-Core facts within the exact original selected writer.

        An admitted phase must still match its immutable initial witness. The
        caller retains a separate native checkpoint around each pure read interval.
        This grants no permission to retain facts across writes or callbacks;
        consumers separately prove those boundaries and non-DB currentness.
        Repeatable-read visibility remains the original snapshot.
        """
        ...

    def observe_prompt_reads(self, *, dependency=None):
        """Fresh change proof for one prompt's private validated derivations.

        Optional adapters return None and keep ordinary fresh reads. A proof
        never replaces native custody, a writer predicate or direct exit authority.
        """
        return None

    def pending_tool_approval_inputs(self, *, scope: TransactionScope | None, **selectors):
        """Optional raw inputs for an exact host review; omitted readers stay ordinary."""
        return NotImplemented

    def require_coherent_read(self) -> None:
        """Require this session's existing writer or stable read; never open a new snapshot."""
        ...

    def read_function_tool_invocation_currentness(
        self,
        request: FunctionToolInvocationCurrentnessRequest,
        *,
        scope: TransactionScope | None,
        checkpoint: object | None = None,
    ) -> FunctionToolInvocationCurrentnessFacts:
        """Read fresh parent/turn facts in this exact admitted read or writer phase.

        No provider reopen, phase change, retained grant or filesystem result is
        permitted. The adapter validates the caller's opaque native checkpoint
        before and after acquisition; admitted phases also retain their original
        admission. Without a checkpoint, it captures one for this acquisition.
        The caller keeps its callback-interval checkpoint and reruns host rules
        at each boundary, without duplicating the acquisition's native checks.
        """
        ...


class ToolReadbackPhase(Protocol):
    """Optional tool operations of the selected storage phase owner."""

    def select_tool_readback(
        self,
        *,
        grants: tuple[ScopedPermissionGrant, ...],
        catalog: tuple[str, str] | None,
        invocation_id: str | None = None,
        approval_id: str | None = None,
    ) -> None: ...

    def admitted_readback_transaction(
        self,
        *,
        invocation_id: str | None = None,
        grants: tuple[ScopedPermissionGrant, ...] = (),
        catalog: tuple[str, str] | None = None,
        runtime_hint: ProfilePreparationChangeCursor | None = None,
        profile_hint: ProfilePreparationChangeCursor | None = None,
    ) -> AbstractContextManager[
        tuple[ConversationStorageSession, TransactionScope, CoreHistoryAdmission]
    ]: ...

    def supports_stable_reads(
        self, session: ConversationStorageSession, scope: TransactionScope | None
    ) -> bool:
        """True only for this owner's live snapshot or writer with proven exclusion."""
        ...


class ConversationStorageProvider(MemoryCurrentnessStorageProvider, Protocol):
    def managed_conversation_entry(
        self, request: ManagedConversationInspectionRequest, *, namespace
    ) -> AbstractContextManager[
        tuple[ConversationStorageSession, TransactionScope, ManagedConversationInspection]
    ]:
        """Acquire exact human/private facts before the ordinary managed writer body.

        Only the exact get request is admitted. Namespace custody precedes writer
        acquisition; trusted time and current membership are checked afterward.
        The caller retains generic callback, repository and savepoint semantics.
        No closed-command exemption or authority survives context exit.
        """
        ...

    def inspect_managed_conversations(
        self, request: ManagedConversationInspectionRequest, *, namespace
    ) -> ManagedConversationInspection:
        """Inspect under exact namespace, current membership and native writer custody.

        Authentication precedes this fixed operation. No callback or session is
        exposed; only detached facts return after all native cleanup succeeds.
        """
        ...

    def begin_context_operation(
        self, command: ContextBeginCommand, *, expected_history: CoreHistoryAdmission | None = None
    ) -> str:
        """Check private ownership and atomically create canonical operation lineage.

        The fixed command exposes no native handle or callback. Its operation ID
        returns only after commit and cleanup; unknown outcomes are not retried.
        Expected history constrains the selected adapter's original admission.
        """
        ...

    def record_context_progress(
        self,
        command: ContextProgressCommand,
        *,
        expected_history: CoreHistoryAdmission | None = None,
    ) -> CompactionProgress:
        """Validate current private ownership and atomically persist canonical progress.

        The selected adapter retains its original store/history admission. No
        callback/session escapes; only a committed status returns after cleanup.
        Expected history can constrain that original admission, never replace it.
        Completion still requires atomic generation publication.
        """
        ...

    def append_canonical_event(
        self, command: CanonicalEventAppend, *, wait_for_locks: bool = True
    ) -> Event:
        """Append one fixed event and confirm its exact committed receipt.

        The caller supplies captured history and detached validated inputs. No
        callback/session escapes, and every native lease ends before returning.
        Unknown commit or acknowledgement outcomes are never automatically retried.
        """
        ...

    def projection_query_session(
        self,
        *,
        generation: RelevanceHostProjectionBaseGeneration,
        authorization_digest: str,
        vector_space: ModelEmbeddingVectorSpace,
        expected_history: CoreHistoryAdmission,
    ) -> AbstractContextManager[ConversationStorageSession]:
        """Own the captured generation's entire coherent query callback.

        Native ANN adapters acquire shared serving custody before starting the
        snapshot and retain it through callback and native cleanup. Slot reuse
        takes exclusive custody. Exact-only adapters need no mutable ANN slot.
        Recheck exact current generation/history under that custody; never open
        another owner or retain a physical lease between callbacks.
        """
        ...

    def execute_relevance_query_command(
        self,
        command: QueryOperationCreation | QueryAuthorityBinding | QueryNonceConsumption,
    ) -> RelevanceQueryOperationRecord:
        """Apply one audit transition and independently confirm its exact committed event."""
        ...

    def execute_projection_command(
        self,
        command: ProjectionJobAcquisition | ProjectionReceiptSettlement,
    ) -> RelevanceHostProjectionCoordinationRecord:
        """Apply an exact Job acquisition or receipt command; detach after cleanup."""
        ...

    def projection_operation_session(
        self,
        request: ProjectionOperationCurrentRequest,
        *,
        readonly: bool = False,
        expected_history: CoreHistoryAdmission | None = None,
    ) -> AbstractContextManager[
        tuple[ConversationStorageSession, object, ProjectionOperationObservation]
    ]:
        """Acquire exact host operation facts and confirm their dependencies.

        This internal phase releases no driver handle or SQL callback. A read
        observation expires with its phase and independently confirms at release;
        a serialized writer confirms inside its transaction with native mutation guards.
        """
        ...

    def conversation_context_owner_facts(self, request):
        """Read typed private owner, claim and preset in this transaction."""
        ...

    def context_message_material(self, sources, *, conversation_id):
        """Read bounded message graph evidence and content together inside this snapshot."""
        ...

    def context_message_graphs(self, sources, *, conversation_id):
        """Read a source set's branes, selected relations and creation events together.

        Returns aligned ContextMessageGraphFacts, or NotImplemented for custom
        participants. The caller owns source authorization and pure validation.
        """
        ...

    def context_currentness_facts(
        self, request: ContextCurrentnessRequest
    ) -> ContextCurrentnessFacts:
        """Acquire complete raw facts for the exact context owner, with no callbacks."""
        ...

    def projection_planning_currentness_facts(
        self,
        request: ProjectionPlanningCurrentRequest,
        *,
        expected_fixed: ProjectionPlanningFixedFacts | None = None,
    ) -> ProjectionPlanningCurrentFacts:
        """Join raw planning facts and fresh source counts after exact comparison.

        With no expected facts, or changed facts, source counts stay absent. The
        host validates authority and resubmits the exact fixed set; the adapter
        compares it inside the same coherent snapshot before reading the source.
        No permission verdict, callback or native lease crosses this boundary.
        """
        ...

    def relevance_completed_focus_facts(
        self,
        request: RelevanceCompletedFocusRequest,
    ) -> RelevanceCompletedFocusFacts:
        """Fresh private canonical proof before scalar source reads in one snapshot.

        No callback, permission verdict or live session escapes. Complete native
        cleanup precedes returning this exact conversation's detached facts.
        """
        ...

    def relevance_query_authority_facts(
        self,
        request: RelevanceQueryAuthorityRequest,
    ) -> RelevanceQueryAuthorityFacts:
        """Read fresh private identity and exact scoped grant after closed native custody.

        No caller callback, permission verdict or live session escapes. Every
        observation retains original history and canonical grant occurrence.
        """
        ...

    def permission_admission_facts(self, request: RuntimeAuthorityRequest) -> RuntimeAuthorityFacts:
        """Fresh ordinary grants and exact runtime/history admission, with closed custody.

        The request contains one runtime cursor and one ordinary permission
        selector only. Policy decisions remain with the consuming kernel owner.
        """
        ...

    def scoped_admission_facts(self, request: RuntimeAuthorityRequest):
        """Return current scoped grants and their publication frontier in closed custody."""
        return NotImplemented

    def model_run_admission_facts(self, request: RuntimeAuthorityRequest, locator):
        """Return fresh publication-scoped grants and the exact single-Move lifecycle."""
        return NotImplemented

    def conversation_source_read_facts(self, request, sources):
        """Read the private claim, source graph and linked message bytes at one visibility cut."""
        ...

    def host_preparation_frontiers(self, history, frontiers):
        """Read an unchanged set of exact preparation cursors in one admitted snapshot."""
        return NotImplemented

    def host_runtime_changes(self, history, cursor):
        """Return the runtime changes and optional complete change proof from one private read."""
        return NotImplemented

    def personal_turn_view_facts(
        self, history, conversation_id, turn_id, profiles, *, include_progress=True
    ):
        """Acquire the current local turn, private content graph and status in one snapshot."""
        return NotImplemented

    def model_disclosure_facts(
        self, request: RuntimeAuthorityRequest, context: ContextCurrentnessRequest
    ):
        """Acquire leaf authority and the selected Context graph at one disclosure."""
        return NotImplemented

    def function_tool_currentness_facts(
        self, request: FunctionToolCurrentnessRequest | FunctionToolMoveCurrentnessRequest
    ) -> FunctionToolCurrentnessFacts:
        """Acquire exact selected Run facts and release native custody before returning.

        No caller callback runs under the lease. The result carries raw canonical
        facts, complete prefix evidence and configuration changes; host policy
        and effect authority remain outside this storage operation. Optional
        same-turn context facts share its fresh cut and acknowledged cleanup.
        """
        ...

    def pending_input_work_available(self) -> bool:
        """Fresh advisory presence; false may only skip an empty local worker cycle."""
        ...

    def agent_work_availability(self, *, due_at: str) -> AgentWorkAvailability:
        """Compose the three local consumers' hints in one fresh closed observation."""
        ...

    def queued_turn_work_available(self) -> bool:
        """Conservative presence, never turn selection or personal authority."""
        ...

    def scheduler_work_availability(self, *, due_at: str) -> ScheduleWorkAvailability:
        """Fresh advisory presence; never schedule selection or private authority."""
        ...

    def oauth_resource_session(
        self, *, expected_history: CoreHistoryAdmission
    ) -> AbstractContextManager[OAuthResourceReadOwner]:
        """Read detached resource facts with closed per-boundary native custody.

        This operation owner keeps exact selectors and selected history. Each
        acquisition is callback-free and releases native custody before returning;
        host policy remains fresh at its named effect/disclosure boundary.
        """
        ...

    def oauth_refresh_session(
        self,
        *,
        readonly: bool = False,
        wait_for_locks: bool = True,
        expected_history: CoreHistoryAdmission | None = None,
    ) -> AbstractContextManager[object]:
        """Open a fixed refresh owner that never exposes generic participants.

        Native namespace admission may join its mandatory current-facts query;
        no result can leave without checking the exact captured destination.
        """
        ...

    def oauth_refresh_confirmation_reader(
        self, *, expected_history: CoreHistoryAdmission | None = None
    ) -> object:
        """Open only the fixed refresh confirmation reader and its close action."""
        ...

    def oauth_source_confirmation_reader(self) -> object:
        """Open only fixed initial-sign-in confirmation queries and close."""
        ...

    def phase_session(
        self,
        *,
        readonly: bool = False,
        wait_for_locks: bool = True,
        expected_history: CoreHistoryAdmission | None = None,
    ) -> AbstractContextManager[object]:
        """Open only an opaque observation owner with previously captured pins.

        Its observation_phase admits trusted acquired facts before releasing
        (storage session, scope, facts). Ordinary participants are unavailable
        before that admission. This entry is restricted to closed host owners.
        A new owner may instead be permanently restricted to fixed sign-in reads;
        that interface returns only validated facts after snapshot cleanup and
        never accepts application work or exposes its persistence session.
        Host-only admitted_read uses the adapter's fixed current-admission query
        in one fresh snapshot, without a second acquisition. Admitted transactions
        confirm admission inside their serialized writer. Both expose participants
        only within that phase. Writers acknowledge only owned repository changes;
        unacknowledged callback changes abort. Observed history never replaces a pin.
        The host-only transaction entry instead yields (session, scope) under
        ordinary generic writer semantics, acquiring admission after native writer
        exclusion and rechecking before commit. It opens no preliminary read
        transaction and installs no observation or fixed-command exemption.
        Native callback guards, original pins and cleanup remain mandatory.
        Optional admitted_read_with_completion independently confirms whether the
        committed prefix was unchanged at successful read release. That evidence
        never supplies admission or authority for a later phase or effect.
        Optional admitted_readback_transaction retains writer exclusion for
        independent currentness readers while comparing the original native
        admission witness across the whole body. It admits no mutations, even
        acknowledged repository writes or writes rolled back to a savepoint.
        Optional tool receipt selectors only preload raw facts. The selected
        owner may attest stable reads for its exact admitted session and scope.
        Callers still check their mutation checkpoint around the read interval.
        An optional owner-captured history adds an expectation without replacing
        configured admission or allowing an unenrolled provider to adopt a restore.
        """
        ...

    def session(
        self, *, readonly: bool = False, wait_for_locks: bool = True
    ) -> AbstractContextManager[ConversationStorageSession]:
        """False declines lock contention promptly; it does not bound network I/O."""
        ...
