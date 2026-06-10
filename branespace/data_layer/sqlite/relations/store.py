from __future__ import annotations

import sqlite3
from collections.abc import Sequence

from branespace.kernel.domain.branes import (
    BraneValidationError,
    Relation,
    RelationParticipant,
    require_non_empty,
    validate_relation_participants,
)


class SQLiteRelationStore:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def create_relation(
        self,
        *,
        relation_id: str,
        relation_type: str,
        participants: Sequence[RelationParticipant],
        source_event_id: str,
    ) -> Relation:
        normalized_relation_id = require_non_empty("relation_id", relation_id)
        normalized_relation_type = require_non_empty("relation_type", relation_type)
        normalized_source_event_id = require_non_empty("source_event_id", source_event_id)
        normalized_participants = tuple(participants)
        validate_relation_participants(normalized_participants)

        try:
            self._connection.execute(
                """
                INSERT INTO relations (id, relation_type, source_event_id)
                VALUES (?, ?, ?)
                """,
                (
                    normalized_relation_id,
                    normalized_relation_type,
                    normalized_source_event_id,
                ),
            )
            self._connection.executemany(
                """
                INSERT INTO relation_participants (relation_id, position, role, brane_id)
                VALUES (?, ?, ?, ?)
                """,
                (
                    (
                        normalized_relation_id,
                        participant.position,
                        participant.role,
                        participant.brane_id,
                    )
                    for participant in normalized_participants
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise BraneValidationError("relation could not be persisted.") from exc

        return self._relation_by_id(normalized_relation_id)

    def get_relation(self, relation_id: str) -> Relation | None:
        relation_row = self._connection.execute(
            """
            SELECT id, relation_type, source_event_id, created_at
            FROM relations
            WHERE id = ?
            """,
            (relation_id,),
        ).fetchone()
        if relation_row is None:
            return None
        return relation_from_rows(relation_row, self._participant_rows(relation_id))

    def list_relations_for_brane(self, brane_id: str) -> tuple[Relation, ...]:
        rows = self._connection.execute(
            """
            SELECT DISTINCT r.id, r.relation_type, r.source_event_id, r.created_at
            FROM relations AS r
            JOIN relation_participants AS rp ON rp.relation_id = r.id
            WHERE rp.brane_id = ?
            ORDER BY r.created_at, r.id
            """,
            (brane_id,),
        ).fetchall()
        return tuple(relation_from_rows(row, self._participant_rows(row["id"])) for row in rows)

    def _relation_by_id(self, relation_id: str) -> Relation:
        relation = self.get_relation(relation_id)
        if relation is None:
            raise BraneValidationError(f"relation not found: {relation_id}.")
        return relation

    def _participant_rows(self, relation_id: str) -> tuple[sqlite3.Row, ...]:
        rows = self._connection.execute(
            """
            SELECT role, brane_id, position
            FROM relation_participants
            WHERE relation_id = ?
            ORDER BY position
            """,
            (relation_id,),
        ).fetchall()
        return tuple(rows)


def relation_from_rows(
    relation_row: sqlite3.Row,
    participant_rows: Sequence[sqlite3.Row],
) -> Relation:
    return Relation(
        id=relation_row["id"],
        relation_type=relation_row["relation_type"],
        participants=tuple(
            RelationParticipant(
                role=row["role"],
                brane_id=row["brane_id"],
                position=row["position"],
            )
            for row in participant_rows
        ),
        source_event_id=relation_row["source_event_id"],
        created_at=relation_row["created_at"],
    )
