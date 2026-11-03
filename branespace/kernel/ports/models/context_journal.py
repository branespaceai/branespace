"""Fixed Context progress persistence; resource selectors are not permission."""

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
from branespace.kernel.ports.models.currentness import (
    ContextCurrentnessFacts,
    ContextCurrentnessRequest,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope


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
        if type(self.principal) is not PrincipalScope or type(self.model_target) is not ModelContextTarget:
            raise ContextBudgetError("context begin command has foreign records")
        required = (
            self.principal.principal_id, self.principal.private_space_id, self.conversation_id,
            self.compaction_provider_id, self.profile_revision, self.process_generation,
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
        if type(self.principal) is not PrincipalScope or type(self.progress) is not CompactionProgress:
            raise ContextBudgetError("context progress command has foreign records")
        values = (
            self.principal.principal_id, self.principal.private_space_id, self.conversation_id,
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

    def __post_init__(self):
        if type(self.principal) is not PrincipalScope:
            raise ContextBudgetError("context publication has foreign ownership")
        if any(type(value) is not str or not value for value in (
            self.principal.principal_id, self.principal.private_space_id,
            self.conversation_id, self.operation_id,
        )) or self.actor_id is not None and (type(self.actor_id) is not str or not self.actor_id):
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
        if (type(self.handle) is not str or not self.handle or type(self.role) is not str
                or self.role not in {"user", "assistant", "summary", "tool_exchange"}
                or type(self.compactable) is not bool or type(self.splittable) is not bool
                or self.splittable and (not self.compactable or self.role == "tool_exchange")
                or type(self.content_digest) is not str or len(self.content_digest) != 64
                or any(c not in "0123456789abcdef" for c in self.content_digest)):
            raise ContextBudgetError("context publication has invalid unit coordinates")
        _spans(self.sources)
        if not self.sources:
            raise ContextBudgetError("context publication unit has no coverage")


def _units(values):
    if type(values) is not tuple or any(type(value) is not ContextPublicationUnit for value in values):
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
        if (self.unit.role != "summary" or not self.inputs or type(self.text) is not str or not self.text
                or sha256(self.text.encode()).hexdigest() != self.unit.content_digest
                or canonical_coverage(span for item in self.inputs for span in item.sources) != self.unit.sources):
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
        if type(self.summaries) is not tuple or any(type(v) is not ContextPublicationSummary for v in self.summaries):
            raise ContextBudgetError("context publication has foreign summaries")
        for value in self.summaries:
            value.__post_init__()
        if type(self.existing_summaries) is not tuple or any(
            type(pair) is not tuple or len(pair) != 2 or any(type(v) is not str or not v for v in pair)
            for pair in self.existing_summaries
        ) or len(dict(self.existing_summaries)) != len(self.existing_summaries):
            raise ContextBudgetError("context publication summary selectors are invalid")
        _spans(self.omitted_sources)
        if type(self.measurement) is not ModelRequestMeasurement or any(
            value is not None and type(value) not in (str, int, TokenCountKind)
            for field in fields(self.measurement) for value in (getattr(self.measurement, field.name),)
        ) or type(self.budget_commitment) is not str or not self.budget_commitment:
            raise ContextBudgetError("context publication measurement is invalid")
        self.measurement.__post_init__()


class ContextStorageSession(Protocol):
    """Context facts and fixed commands in their caller-owned transaction."""

    def context_currentness_facts(
        self, request: ContextCurrentnessRequest, *, scope: TransactionScope,
    ) -> ContextCurrentnessFacts:
        """Read raw Context facts in this serialized writer, without another lease."""
        ...

    def apply_context_begin(self, command: ContextBeginCommand, *, scope: TransactionScope) -> str:
        """Append fixed lineage after host policy in this pristine admitted writer.

        Unexpected mutations poison the whole transaction. The result remains
        provisional until its owner acknowledges commit and confirms cleanup.
        """
        ...

    def prepare_context_publication(self, request: ContextPublicationRequest, *, scope: TransactionScope) -> None:
        """Acquire canonical ownership/status in this pristine admitted writer.

        Source callbacks follow this acquisition; any mutation invalidates it.
        Its private one-use custody cannot survive the session or transaction.
        """
        ...

    def apply_context_publication(self, command: ContextPublicationCommand, *, scope: TransactionScope):
        """Consume the original acquisition and apply the fixed graph atomically.

        Return generation ID, summary IDs and terminal progress, provisional
        through native writer confirmation, commit and cleanup. Failure poisons
        the complete writer even if caught. No supplied callback runs here.
        """
        ...
