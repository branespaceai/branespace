"""Decode completed spatial turns and build bounded focus pages from native reads."""

from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnValidationError,
    validate_uuid,
)
from branespace.kernel.ports.relevance.spatial_candidates import (
    MAX_SPATIAL_SEMANTIC_FOCUS_PAGE_TURNS,
    SpatialSemanticCandidateRecord,
    SpatialSemanticFocusPage,
    SpatialSemanticFocusPageCursor,
    SpatialSemanticFocusPageValidationError,
    _validate_corpus_revision,
    _validate_turn_ids,
)


def _record(row) -> SpatialSemanticCandidateRecord:
    return SpatialSemanticCandidateRecord(
        session_id=row["session_id"],
        session_title=row["session_title"],
        session_updated_at=row["session_updated_at"],
        turn_id=row["turn_id"],
        submitted_message_id=row["submitted_message_id"],
        submitted_content_object_id=row["submitted_content_object_id"],
        output_message_id=row["output_message_id"],
        output_content_object_id=row["output_content_object_id"],
        submitted_at=row["submitted_at"],
        output_at=row["output_at"],
        accepted_event_sequence=row["accepted_event_sequence"],
        completed_event_sequence=row["completed_event_sequence"],
    )


def focus_page_coordinates(
    focus_session_id: str,
    focus_turn_id: str | None,
    corpus_revision: int,
    cursor: SpatialSemanticFocusPageCursor | None,
) -> tuple[str, str | None, int]:
    try:
        focus_session_id = validate_uuid("focus_session_id", focus_session_id)
        if focus_turn_id is not None:
            focus_turn_id = validate_uuid("focus_turn_id", focus_turn_id)
    except AgentSessionTurnValidationError as exc:
        raise SpatialSemanticFocusPageValidationError("focus page identity is invalid.") from exc
    corpus_revision = _validate_corpus_revision(corpus_revision)
    if cursor is not None:
        if type(cursor) is not SpatialSemanticFocusPageCursor:
            raise SpatialSemanticFocusPageValidationError("focus page cursor is invalid.")
        cursor._require_binding(
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
            corpus_revision=corpus_revision,
        )
    if focus_turn_id is not None and cursor is not None:
        raise SpatialSemanticFocusPageValidationError(
            "an exact focus turn does not accept a page cursor."
        )
    return focus_session_id, focus_turn_id, corpus_revision


def focus_record_coordinates(
    focus_session_id: str, turn_ids: tuple[str, ...], corpus_revision: int
) -> tuple[str, tuple[str, ...], int]:
    try:
        focus_session_id = validate_uuid("focus_session_id", focus_session_id)
        normalized_turn_ids = _validate_turn_ids(turn_ids)
    except AgentSessionTurnValidationError as exc:
        raise SpatialSemanticFocusPageValidationError("focus record identity is invalid.") from exc
    corpus_revision = _validate_corpus_revision(corpus_revision)
    return focus_session_id, normalized_turn_ids, corpus_revision


def focus_page_from_rows(
    session,
    rows: tuple,
    *,
    focus_session_id: str,
    focus_turn_id: str | None,
    corpus_revision: int,
    focus_archived: bool,
) -> SpatialSemanticFocusPage:
    records = tuple(_record(row) for row in rows[:MAX_SPATIAL_SEMANTIC_FOCUS_PAGE_TURNS])
    next_cursor = None
    if len(rows) > MAX_SPATIAL_SEMANTIC_FOCUS_PAGE_TURNS:
        last_record = records[-1]
        next_cursor = SpatialSemanticFocusPageCursor(
            _focus_session_id=focus_session_id,
            _focus_turn_id=focus_turn_id,
            _corpus_revision=corpus_revision,
            _accepted_event_sequence=last_record.accepted_event_sequence,
            _turn_id=last_record.turn_id,
        )
    return SpatialSemanticFocusPage(
        focus_session_id=focus_session_id,
        focus_turn_id=focus_turn_id,
        corpus_revision=corpus_revision,
        focus_archived=focus_archived,
        focus_title=session["title_override"],
        records=records,
        next_cursor=next_cursor,
    )
