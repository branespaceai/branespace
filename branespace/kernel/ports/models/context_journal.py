"""Fixed Context progress persistence; resource selectors are not permission."""

import json
from dataclasses import dataclass, fields
from hashlib import sha256
from typing import Protocol

from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.model_context.budgets import ContextBudgetError, ModelContextTarget
from branespace.kernel.domain.model_context.compaction import (
    CompactionPhase,
    CompactionProgress,
    ContextSourceSpan,
    canonical_coverage,
)
from branespace.kernel.domain.model_context.preparation import (
    ModelRequestMeasurement,
    TokenCountKind,
)
from branespace.kernel.domain.substrate.branes import Brane, Relation
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.models.currentness import (
    ContextCurrentnessFacts,
    ContextCurrentnessRequest,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionScope,
)


class ContextProgressAdmissionBusy(TransactionAdmissionBusy):
    """The progress command could not obtain a connection before executing."""


@dataclass(frozen=True, slots=True)
class ContextBeginCommand:
    """Detached lineage inputs, never a permission decision or callback."""

    principal: PrincipalScope
    conversation_id: str
    actor_id: str | None
    model_target: ModelContextTarget
    compaction_provider_id: str
    profile_revision: str
    process_generation: str
    turn_id: str | None = None
    routing_attempt_id: str | None = None
    compaction_revision: str | None = None

    def __post_init__(self):
        if (
            type(self.principal) is not PrincipalScope
            or type(self.model_target) is not ModelContextTarget
        ):
            raise ContextBudgetError("context begin command has foreign records")
        required = (
            self.principal.principal_id,
            self.principal.private_space_id,
            self.conversation_id,
            self.compaction_provider_id,
            self.profile_revision,
            self.process_generation,
        )
        optional = (self.actor_id, self.turn_id, self.routing_attempt_id, self.compaction_revision)
        if any(type(value) is not str or not value for value in required) or any(
            value is not None and (type(value) is not str or not value) for value in optional
        ):
            raise ContextBudgetError("context begin command has invalid selectors")
        if (self.turn_id is None) == (self.routing_attempt_id is None):
            raise ContextBudgetError("exact context parent required")
        self.principal.__post_init__()
        self.model_target.__post_init__()


@dataclass(frozen=True, slots=True)
class ContextProgressCommand:
    principal: PrincipalScope
    conversation_id: str
    actor_id: str | None
    progress: CompactionProgress

    def __post_init__(self):
        if (
            type(self.principal) is not PrincipalScope
            or type(self.progress) is not CompactionProgress
        ):
            raise ContextBudgetError("context progress command has foreign records")
        values = (
            self.principal.principal_id,
            self.principal.private_space_id,
            self.conversation_id,
        )
        if any(type(value) is not str or not value for value in values) or (
            self.actor_id is not None and (type(self.actor_id) is not str or not self.actor_id)
        ):
            raise ContextBudgetError("context progress command has invalid selectors")
        # Reject caller-defined values before copying, validation or native entry.
        if any(
            value is not None and type(value) not in (str, int, CompactionPhase, TokenCountKind)
            for field in fields(self.progress)
            for value in (getattr(self.progress, field.name),)
        ):
            raise ContextBudgetError("context progress command has caller-owned values")
        self.principal.__post_init__()
        self.progress.__post_init__()


@dataclass(frozen=True, slots=True)
class ContextPublicationRequest:
    principal: PrincipalScope
    conversation_id: str
    operation_id: str
    actor_id: str | None
    generation_namespace: str | None = None

    def __post_init__(self):
        if self.generation_namespace is not None and (
            type(self.generation_namespace) is not str or len(self.generation_namespace) > 80
        ):
            raise ContextBudgetError("Context generation selector is invalid")
        if type(self.principal) is not PrincipalScope:
            raise ContextBudgetError("context publication has foreign ownership")
        if (
            any(
                type(value) is not str or not value
                for value in (
                    self.principal.principal_id,
                    self.principal.private_space_id,
                    self.conversation_id,
                    self.operation_id,
                )
            )
            or self.actor_id is not None
            and (type(self.actor_id) is not str or not self.actor_id)
        ):
            raise ContextBudgetError("context publication has invalid selectors")
        self.principal.__post_init__()


def _spans(values):
    if type(values) is not tuple or any(type(value) is not ContextSourceSpan for value in values):
        raise ContextBudgetError("context publication has foreign source coverage")
    for value in values:
        value.__post_init__()
    canonical_coverage(values)


