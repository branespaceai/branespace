"""Host custody values shared by inference and agent context preparation."""

from dataclasses import dataclass
from enum import StrEnum
from hashlib import sha256

from .budgets import ContextBudgetError
from .preparation import TokenCountKind


class CompactionPhase(StrEnum):
    MEASURING = "measuring"
    COMPACTING = "compacting"
    SELECTING = "selecting"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"
    OUTCOME_UNKNOWN = "outcome_unknown"


class CompactionCancelled(ContextBudgetError):
    """The invocation owner cancelled before another model effect was admitted."""


class CompactionOutcomeUnknown(ContextBudgetError):
    """A summary effect or publication may have happened; never replay it."""


class InitialContextProgressBusy(ContextBudgetError):
    """The host could not acquire storage for the initial progress record."""


@dataclass(frozen=True, slots=True, repr=False)
class ContextTextReference:
    """Host-owned immutable text metadata and a current-authority reader.

    References never cross the plugin callback boundary. Loading verifies the
    exact text again and does not retain it after the caller releases it.
    """

    characters: int
    size_bytes: int
    digest: str
    reader: object

    def __post_init__(self):
        if (
            type(self.characters) is not int
            or self.characters <= 0
            or type(self.size_bytes) is not int
            or self.size_bytes < self.characters
            or type(self.digest) is not str
            or len(self.digest) != 64
            or any(char not in "0123456789abcdef" for char in self.digest)
            or not callable(self.reader)
        ):
            raise ContextBudgetError("invalid deferred context text")

    def read(self):
        text = self.reader()
        if type(text) is not str:
            raise ContextBudgetError("context source changed")
        encoded = text.encode("utf-8")
        if (
            len(text) != self.characters
            or len(encoded) != self.size_bytes
            or sha256(encoded).hexdigest() != self.digest
        ):
            raise ContextBudgetError("context source changed")
        return text

    def slice(self, start, end):
        text = self.read()[start:end]
        return type(self)(
            len(text),
            len(text.encode("utf-8")),
            sha256(text.encode("utf-8")).hexdigest(),
            lambda: self.read()[start:end],
        )


@dataclass(frozen=True, slots=True)
class ContextSourceSpan:
    """Exact character coverage of one canonical text source revision.

    Native tool exchanges are indivisible and must be supplied as settled units.
    A span is coverage metadata, never authority to read its source.
    """

    source_id: str
    source_revision: str
    start: int
    end: int

    def __post_init__(self):
        if (
            type(self.source_id) is not str
            or not self.source_id
            or type(self.source_revision) is not str
            or not self.source_revision
            or type(self.start) is not int
            or type(self.end) is not int
            or self.start < 0
            or self.end <= self.start
        ):
            raise ContextBudgetError("invalid context source coverage")


@dataclass(frozen=True, slots=True, repr=False)
class ContextUnit:
    handle: str
    text: str | ContextTextReference
    role: str
    sources: tuple[ContextSourceSpan, ...]
    compactable: bool
    splittable: bool

    def __post_init__(self):
        if (
            type(self.handle) is not str
            or not self.handle
            or type(self.text) not in (str, ContextTextReference)
            or (type(self.text) is str and not self.text)
            or self.role not in {"user", "assistant", "summary", "tool_exchange"}
            or type(self.sources) is not tuple
            or not self.sources
            or any(type(source) is not ContextSourceSpan for source in self.sources)
            or type(self.compactable) is not bool
            or type(self.splittable) is not bool
            or (self.splittable and (not self.compactable or self.role == "tool_exchange"))
        ):
            raise ContextBudgetError("invalid context unit")
        canonical_coverage(self.sources)

    @property
    def content_digest(self):
        if type(self.text) is ContextTextReference:
            return self.text.digest
        return sha256(self.text.encode("utf-8")).hexdigest()

    @property
    def materialized_text(self):
        return self.text.read() if type(self.text) is ContextTextReference else self.text

    @property
    def text_characters(self):
        return self.text.characters if type(self.text) is ContextTextReference else len(self.text)

    @property
    def text_bytes(self):
        return (
            self.text.size_bytes
            if type(self.text) is ContextTextReference
            else len(self.text.encode("utf-8"))
        )

    def slice_text(self, start, end):
        return (
            self.text.slice(start, end)
            if type(self.text) is ContextTextReference
            else self.text[start:end]
        )


