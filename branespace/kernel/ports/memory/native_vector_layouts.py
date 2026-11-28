"""Host-only preparation of selected-database Memory vector layouts.

A live Observe intent or acquired rebuild Job binds the exact target. This port accepts no SQL,
credential, source path or ranking policy, and grants no authority to a plugin.
Preparing a table is not index readiness, vector publication or promotion.
"""

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Protocol
from uuid import UUID

from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.memory.corpus import require_identifier

if TYPE_CHECKING:
    from .native_initial_layouts import (
        MemoryInitialVectorLayoutRequest,
    )

MemoryNativeVectorStep = Literal["table", "grant", "index"]
MEMORY_NATIVE_VECTOR_STEPS: tuple[MemoryNativeVectorStep, ...] = ("table", "grant", "index")
MemoryNativeVectorOutcomeReason = Literal["unconfirmed", "mismatched", "catalog_read_error"]


class MemoryNativeVectorPreconditionUnavailable(CoreStorageUnavailable):
    """A definite pre-DDL precondition failed before entering unsettled intent."""


class MemoryNativeVectorOutcomeUnknown(CoreStorageUnavailable):
    """Retained DDL intent lacks completion proof; absence never authorizes replay."""

    def __init__(
        self,
        message: str,
        *,
        reason: MemoryNativeVectorOutcomeReason = "unconfirmed",
    ) -> None:
        super().__init__(message)
        if reason not in ("unconfirmed", "mismatched", "catalog_read_error"):
            raise ValueError("Memory native vector outcome reason is invalid.")
        self.reason: MemoryNativeVectorOutcomeReason = reason


class MemoryNativeVectorReadinessUnavailable(CoreStorageUnavailable):
    """A catalog-valid native index failed its post-DDL readability probe."""


@dataclass(frozen=True, slots=True)
class MemoryNativeVectorLayoutRequest:
    job_id: str
    authorization_digest: str
    acquisition_generation: int
    target_generation_pin: str

    def __post_init__(self):
        try:
            valid_id = type(self.job_id) is str and str(UUID(self.job_id)) == self.job_id
            require_identifier(self.target_generation_pin)
        except ValueError, TypeError, AttributeError, RuntimeError:
            valid_id = False
        if (
            not valid_id
            or type(self.authorization_digest) is not str
            or re.fullmatch(r"sha256:[0-9a-f]{64}", self.authorization_digest) is None
            or type(self.acquisition_generation) is not int
            or not 1 <= self.acquisition_generation < 2**53
        ):
            raise MemoryNativeVectorPreconditionUnavailable(
                "Memory native layout request is invalid."
            )


@dataclass(frozen=True, slots=True)
class MemoryNativeVectorLayoutReceipt:
    job_id: str
    request_digest: str
    completion_event_id: str


@dataclass(frozen=True, slots=True)
class MemoryNativeVectorIndexReceipt:
    """Physical index construction; promotion still belongs to the rebuild owner."""

    job_id: str
    request_digest: str
    completion_event_id: str


def _require_canonical_uuid(value: object, label: str) -> None:
    if type(value) is not str:
        raise ValueError(f"{label} is invalid.")
    try:
        valid = str(UUID(value)) == value
    except ValueError, TypeError, AttributeError:
        valid = False
    if not valid:
        raise ValueError(f"{label} is invalid.")


def _require_request_digest(value: object) -> None:
    if type(value) is not str or re.fullmatch(r"sha256:[0-9a-f]{64}", value) is None:
        raise ValueError("Memory native request digest is invalid.")


@dataclass(frozen=True, slots=True)
class MemoryNativeVectorJournalStep:
    """One verified canonical DDL journal entry for a Memory rebuild Job."""

    job_id: str
    step: MemoryNativeVectorStep
    request_digest: str
    intent_event_id: str
    completion_event_id: str | None = None

    def __post_init__(self) -> None:
        _require_canonical_uuid(self.job_id, "job_id")
        if self.step not in MEMORY_NATIVE_VECTOR_STEPS:
            raise ValueError("Memory native step is invalid.")
        _require_request_digest(self.request_digest)
        _require_canonical_uuid(self.intent_event_id, "intent_event_id")
        if self.completion_event_id is not None:
            _require_canonical_uuid(self.completion_event_id, "completion_event_id")


@dataclass(frozen=True, slots=True)
class MemoryNativeVectorStepReceipt:
    """Exact catalog-and-readiness settlement proof for one recorded DDL step."""

    job_id: str
    step: MemoryNativeVectorStep
    request_digest: str
    intent_event_id: str
    completion_event_id: str

    def __post_init__(self) -> None:
        _require_canonical_uuid(self.job_id, "job_id")
        if self.step not in MEMORY_NATIVE_VECTOR_STEPS:
            raise ValueError("Memory native step is invalid.")
        _require_request_digest(self.request_digest)
        _require_canonical_uuid(self.intent_event_id, "intent_event_id")
        _require_canonical_uuid(self.completion_event_id, "completion_event_id")


class MemoryNativeVectorLayoutProvisioner(Protocol):
    def prepare_initial_layout(
        self, request: MemoryInitialVectorLayoutRequest
    ) -> MemoryNativeVectorLayoutReceipt:
        """Prepare native storage before the first atomic retained publication.

        Host composition supplies the live Observe intent and exact successful
        embedding space. This neither invokes a model nor publishes Memory data.
        """
        ...

    def prepare_rebuild_layout(
        self, request: MemoryNativeVectorLayoutRequest
    ) -> MemoryNativeVectorLayoutReceipt:
        """Prepare/reconcile the exact acquired Job's unpopulated shadow layout.

        Dimensions and ownership are resolved from the selected database and
        matched against Job authority. Lost acknowledgements retain DDL intent;
        absence after an entered step never authorizes an automatic retry.
        """
        ...

    def build_rebuild_index(
        self, request: MemoryNativeVectorLayoutRequest
    ) -> MemoryNativeVectorIndexReceipt:
        """Build/reconcile the prepared, ready shadow generation's admitted index.

        This cannot select a model, publish content or promote the generation.
        Missing evidence after entered DDL remains unresolved, never replayable.
        """
        ...

    def inspect_rebuild_journal(
        self, request: MemoryNativeVectorLayoutRequest
    ) -> tuple[MemoryNativeVectorJournalStep, ...]:
        """Read verified recorded DDL journal entries without mutating or running DDL."""
        ...

    def reconcile_rebuild_step(
        self,
        request: MemoryNativeVectorLayoutRequest,
        *,
        step: MemoryNativeVectorStep,
    ) -> MemoryNativeVectorStepReceipt:
        """Verify an existing recorded step against exact catalog, coverage and readiness.

        Strictly reconcile-only: never enters new intent and never executes DDL.
        """
        ...
