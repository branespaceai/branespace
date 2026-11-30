"""Detached selected Run observations; facts never grant an effect or disclosure."""

from collections.abc import Mapping
from dataclasses import dataclass
from uuid import UUID

from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SequentialAgentRunCompositionPresetRecord,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
)
from branespace.kernel.domain.agents.sessions.pending_inputs import PendingInput
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnAttachment,
    AgentSessionTurnRecord,
)
from branespace.kernel.domain.extensions.plugin_settings import (
    PluginSettingsSnapshot,
    validate_plugin_settings_plugin_id,
)
from branespace.kernel.domain.extensions.preparation_changes import (
    ProfilePreparationChangeCursor,
    ProfilePreparationChanges,
    ProfilePreparationDependencyKey,
)
from branespace.kernel.domain.extensions.runtime import Job, Move, MoveState, Run
from branespace.kernel.domain.governance.agent_run_policy import AgentRunPolicySnapshot
from branespace.kernel.domain.governance.identity import (
    LocalIdentity,
    PrincipalScope,
    ResourceOwnership,
)
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    ScopedPermissionGrantRecord,
)
from branespace.kernel.domain.substrate.branes import Brane, Relation
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission, CoreStorageRevision
from branespace.kernel.domain.tools.agent.values.primitives import MAX_SELECTED_TOOLS
from branespace.kernel.ports.agents.personal_turns import FunctionToolTurnRows
from branespace.kernel.ports.agents.sequential_run_delegations import SequentialRunMovePrefixSummary
from branespace.kernel.ports.governance.authority_storage import RuntimeAuthorityRequest
from branespace.kernel.ports.models.currentness import (
    ContextCurrentnessFacts,
    ContextCurrentnessRequest,
    ConversationContextSelector,
)
from branespace.kernel.ports.tools.catalog_operations import PublicSavedBindingFacts


class PublicCatalogCompositionUnsupported(Exception):
    """Optional composition declined after clean exit; no partial facts escape."""


def _validate_settings_selectors(values):
    if type(values) is not tuple or len(values) > 64 or len(set(values)) != len(values):
        raise ValueError("function_tool_settings_selectors_invalid")
    for value in values:
        validate_plugin_settings_plugin_id(value)


@dataclass(frozen=True, slots=True)
class PublicCatalogSelector:
    """Exact saved public source coordinates, never authority or renewed readiness."""

    source_id: str
    revision: int
    readiness_revision: int
    snapshot_id: str
    selected_definitions: tuple[tuple[str, str], ...] | None = None

    def __post_init__(self):
        if (
            type(self.source_id) is not str
            or not 0 < len(self.source_id) <= 256
            or type(self.revision) is not int
            or not 0 < self.revision < 2**63
            or type(self.readiness_revision) is not int
            or not self.revision <= self.readiness_revision < 2**63
            or type(self.snapshot_id) is not str
            or str(UUID(self.snapshot_id)) != self.snapshot_id
        ):
            raise ValueError("function_tool_public_catalog_selector_invalid")
        if self.selected_definitions is not None:
            from branespace.kernel.domain.tools.remote.selection import require_catalog_selection

            require_catalog_selection(self.selected_definitions)


