from __future__ import annotations

from pathlib import Path

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.substrate.branes import (
    Relation,
    RelationParticipant,
    require_non_empty,
    validate_relation_target_type,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.ports.substrate.relations import (
    RELATION_READ_FAILED_REASON,
    RelationReadResult,
)

from .dtos import (
    InvalidRelationResult,
    RelationListResult,
    RelationParticipantResult,
    RelationResult,
)

DEFAULT_RELATION_LIMIT = 50
MAX_RELATION_LIMIT = 100


def list_relations(
    *,
    home: Path | None,
    target_type: str,
    target_id: str,
    limit: int = DEFAULT_RELATION_LIMIT,
    storage_provider: ConversationStorageProvider | None = None,
) -> RelationListResult:
    app_home = resolve_home(home)
    normalized_target_type = validate_relation_target_type(target_type).value
    normalized_target_id = require_non_empty("target_id", target_id)
    normalized_limit = validate_limit(limit)
    try:
        provider = (
            select_core_storage(app_home).conversation_storage()
            if storage_provider is None
            else storage_provider
        )
        with provider.session(readonly=True) as session, session.read_snapshot():
            relation_read_results = session.relations.read_results_for_target(
                target_type=normalized_target_type,
                target_id=normalized_target_id,
                limit=normalized_limit,
            )
        # Rows and complete participants become visible only after snapshot settlement.
    except Exception:
        return RelationListResult(
            app_home=app_home,
            database_error=RELATION_READ_FAILED_REASON,
            target_type=normalized_target_type,
            target_id=normalized_target_id,
            limit=normalized_limit,
            returned_count=0,
            invalid_relation_count=0,
            relations=(),
            invalid_relations=(),
        )

    relation_results = tuple(
        relation_result(result.relation)
        for result in relation_read_results
        if result.relation is not None
    )
    invalid_relations = tuple(
        invalid_relation_result(result)
        for result in relation_read_results
        if result.relation is None
    )
    return RelationListResult(
        app_home=app_home,
        database_error=None,
        target_type=normalized_target_type,
        target_id=normalized_target_id,
        limit=normalized_limit,
        returned_count=len(relation_results),
        invalid_relation_count=len(invalid_relations),
        relations=relation_results,
        invalid_relations=invalid_relations,
    )


def validate_limit(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("limit must be an integer.")
    if value < 1:
        raise ValueError("limit must be positive.")
    if value > MAX_RELATION_LIMIT:
        raise ValueError(f"limit must not exceed {MAX_RELATION_LIMIT}.")
    return value


def relation_result(relation: Relation) -> RelationResult:
    return RelationResult(
        id=relation.id,
        relation_type=relation.relation_type,
        source_event_id=relation.source_event_id,
        created_at=relation.created_at,
        weight=relation.weight,
        schema_version=relation.schema_version,
        participants=tuple(
            relation_participant_result(participant) for participant in relation.participants
        ),
    )


def relation_participant_result(
    participant: RelationParticipant,
) -> RelationParticipantResult:
    return RelationParticipantResult(
        role=participant.role,
        target_type=participant.target_type.value,
        target_id=participant.target_id,
        position=participant.position,
    )


def invalid_relation_result(result: RelationReadResult) -> InvalidRelationResult:
    return InvalidRelationResult(
        relation_id=result.relation_id,
        relation_type=result.relation_type,
        source_event_id=result.source_event_id,
        created_at=result.created_at,
        error=result.error or "relation invalid",
    )
