"""Bounded private spatial snapshots and revision-bound focus pages."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnValidationError,
    validate_uuid,
)
from branespace.kernel.domain.governance.identity import PrincipalScope


@dataclass(frozen=True, slots=True)
class SpatialSemanticCandidateRecord:
    session_id: str
    session_title: str | None
    session_updated_at: str
    turn_id: str
    submitted_message_id: str
    submitted_content_object_id: str
    output_message_id: str
    output_content_object_id: str
    submitted_at: str
    output_at: str
    accepted_event_sequence: int
    completed_event_sequence: int


@dataclass(frozen=True, slots=True)
class SpatialSemanticCandidateSnapshot:
    focus_archived: bool
    focus_title: str | None
    focus_records: tuple[SpatialSemanticCandidateRecord, ...]
    candidate_records: tuple[SpatialSemanticCandidateRecord, ...]


class SpatialSemanticCandidateStoreError(RuntimeError):
    """The selected candidate metadata is unavailable."""


class SpatialSemanticCandidateReader(Protocol):
    def read_private_snapshot(
        self,
        *,
        principal_scope: PrincipalScope,
        focus_session_id: str,
        focus_turn_id: str | None,
    ) -> SpatialSemanticCandidateSnapshot | None:
        """Read within the supplied session's coherent snapshot.

        Require canonical private scope and ownership. A missing or foreign
        focus returns None. Scope eligible candidate sessions before the v1
        recency limit, then keep its per-session and overall completed-turn
        bounds and deterministic ordering. This selects metadata, not ranking
        or content; the consumer must validate canonical message references
        before materialization or disclosure.
        """
        ...

    def read_private_focus_page(
        self,
        *,
        principal_scope: PrincipalScope,
        focus_session_id: str,
        focus_turn_id: str | None,
        corpus_revision: int,
        cursor: SpatialSemanticFocusPageCursor | None = None,
    ) -> SpatialSemanticFocusPage | None:
        """Read at most eight owned completed turns in descending keyset order."""
        ...

    def read_private_focus_records(
        self,
        *,
        principal_scope: PrincipalScope,
        focus_session_id: str,
        turn_ids: tuple[str, ...],
        corpus_revision: int,
    ) -> SpatialSemanticFocusRecordSet | None:
        """Re-read at most one page of exact owned turns in the same snapshot."""
        ...


MAX_SPATIAL_SEMANTIC_FOCUS_PAGE_TURNS = 8
MAX_SPATIAL_SEMANTIC_FOCUS_PAGE_MESSAGE_ITEMS = 16

_SIGNED_64_MAX = (1 << 63) - 1


class SpatialSemanticFocusPageValidationError(ValueError):
    """Raised when an internal focus-page coordinate or revision pin is invalid."""


class SpatialSemanticFocusPageStoreError(RuntimeError):
    """Raised when the bounded focus-page projection cannot be read."""


@dataclass(frozen=True, slots=True, repr=False)
class SpatialSemanticFocusPageCursor:
    """Opaque application-internal keyset coordinate bound to one corpus revision.

    The cursor is not a transport token. The application layer owns the strong
    conversation-corpus revision read and must revalidate that revision around
    every page. Binding the coordinate here prevents accidental reuse across a
    different focus, exact-turn request, or revision.
    """

    _focus_session_id: str
    _focus_turn_id: str | None
    _corpus_revision: int
    _accepted_event_sequence: int
    _turn_id: str

    def __post_init__(self) -> None:
        try:
            validate_uuid("focus_session_id", self._focus_session_id)
            if self._focus_turn_id is not None:
                validate_uuid("focus_turn_id", self._focus_turn_id)
            validate_uuid("turn_id", self._turn_id)
        except AgentSessionTurnValidationError as exc:
            raise SpatialSemanticFocusPageValidationError(
                "focus page cursor identity is invalid."
            ) from exc
        _validate_corpus_revision(self._corpus_revision)
        if (
            type(self._accepted_event_sequence) is not int
            or not 1 <= self._accepted_event_sequence <= _SIGNED_64_MAX
        ):
            raise SpatialSemanticFocusPageValidationError("focus page cursor sequence is invalid.")

    def _require_binding(
        self,
        *,
        focus_session_id: str,
        focus_turn_id: str | None,
        corpus_revision: int,
    ) -> None:
        if (
            self._focus_session_id != focus_session_id
            or self._focus_turn_id != focus_turn_id
            or self._corpus_revision != corpus_revision
        ):
            raise SpatialSemanticFocusPageValidationError(
                "focus page cursor does not match the requested focus revision."
            )

    def _sql_coordinate(self) -> tuple[int, str]:
        return self._accepted_event_sequence, self._turn_id


@dataclass(frozen=True, slots=True)
class SpatialSemanticFocusPage:
    focus_session_id: str
    focus_turn_id: str | None
    corpus_revision: int
    focus_archived: bool
    focus_title: str | None
    records: tuple[SpatialSemanticCandidateRecord, ...]
    next_cursor: SpatialSemanticFocusPageCursor | None

    @property
    def message_item_count(self) -> int:
        return len(self.records) * 2


@dataclass(frozen=True, slots=True)
class SpatialSemanticFocusRecordSet:
    focus_session_id: str
    corpus_revision: int
    focus_archived: bool
    records: tuple[SpatialSemanticCandidateRecord, ...]


def _validate_corpus_revision(value: int) -> int:
    if type(value) is not int or not 0 <= value <= _SIGNED_64_MAX:
        raise SpatialSemanticFocusPageValidationError("conversation corpus revision is invalid.")
    return value


def _validate_turn_ids(value: tuple[str, ...]) -> tuple[str, ...]:
    if type(value) is not tuple or not 1 <= len(value) <= MAX_SPATIAL_SEMANTIC_FOCUS_PAGE_TURNS:
        raise SpatialSemanticFocusPageValidationError("focus record turn_ids are invalid.")
    normalized = tuple(validate_uuid("turn_id", turn_id) for turn_id in value)
    if len(set(normalized)) != len(normalized):
        raise SpatialSemanticFocusPageValidationError("focus record turn_ids are invalid.")
    return normalized
