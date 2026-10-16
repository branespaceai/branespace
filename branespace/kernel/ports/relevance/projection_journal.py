"""Selected-database custody for a projection owner's exact operation journal.

These internal persistence records do not prove a receipt, authorize a model
call or settle Core's checkpoint. The workflow owner validates those boundaries.
"""

import json
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol
from uuid import UUID

from branespace.kernel.domain.relevance.host_projection_jobs import (
    MAX_RELEVANCE_HOST_PROJECTION_REVISION,
    RelevanceHostProjectionOperation,
    RelevanceHostProjectionOperationKind,
)
from branespace.kernel.domain.substrate.json_values import (
    json_object_without_duplicate_keys,
    validate_json_object,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope


class ProjectionJournalError(ValueError):
    """Content-free failure of projection operation custody."""


class ProjectionOperationState(StrEnum):
    RESERVED = "reserved"
    EMBEDDING_DISPATCHED = "embedding_dispatched"
    COMPLETED = "completed"
    ABORTED = "aborted"
    EFFECT_UNRESOLVED = "effect_unresolved"


def require_journal_identity(value: str) -> None:
    try:
        if type(value) is not str or str(UUID(value)) != value:
            raise ValueError
    except ValueError, TypeError, AttributeError:
        raise ProjectionJournalError("Projection journal identity is invalid.") from None


def _digest(value: str | None) -> None:
    if value is not None and (
        type(value) is not str
        or len(value) != 71
        or not value.startswith("sha256:")
        or any(char not in "0123456789abcdef" for char in value[7:])
    ):
        raise ProjectionJournalError("Projection journal digest is invalid.")


@dataclass(frozen=True, slots=True, repr=False)
class ProjectionOperationRecord:
    job_id: str
    operation: RelevanceHostProjectionOperation
    execute_request_digest: str | None
    recovery_request_digest: str | None
    state: ProjectionOperationState
    embedding_was_dispatched: bool
    revision: int
    response_utf8: bytes | None

    def __post_init__(self) -> None:
        require_journal_identity(self.job_id)
        _digest(self.execute_request_digest)
        _digest(self.recovery_request_digest)
        if (
            type(self.operation) is not RelevanceHostProjectionOperation
            or type(self.state) is not ProjectionOperationState
            or type(self.embedding_was_dispatched) is not bool
            or type(self.revision) is not int
            or not 0 <= self.revision <= MAX_RELEVANCE_HOST_PROJECTION_REVISION
        ):
            raise ProjectionJournalError("Projection journal record is invalid.")
        terminal = self.state in {
            ProjectionOperationState.COMPLETED,
            ProjectionOperationState.ABORTED,
            ProjectionOperationState.EFFECT_UNRESOLVED,
        }
        recovery = self.state in {
            ProjectionOperationState.ABORTED,
            ProjectionOperationState.EFFECT_UNRESOLVED,
        }
        if (
            terminal != (self.response_utf8 is not None)
            or recovery != (self.recovery_request_digest is not None)
            or (not recovery and self.execute_request_digest is None)
            or (
                self.state in {ProjectionOperationState.RESERVED, ProjectionOperationState.ABORTED}
                and self.embedding_was_dispatched
            )
            or (
                self.state is ProjectionOperationState.EMBEDDING_DISPATCHED
                and not self.embedding_was_dispatched
            )
            or (
                self.operation.operation_kind is not RelevanceHostProjectionOperationKind.APPLY
                and self.embedding_was_dispatched
            )
        ):
            raise ProjectionJournalError("Projection journal state is inconsistent.")
        if self.response_utf8 is not None:
            try:
                if (
                    type(self.response_utf8) is not bytes
                    or not 1 <= len(self.response_utf8) <= 65_536
                ):
                    raise ValueError
                value = json.loads(
                    self.response_utf8.decode("utf-8"),
                    object_pairs_hook=json_object_without_duplicate_keys,
                )
                validate_json_object(value)
                json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
            except ValueError, TypeError, UnicodeError, RecursionError:
                raise ProjectionJournalError("Projection journal response is invalid.") from None


class RelevanceProjectionJournalStore(Protocol):
    def save(
        self,
        *,
        record: ProjectionOperationRecord,
        previous: ProjectionOperationRecord | None,
        scope: TransactionScope,
    ) -> ProjectionOperationRecord:
        """Compare-and-set one exact operation in the caller's selected writer.

        Initial reservation or detached recovery requires the exact Core-opened
        operation. Dispatch and completion preserve its identity; terminal facts
        cannot be rewritten. Reservation and terminal-record replays are
        idempotent reads. A dispatch transition must win once; repeating it
        fails before another effect can be authorized. No model call occurs here.
        """
        ...

    def get(self, *, job_id: str, operation_id: str) -> ProjectionOperationRecord | None:
        """Read exact retained evidence under the caller's coherent snapshot."""
        ...

    def list_page(
        self, *, job_id: str, after_operation_id: str | None = None, limit: int = 64
    ) -> tuple[ProjectionOperationRecord, ...]:
        """Read bounded owner evidence; absence alone never proves non-dispatch."""
        ...