@dataclass(frozen=True, slots=True)
class ContextPublicationUnit:
    """Content-free unit coordinates; deferred readers never enter storage."""

    handle: str
    role: str
    sources: tuple[ContextSourceSpan, ...]
    compactable: bool
    splittable: bool
    content_digest: str

    def __post_init__(self):
        if (
            type(self.handle) is not str
            or not self.handle
            or type(self.role) is not str
            or self.role not in {"user", "assistant", "summary", "tool_exchange"}
            or type(self.compactable) is not bool
            or type(self.splittable) is not bool
            or self.splittable
            and (not self.compactable or self.role == "tool_exchange")
            or type(self.content_digest) is not str
            or len(self.content_digest) != 64
            or any(c not in "0123456789abcdef" for c in self.content_digest)
        ):
            raise ContextBudgetError("context publication has invalid unit coordinates")
        _spans(self.sources)
        if not self.sources:
            raise ContextBudgetError("context publication unit has no coverage")


def _units(values):
    if type(values) is not tuple or any(
        type(value) is not ContextPublicationUnit for value in values
    ):
        raise ContextBudgetError("context publication has foreign units")
    for value in values:
        value.__post_init__()


@dataclass(frozen=True, slots=True)
class ContextPublicationSummary:
    unit: ContextPublicationUnit
    inputs: tuple[ContextPublicationUnit, ...]
    text: str

    def __post_init__(self):
        _units((self.unit,))
        _units(self.inputs)
        if (
            self.unit.role != "summary"
            or not self.inputs
            or type(self.text) is not str
            or not self.text
            or sha256(self.text.encode()).hexdigest() != self.unit.content_digest
            or canonical_coverage(span for item in self.inputs for span in item.sources)
            != self.unit.sources
        ):
            raise ContextBudgetError("context publication summary differs from its inputs")


@dataclass(frozen=True, slots=True)
class ContextPublicationCommand:
    """Fixed persistence tail; requires the original in-transaction acquisition."""

    request: ContextPublicationRequest
    units: tuple[ContextPublicationUnit, ...]
    summaries: tuple[ContextPublicationSummary, ...]
    existing_summaries: tuple[tuple[str, str], ...]
    omitted_sources: tuple[ContextSourceSpan, ...]
    measurement: ModelRequestMeasurement
    budget_commitment: str

    def __post_init__(self):
        if type(self.request) is not ContextPublicationRequest:
            raise ContextBudgetError("context publication request is invalid")
        self.request.__post_init__()
        _units(self.units)
        if type(self.summaries) is not tuple or any(
            type(v) is not ContextPublicationSummary for v in self.summaries
        ):
            raise ContextBudgetError("context publication has foreign summaries")
        for value in self.summaries:
            value.__post_init__()
        if (
            type(self.existing_summaries) is not tuple
            or any(
                type(pair) is not tuple
                or len(pair) != 2
                or any(type(v) is not str or not v for v in pair)
                for pair in self.existing_summaries
            )
            or len(dict(self.existing_summaries)) != len(self.existing_summaries)
        ):
            raise ContextBudgetError("context publication summary selectors are invalid")
        _spans(self.omitted_sources)
        if (
            type(self.measurement) is not ModelRequestMeasurement
            or any(
                value is not None and type(value) not in (str, int, TokenCountKind)
                for field in fields(self.measurement)
                for value in (getattr(self.measurement, field.name),)
            )
            or type(self.budget_commitment) is not str
            or not self.budget_commitment
        ):
            raise ContextBudgetError("context publication measurement is invalid")
        self.measurement.__post_init__()


@dataclass(frozen=True, slots=True)
class ContextToolSourceContent:
    """One already-settled portable exchange; no deferred content callback."""

    model_call_id: str
    entry_count: int
    content: bytes

    def __post_init__(self):
        if (
            type(self.model_call_id) is not str
            or not self.model_call_id
            or type(self.entry_count) is not int
            or self.entry_count not in (1, 2)
            or type(self.content) is not bytes
            or not self.content
        ):
            raise ContextBudgetError("tool source content is invalid")
        try:
            value = json.loads(self.content)
        except ValueError, UnicodeError:
            raise ContextBudgetError("tool source content is invalid") from None
        entries = value.get("tool_exchange") if type(value) is dict else None
        if (
            type(value) is not dict
            or set(value) != {"tool_exchange"}
            or type(entries) is not list
            or len(entries) != self.entry_count
            or any(
                type(item) is not dict or item.get("model_call_id") != self.model_call_id
                for item in entries
            )
        ):
            raise ContextBudgetError("tool source content correlation changed")


@dataclass(frozen=True, slots=True)
class ContextToolSourcesCommand:
    """Fixed retention writes after policy/disclosure checks in this writer."""

    principal: PrincipalScope
    conversation_id: str
    run_id: str
    turn_id: str
    disclosure_move_id: str
    disclosure_invocation_id: str
    disclosure_started_event_id: str
    sources: tuple[ContextToolSourceContent, ...]

    def __post_init__(self):
        if (
            type(self.principal) is not PrincipalScope
            or any(
                type(value) is not str or not value
                for value in (
                    self.conversation_id,
                    self.run_id,
                    self.turn_id,
                    self.disclosure_move_id,
                    self.disclosure_invocation_id,
                    self.disclosure_started_event_id,
                )
            )
            or type(self.sources) is not tuple
            or not self.sources
            or any(type(value) is not ContextToolSourceContent for value in self.sources)
        ):
            raise ContextBudgetError("tool source command is invalid")
        self.principal.__post_init__()
        for source in self.sources:
            source.__post_init__()
        if len({source.model_call_id for source in self.sources}) != len(self.sources):
            raise ContextBudgetError("tool source command repeats a model call")