@dataclass(frozen=True, slots=True, repr=False)
class ModelMoveReceiptRequest:
    """Exact receipt selectors; provisional inside a writer, never effect authority."""

    history: CoreHistoryAdmission
    job_id: str
    run_id: str
    move_id: str
    invocation_id: str
    expected_moves: tuple[Move, ...]
    settled: bool = False
    relation: Relation | None = None

    def __post_init__(self):
        if (
            type(self.history) is not CoreHistoryAdmission
            or type(self.settled) is not bool
            or type(self.expected_moves) is not tuple
            or not self.expected_moves
            or any(
                type(move) is not Move or move.run_id != self.run_id or move.sequence != index
                for index, move in enumerate(self.expected_moves, 1)
            )
            or self.expected_moves[-1].id != self.move_id
            or self.relation is not None
            and (
                not self.settled
                or type(self.relation) is not Relation
                or len(self.relation.participants) != 5
            )
        ):
            raise ValueError("Model receipt requires exact bounded Move selectors.")
        for value in (self.job_id, self.run_id, self.move_id, self.invocation_id):
            if type(value) is not str or str(UUID(value)) != value:
                raise ValueError("Model receipt requires canonical identities.")

    @property
    def targets(self):
        return (
            tuple(
                dict.fromkeys(
                    (
                        ("move", self.move_id),
                        *(
                            ()
                            if self.relation is None
                            else tuple(
                                (item.target_type.value, item.target_id)
                                for item in self.relation.participants
                            )
                        ),
                    )
                )
            )
            if self.settled
            else ()
        )


@dataclass(frozen=True, slots=True, repr=False)
class ModelMoveReceiptFacts:
    request: ModelMoveReceiptRequest
    job: Job | None
    run: Run | None
    moves: tuple[Move, ...]
    selection: tuple[Event, ...]
    started: tuple[Event, ...]
    terminal: tuple[Event, ...]
    trace: tuple[Event, ...]
    relations: tuple[tuple[str, str, tuple[Relation, ...]], ...]


@dataclass(frozen=True, slots=True, repr=False)
class FunctionToolCurrentnessRequest:
    """Exact host coordinates, captured before native acquisition.

    The expected prefix comes from the owning model operation's captured policy
    and actual Move records. The reader selects the entire ordered Run prefix,
    including one extra row to detect an unexpected tail; it must not filter
    that query to expected IDs. No arbitrary replacement prefix limit is used.
    """

    acquisition_id: str
    history: CoreHistoryAdmission
    job_id: str
    run_id: str
    delegation_id: str
    expected_profile: SequentialAgentRunCompositionPresetRecord
    expected_turn: AgentSessionTurnRecord
    expected_principal: PrincipalScope
    expected_moves: tuple[Move, ...]
    model_policy: AgentRunPolicySnapshot
    model_round_ordinal: int
    grants: tuple[ScopedPermissionGrant, ...]
    profile_cursor: ProfilePreparationChangeCursor
    profile_dependencies: frozenset[ProfilePreparationDependencyKey]
    runtime_cursor: ProfilePreparationChangeCursor
    read_steering_inputs: bool = False
    context: ContextCurrentnessRequest | None = None
    public_catalogs: tuple[PublicCatalogSelector, ...] = ()
    settings_plugin_ids: tuple[str, ...] = ()
    fresh_authority: bool = False

    reviewed_model_scope: Mapping | None = None

    def __post_init__(self):
        if self.reviewed_model_scope is not None:
            from branespace.kernel.domain.substrate.json_values import freeze_json_like
            from branespace.kernel.domain.tools.capabilities.native_tool_checks import (
                validate_native_tool_check_scope,
            )

            scope = validate_native_tool_check_scope(self.reviewed_model_scope)
            if scope["capability_name"] != "model.infer":
                raise ValueError("function_tool_currentness_request_invalid")
            object.__setattr__(self, "reviewed_model_scope", freeze_json_like(scope))
        _validate_settings_selectors(self.settings_plugin_ids)
        if (
            type(self.acquisition_id) is not str
            or str(UUID(self.acquisition_id)) != self.acquisition_id
            or type(self.history) is not CoreHistoryAdmission
            or type(self.read_steering_inputs) is not bool
            or type(self.fresh_authority) is not bool
            or type(self.public_catalogs) is not tuple
            or len(self.public_catalogs) > MAX_SELECTED_TOOLS
            or any(type(value) is not PublicCatalogSelector for value in self.public_catalogs)
            or len(set(self.public_catalogs)) != len(self.public_catalogs)
            or self.public_catalogs
            and self.context is None
            or type(self.expected_profile) is not SequentialAgentRunCompositionPresetRecord
            or type(self.expected_turn) is not AgentSessionTurnRecord
            or type(self.expected_principal) is not PrincipalScope
            or type(self.model_policy) is not AgentRunPolicySnapshot
            or type(self.expected_moves) is not tuple
            or not self.expected_moves
            or any(type(move) is not Move for move in self.expected_moves)
            or len({move.id for move in self.expected_moves}) != len(self.expected_moves)
            or any(
                move.run_id != self.run_id or move.sequence != ordinal
                for ordinal, move in enumerate(self.expected_moves, 1)
            )
            or type(self.grants) is not tuple
            or any(type(grant) is not ScopedPermissionGrant for grant in self.grants)
            or len(set(self.grants)) != len(self.grants)
            or type(self.profile_dependencies) is not frozenset
            or ("profile", self.expected_profile.preset_id) not in self.profile_dependencies
            or (self.expected_turn.job_id, self.expected_turn.run_id) != (self.job_id, self.run_id)
            or (
                self.expected_turn.selection.preset_id,
                self.expected_turn.selection.preset_revision,
            )
            != (self.expected_profile.preset_id, self.expected_profile.revision)
        ):
            raise ValueError("function_tool_currentness_request_invalid")
        self.model_policy.policy.require_permits(model_round_ordinal=self.model_round_ordinal)
        for selector in self.public_catalogs:
            selector.__post_init__()
        for cursor in (self.profile_cursor, self.runtime_cursor):
            if type(cursor) is not ProfilePreparationChangeCursor or (
                cursor.store_id,
                cursor.history_id,
            ) != (self.history.identity.store_id, self.history.history_id):
                raise ValueError("function_tool_currentness_request_history_invalid")
        if self.context is not None:
            if type(self.context) is not ContextCurrentnessRequest:
                raise ValueError("function_tool_context_request_invalid")
            self.context.__post_init__()
            if (
                self.context.history != self.history
                or self.context.principal != self.expected_principal
                or self.context.conversation_id != self.expected_turn.conversation_id
                or type(self.context.owner) is not ConversationContextSelector
                # Context retains the original claim; execution subsequently
                # binds that same turn to a Run. Revisions may differ, identity
                # and the authority selected at acceptance must not.
                or any(
                    getattr(self.context.owner.claimed, name) != getattr(self.expected_turn, name)
                    for name in (
                        "turn_id",
                        "accepted_event_id",
                        "command_origin",
                        "execution_profile",
                        "selection",
                    )
                )
                or self.context.owner.generation_id != self.expected_turn.claimed_generation_id
            ):
                raise ValueError("function_tool_context_request_scope_invalid")

    @property
    def prefix_read_limit(self):
        return len(self.expected_moves) + 1


