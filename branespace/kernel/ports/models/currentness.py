"""Detached facts for the two existing private model-context owners.

Conversation execution and routing keep distinct selectors and state rules.
The selected adapter acquires their canonical raw facts with runtime/settings/
grant evidence in one closed read. Host policy runs only after native cleanup.
"""

from dataclasses import dataclass
from uuid import UUID

from branespace.kernel.domain.agents.presets.composition_presets import (
    AgentRunCompositionPresetRecord,
)
from branespace.kernel.domain.agents.presets.routing_presets import RoutingProfileRecord
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SequentialAgentRunCompositionPresetRecord,
)
from branespace.kernel.domain.agents.routing.attempts import RoutingAttempt
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnRecord,
    validate_uuid,
)
from branespace.kernel.domain.governance.identity import (
    LocalIdentity,
    PrincipalScope,
    ResourceOwnership,
)
from branespace.kernel.domain.substrate.branes import Brane, Relation
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.ports.agents.personal_turns import FunctionToolTurnRows
from branespace.kernel.ports.governance.authority_storage import (
    RuntimeAuthorityFacts,
    RuntimeAuthorityRequest,
)


@dataclass(frozen=True, slots=True)
class ContextMessageGraphFacts:
    """Raw per-source graph and creation facts; no source-access decision."""

    message: Brane | None
    creation: Event | None
    parents: tuple[tuple[Relation, Event | None], ...]
    contents: tuple[tuple[Relation, Event | None], ...]


@dataclass(frozen=True, slots=True, repr=False)
class ConversationContextSelector:
    claimed: AgentSessionTurnRecord
    generation_id: str

    def __post_init__(self):
        if type(self.claimed) is not AgentSessionTurnRecord:
            raise ValueError("Context turn selector is invalid.")
        self.claimed.__post_init__()
        if type(self.generation_id) is not str or not self.generation_id:
            raise ValueError("Context process generation is invalid.")


@dataclass(frozen=True, slots=True, repr=False)
class ConversationContextRead:
    """The conversation and claim whose source material the host is reading."""

    history: CoreHistoryAdmission
    principal: PrincipalScope
    owner: ConversationContextSelector

    def __post_init__(self):
        if (
            type(self.history) is not CoreHistoryAdmission
            or type(self.principal) is not PrincipalScope
            or type(self.owner) is not ConversationContextSelector
        ):
            raise ValueError("Invalid conversation Context read.")
        self.owner.__post_init__()

    @property
    def conversation_id(self):
        return self.owner.claimed.conversation_id


@dataclass(frozen=True, slots=True, repr=False)
class ConversationContextReadFacts:
    request: ConversationContextRead
    identity: LocalIdentity
    ownership: ResourceOwnership
    conversation: Brane
    creation: Event
    owner: ConversationContextFacts


@dataclass(frozen=True, slots=True, repr=False)
class ConversationSourceReadFacts:
    conversation: ConversationContextReadFacts
    graphs: tuple[ContextMessageGraphFacts, ...]
    contents: tuple[bytes, ...]


@dataclass(frozen=True, slots=True, repr=False)
class RoutingContextSelector:
    attempt_id: str
    profile: RoutingProfileRecord
    generation_id: str

    def __post_init__(self):
        validate_uuid("attempt_id", self.attempt_id)
        if type(self.generation_id) is not str or not self.generation_id:
            raise ValueError("Context process generation is invalid.")
        if type(self.profile) is not RoutingProfileRecord:
            raise ValueError("Context routing selector is invalid.")
        self.profile.__post_init__()


@dataclass(frozen=True, slots=True, repr=False)
class ContextCurrentnessRequest:
    """Exact bounded selectors, containing no callback, session or allow verdict."""

    acquisition_id: str
    authority: RuntimeAuthorityRequest
    principal: PrincipalScope
    conversation_id: str
    owner: ConversationContextSelector | RoutingContextSelector
    fresh_authority: bool = False

    def __post_init__(self):
        if (
            type(self.acquisition_id) is not str
            or str(UUID(self.acquisition_id)) != self.acquisition_id
            or type(self.authority) is not RuntimeAuthorityRequest
            or type(self.principal) is not PrincipalScope
            or type(self.owner) not in {ConversationContextSelector, RoutingContextSelector}
            or type(self.fresh_authority) is not bool
        ):
            raise ValueError("Context currentness request is invalid.")
        self.authority.__post_init__()
        self.owner.__post_init__()
        validate_uuid("conversation_id", self.conversation_id)
        if (
            self.authority.include_identity is not True
            or self.authority.permission_request is not None
            or len(self.authority.runtime_cursors) > 2
            or len(self.authority.settings_plugin_ids) > 2
            or len(self.authority.scoped_grants) > 4
            or type(self.owner) is ConversationContextSelector
            and self.owner.claimed.conversation_id != self.conversation_id
        ):
            raise ValueError("Context currentness request has foreign authority selectors.")

    @property
    def history(self):
        return self.authority.history


@dataclass(frozen=True, slots=True, repr=False)
class ConversationContextFacts:
    turn: AgentSessionTurnRecord | None
    profile: AgentRunCompositionPresetRecord | SequentialAgentRunCompositionPresetRecord | None
    # Remote-channel turns retain the existing canonical function-tool join in
    # addition to the exact private personal-turn reader.
    function_turn: FunctionToolTurnRows | None = None


@dataclass(frozen=True, slots=True, repr=False)
class RoutingContextFacts:
    attempt: RoutingAttempt | None
    profile: RoutingProfileRecord | None


@dataclass(frozen=True, slots=True, repr=False)
class ContextCurrentnessFacts:
    request: ContextCurrentnessRequest
    authority: RuntimeAuthorityFacts
    ownership: ResourceOwnership | None
    conversation: Brane | None
    conversation_creation: Event | None
    owner: ConversationContextFacts | RoutingContextFacts

    @property
    def history(self):
        return self.request.history