@dataclass(frozen=True, slots=True)
class RecordedGenerationUse:
    """Projection and canonical facts for one terminal model event in the current snapshot."""

    link: Relation | None
    generation: Brane | None
    link_source: Event | None
    generation_source: Event | None
    uses: tuple[Event, ...]
    lifecycle: tuple[Event, ...]
    has_legacy_units: bool


@dataclass(frozen=True, slots=True)
class TurnAnswerInputs:
    """Canonical model use, dispatch and both bounded ancestry windows in the answer writer."""

    turn_events: tuple[Event, ...]
    selection_window: tuple[Event, ...]
    generation_use: RecordedGenerationUse
    generation_window: tuple[Event, ...] | None


class ContextStorageSession(Protocol):
    """Context facts and fixed commands in their caller-owned transaction."""

    def read_turn_answer_inputs(
        self, conversation_id: str, turn_id: str, terminal_id: str, invocation_id: str
    ):
        """Read the turn's selected context and the model's durable use of it together."""
        return NotImplemented

    def read_answer_with_dispatch(
        self,
        conversation_id,
        turn_id,
        terminal_id,
        invocation_id,
        registry,
        dispatch_scope,
        dispatch_key,
    ):
        """Read the published dispatch receipt and the selected model input in the answer writer."""
        return NotImplemented

    def read_recorded_generation_use(self, terminal_id: str, invocation_id: str):
        """Read the model input link, its sources and Context lifecycle together when supported."""
        return NotImplemented

    def read_answer_publication(
        self, conversation_id, turn_id, terminal_id, locator, registry, dispatch_scope, dispatch_key
    ):
        """Acquire the exact Run ancestry, selected input and dispatch receipt in one snapshot."""
        return NotImplemented

    def read_answer_history(
        self,
        conversation_id,
        turn_id,
        terminal_id,
        locator,
        registry,
        dispatch_scope,
        dispatch_key,
        *,
        turn_ids,
        graph,
    ):
        """Read the named prior turns beside their actual dispatch, generation and graph evidence."""
        return NotImplemented

    def read_owned_context_status(
        self, principal: PrincipalScope, conversation_id: str, operation_id: str
    ):
        """Return the operation's private, ordered status events in this snapshot, if supported."""
        return NotImplemented

    def read_model_settlement_inputs(
        self,
        principal,
        conversation_id,
        operation_id,
        terminal_id,
        invocation_id,
        generation_id,
        *,
        scope,
    ):
        """Acquire private operation ownership, the model terminal, publication and existing use in this writer."""
        return NotImplemented

    def append_single_model_start(self, intent, started, *, scope):
        """Persist the ordered intent and invocation start under their caller's writer."""
        return NotImplemented

    def append_context_model_use(self, use, actor_id, *, scope, returning=()):
        """Write an acquired generation's use and model-input edge together in the same writer."""
        return NotImplemented

    def context_currentness_facts(
        self,
        request: ContextCurrentnessRequest,
        *,
        scope: TransactionScope,
    ) -> ContextCurrentnessFacts:
        """Read raw Context facts in this serialized writer, without another lease."""
        ...

    def apply_context_begin(self, command: ContextBeginCommand, *, scope: TransactionScope) -> str:
        """Append fixed lineage after host policy in this pristine admitted writer.

        Unexpected mutations poison the whole transaction. The result remains
        provisional until its owner acknowledges commit and confirms cleanup.
        """
        ...

    def prepare_context_publication(
        self, request: ContextPublicationRequest, *, scope: TransactionScope
    ) -> None:
        """Acquire canonical ownership/status in this pristine admitted writer.

        Source callbacks follow this acquisition; any mutation invalidates it.
        Its private one-use custody cannot survive the session or transaction.
        """
        ...

    def apply_context_publication(
        self, command: ContextPublicationCommand, *, scope: TransactionScope
    ):
        """Consume the original acquisition and apply the fixed graph atomically.

        Return generation ID, summary IDs and terminal progress, provisional
        through native writer confirmation, commit and cleanup. Failure poisons
        the complete writer even if caught. No supplied callback runs here.
        """
        ...

    def apply_context_tool_sources(
        self,
        command: ContextToolSourcesCommand,
        *,
        scope: TransactionScope,
    ) -> tuple[tuple[str, str], ...]:
        """Persist new settled sources in input order under the original writer.

        The host owns current source/Run authority and exact disclosure policy.
        No callback runs in the fixed command. Failure poisons the writer; each
        returned source/content identity remains provisional through cleanup.
        """
        ...