@dataclass(frozen=True, slots=True, repr=False)
class FunctionToolMoveCurrentnessRequest:
    """Exact role callback tail for admission or delivery, without model policy.

    The callback's already captured ordinal bounds the full ordered prefix plus
    one contradictory row. Zero represents delivery before the first Move,
    with no tail identity. The reader must never adopt an unexpected Move.
    """

    acquisition_id: str
    history: CoreHistoryAdmission
    job_id: str
    run_id: str
    delegation_id: str
    expected_profile: SequentialAgentRunCompositionPresetRecord
    expected_turn: AgentSessionTurnRecord
    expected_principal: PrincipalScope
    grants: tuple[ScopedPermissionGrant, ...]
    profile_cursor: ProfilePreparationChangeCursor
    profile_dependencies: frozenset[ProfilePreparationDependencyKey]
    runtime_cursor: ProfilePreparationChangeCursor
    move_id: str | None
    callback_ordinal: int
    move_type: str | None
    move_states: tuple[MoveState, ...]
    settings_plugin_ids: tuple[str, ...] = ()
    fresh_authority: bool = False

    def __post_init__(self):
        _validate_settings_selectors(self.settings_plugin_ids)
        if (
            type(self.acquisition_id) is not str
            or str(UUID(self.acquisition_id)) != self.acquisition_id
            or type(self.history) is not CoreHistoryAdmission
            or any(
                type(value) is not str or not value or value != value.strip()
                for value in (self.job_id, self.run_id, self.delegation_id)
            )
            or type(self.expected_profile) is not SequentialAgentRunCompositionPresetRecord
            or type(self.expected_turn) is not AgentSessionTurnRecord
            or type(self.expected_principal) is not PrincipalScope
            or type(self.fresh_authority) is not bool
            or type(self.callback_ordinal) is not int
            or not 0 <= self.callback_ordinal < 2**63 - 1
            or (
                self.callback_ordinal == 0
                and (self.move_id is not None or self.move_type is not None)
            )
            or (
                self.callback_ordinal > 0
                and (
                    type(self.move_id) is not str
                    or not self.move_id
                    or self.move_id != self.move_id.strip()
                    or type(self.move_type) is not str
                    or not self.move_type
                    or len(self.move_type) > 128
                )
            )
            or type(self.move_states) is not tuple
            or not self.move_states
            or len(set(self.move_states)) != len(self.move_states)
            or any(
                type(state) is not MoveState
                or state
                not in {
                    MoveState.RUNNING,
                    MoveState.COMPLETED,
                    MoveState.FAILED,
                }
                for state in self.move_states
            )
            or type(self.grants) is not tuple
            or any(type(grant) is not ScopedPermissionGrant for grant in self.grants)
            or len(set(self.grants)) != len(self.grants)
            or type(self.profile_dependencies) is not frozenset
            or ("profile", self.expected_profile.preset_id) not in self.profile_dependencies
            or (self.expected_turn.job_id, self.expected_turn.run_id) != (self.job_id, self.run_id)
            or (
                self.expected_turn.selection.preset_id,
                self.expected_turn.selection.preset_revision,
            )
            != (self.expected_profile.preset_id, self.expected_profile.revision)
        ):
            raise ValueError("function_tool_native_currentness_request_invalid")
        for cursor in (self.profile_cursor, self.runtime_cursor):
            if type(cursor) is not ProfilePreparationChangeCursor or (
                cursor.store_id,
                cursor.history_id,
            ) != (self.history.identity.store_id, self.history.history_id):
                raise ValueError("function_tool_native_currentness_request_history_invalid")

    @property
    def prefix_read_limit(self):
        return self.callback_ordinal + 1

    @property
    def read_steering_inputs(self):
        return False

    @property
    def context(self):
        return None