@dataclass(frozen=True, slots=True)
class DeferredContextMeasurement:
    """Source byte evidence before native serialization; never dispatch proof."""

    request_bytes: int
    input_tokens: None = None
    kind: TokenCountKind = TokenCountKind.UNSUPPORTED

    def __post_init__(self):
        if (
            type(self.request_bytes) is not int
            or self.request_bytes <= 0
            or self.input_tokens is not None
            or self.kind is not TokenCountKind.UNSUPPORTED
        ):
            raise ContextBudgetError("invalid deferred source size")

    def fits(self, budget):
        return False


@dataclass(frozen=True, slots=True, repr=False)
class SummaryDerivation:
    """Actual summary inputs; original coverage remains on the resulting unit."""

    summary: ContextUnit
    inputs: tuple[ContextUnit, ...]

    def __post_init__(self):
        if (
            type(self.summary) is not ContextUnit
            or self.summary.role != "summary"
            or type(self.inputs) is not tuple
            or not self.inputs
            or any(type(item) is not ContextUnit for item in self.inputs)
            or canonical_coverage(span for item in self.inputs for span in item.sources)
            != self.summary.sources
        ):
            raise ContextBudgetError("invalid summary derivation")


def canonical_coverage(spans):
    """Coalesce adjacent spans; reject duplicates, gaps in a unit, and reordering."""
    result = []
    seen = set()
    for span in spans:
        key = (span.source_id, span.source_revision)
        if result and key == (result[-1].source_id, result[-1].source_revision):
            previous = result[-1]
            if span.start != previous.end:
                raise ContextBudgetError("context coverage overlaps or is out of order")
            result[-1] = ContextSourceSpan(*key, previous.start, span.end)
        else:
            if key in seen:
                raise ContextBudgetError("context source occurs in competing positions")
            seen.add(key)
            result.append(span)
    return tuple(result)


@dataclass(frozen=True, slots=True)
class CompactionProgress:
    operation_id: str
    phase: CompactionPhase
    input_tokens: int | None = None
    prepared_tokens: int | None = None
    count_kind: TokenCountKind | None = None
    reason: str | None = None
    revision: int | None = None

    def __post_init__(self):
        if type(self.operation_id) is not str or not self.operation_id:
            raise ContextBudgetError("invalid compaction operation identity")
        object.__setattr__(self, "phase", CompactionPhase(self.phase))
        if self.revision is not None and (type(self.revision) is not int or self.revision < 1):
            raise ContextBudgetError("invalid compaction progress revision")
        for value in (self.input_tokens, self.prepared_tokens):
            if value is not None and (type(value) is not int or value < 0):
                raise ContextBudgetError("invalid compaction progress count")
        if self.count_kind is not None:
            object.__setattr__(self, "count_kind", TokenCountKind(self.count_kind))
        if self.reason not in {
            None,
            "context_budget_unavailable",
            "protected_context_exceeds_budget",
            "source_unit_exceeds_summary_budget",
            "summary_did_not_reduce_context",
            "summary_failed",
            "authority_changed",
            "cancelled",
            "process_interrupted",
            "provider_failed",
            "storage_busy",
            "context_progress_unavailable",
            "invalid_compaction_result",
            "outcome_unknown",
        }:
            raise ContextBudgetError("invalid compaction progress reason")


def validate_compaction_selection(provider_id, plugin_id):
    if provider_id is None and plugin_id is None:
        return
    for value in (provider_id, plugin_id):
        if (
            type(value) is not str
            or not value
            or value != value.strip()
            or len(value.encode("utf-8")) > 255
        ):
            raise ContextBudgetError("compaction requires one exact provider and owner")