@dataclass(frozen=True, slots=True, repr=False)
class FunctionToolAttachmentFacts:
    """Exact accepted attachment graph; local object bytes stay outside storage."""

    attachment: AgentSessionTurnAttachment
    artifact: Brane | None
    version: Brane | None
    creation_events: tuple[Event, ...]
    ownership: ResourceOwnership | None
    relations: tuple[Relation, ...]
    relation_events: tuple[Event, ...]


@dataclass(frozen=True, slots=True, repr=False)
class FunctionToolGrantFacts:
    selector: ScopedPermissionGrant
    record: ScopedPermissionGrantRecord | None
    event_revision: int | None


@dataclass(frozen=True, slots=True, repr=False)
class FunctionToolCurrentnessFacts:
    """Complete bounded readonly facts returned only after native cleanup.

    Identity, ownership and private-turn values preserve their existing storage
    ports' canonical provenance and exact private-scope selection. These are
    facts for host policy, never an allow decision. The host matches the original
    request, history, full prefix and every requested grant before consuming them.
    A missing, contradictory or additional row cannot become partial success.
    """

    request: FunctionToolCurrentnessRequest | FunctionToolMoveCurrentnessRequest
    history: CoreHistoryAdmission
    job: Job | None
    run: Run | None
    delegation: SequentialRunDelegation | None
    moves: tuple[Move, ...]
    move_prefix: SequentialRunMovePrefixSummary | None
    turn: FunctionToolTurnRows | None
    identity: LocalIdentity | None
    private_turn: AgentSessionTurnRecord | None
    conversation_ownership: ResourceOwnership | None
    attachments: tuple[FunctionToolAttachmentFacts, ...]
    profile: SequentialAgentRunCompositionPresetRecord | None
    grants: tuple[FunctionToolGrantFacts, ...]
    profile_changes: ProfilePreparationChanges
    runtime_changes: ProfilePreparationChanges
    steering_inputs: tuple[PendingInput, ...] | None = None
    context: ContextCurrentnessFacts | None = None
    public_catalogs: tuple[PublicSavedBindingFacts, ...] = ()
    settings: tuple[tuple[str, PluginSettingsSnapshot | None], ...] = ()
    reviewed_model_digest: str | None = None


@dataclass(frozen=True, slots=True, repr=False)
class FunctionToolInvocationCurrentnessRequest:
    """Exact invocation parent/turn selectors for the caller's admitted phase."""

    history: CoreHistoryAdmission
    job_id: str
    run_id: str
    delegation_id: str
    turn_id: str
    conversation_id: str
    accepted_event_sequence: int
    execution_profile: str
    memory_authority: RuntimeAuthorityRequest | None = None

    def __post_init__(self):
        if type(self.history) is not CoreHistoryAdmission:
            raise ValueError("function_tool_invocation_history_invalid")
        if self.memory_authority is not None:
            if (
                type(self.memory_authority) is not RuntimeAuthorityRequest
                or self.memory_authority.history != self.history
            ):
                raise ValueError("function_tool_invocation_memory_history_invalid")
            self.memory_authority.__post_init__()
        for value in (
            self.job_id,
            self.run_id,
            self.delegation_id,
            self.turn_id,
            self.conversation_id,
        ):
            if type(value) is not str or str(UUID(value)) != value:
                raise ValueError("function_tool_invocation_selector_invalid")
        if (
            type(self.accepted_event_sequence) is not int
            or not 0 < self.accepted_event_sequence < 2**63
            or type(self.execution_profile) is not str
            or not self.execution_profile
        ):
            raise ValueError("function_tool_invocation_turn_selector_invalid")


@dataclass(frozen=True, slots=True, repr=False)
class FunctionToolInvocationCurrentnessFacts:
    """Fresh canonical facts bound to the original selected storage revision."""

    request: FunctionToolInvocationCurrentnessRequest
    history: CoreHistoryAdmission
    revision: CoreStorageRevision
    job: Job | None
    run: Run | None
    delegation: SequentialRunDelegation | None
    identity: LocalIdentity | None
    conversation_ownership: ResourceOwnership | None
    turn: FunctionToolTurnRows | None
    private_turn: AgentSessionTurnRecord | None

    def __post_init__(self):
        if (
            type(self.request) is not FunctionToolInvocationCurrentnessRequest
            or type(self.history) is not CoreHistoryAdmission
            or self.history != self.request.history
            or type(self.revision) is not CoreStorageRevision
            or self.revision.identity != self.history.identity
        ):
            raise ValueError("function_tool_invocation_facts_history_invalid")
        self.request.__post_init__()
        self.revision.__post_init__()
        for value, expected in (
            (self.job, Job),
            (self.run, Run),
            (self.delegation, SequentialRunDelegation),
            (self.identity, LocalIdentity),
            (self.conversation_ownership, ResourceOwnership),
            (self.turn, FunctionToolTurnRows),
            (self.private_turn, AgentSessionTurnRecord),
        ):
            if value is not None and type(value) is not expected:
                raise ValueError("function_tool_invocation_facts_type_invalid")
        if (
            (self.job is not None and self.job.id != self.request.job_id)
            or (self.run is not None and self.run.id != self.request.run_id)
            or (
                self.delegation is not None
                and self.delegation.delegation_id != self.request.delegation_id
            )
        ):
            raise ValueError("function_tool_invocation_facts_selector_invalid")
