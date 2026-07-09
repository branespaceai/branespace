from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import connect_readonly_database
from branespace.kernel.domain.branes import (
    BraneValidationError,
    Relation,
    RelationParticipant,
    require_non_empty,
    validate_relation_participants,
    validate_relation_schema_version,
    validate_relation_target_type,
    validate_relation_weight,
)

CREATE_RELATION_SAVEPOINT = "create_relation_projection"


@dataclass(frozen=True)
class RelationAdjacencyEntry:
    anchor_target_type: str
    anchor_target_id: str
    relation_type: str
    source_event_sequence: int
    relation_id: str
    peer_role: str
    peer_target_type: str
    peer_target_id: str
    relation_created_at: str
    source_event_id: str


@dataclass(frozen=True)
class RelationReadResult:
    relation_id: str
    relation_type: str
    source_event_id: str
    created_at: str
    relation: Relation | None
    error: str | None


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
        weight: float = 1.0,
        schema_version: int = 1,
    ) -> Relation:
        normalized_relation_id = require_non_empty("relation_id", relation_id)
        normalized_relation_type = require_non_empty("relation_type", relation_type)
        normalized_source_event_id = require_non_empty("source_event_id", source_event_id)
        normalized_participants = tuple(participants)
        validate_relation_participants(normalized_participants)
        normalized_weight = validate_relation_weight(weight)
        normalized_schema_version = validate_relation_schema_version(schema_version)

        self._connection.execute(f"SAVEPOINT {CREATE_RELATION_SAVEPOINT}")
        try:
            self._connection.execute(
                """
                INSERT INTO relations (
                    id,
                    relation_type,
                    source_event_id,
                    weight,
                    schema_version
                )
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    normalized_relation_id,
                    normalized_relation_type,
                    normalized_source_event_id,
                    normalized_weight,
                    normalized_schema_version,
                ),
            )
            self._connection.executemany(
                """
                INSERT INTO relation_participants (
                    relation_id,
                    position,
                    role,
                    target_type,
                    target_id
                )
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    (
                        normalized_relation_id,
                        participant.position,
                        participant.role,
                        participant.target_type.value,
                        participant.target_id,
                    )
                    for participant in normalized_participants
                ),
            )
            project_relation_adjacency(
                self._connection,
                relation_id=normalized_relation_id,
                relation_type=normalized_relation_type,
                participants=normalized_participants,
                source_event_id=normalized_source_event_id,
            )
        except sqlite3.IntegrityError as exc:
            rollback_savepoint(self._connection, CREATE_RELATION_SAVEPOINT)
            raise BraneValidationError("relation could not be persisted.") from exc
        except Exception:
            rollback_savepoint(self._connection, CREATE_RELATION_SAVEPOINT)
            raise
        else:
            self._connection.execute(f"RELEASE SAVEPOINT {CREATE_RELATION_SAVEPOINT}")

        return self._relation_by_id(normalized_relation_id)

    def get_relation(self, relation_id: str) -> Relation | None:
        relation_row = self._connection.execute(
            """
            SELECT id, relation_type, source_event_id, created_at, weight, schema_version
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
            SELECT DISTINCT
                r.id,
                r.relation_type,
                r.source_event_id,
                r.created_at,
                r.weight,
                r.schema_version
            FROM relations AS r
            JOIN relation_participants AS rp ON rp.relation_id = r.id
            WHERE rp.target_type = 'brane'
                AND rp.target_id = ?
            ORDER BY r.created_at, r.id
            """,
            (brane_id,),
        ).fetchall()
        return tuple(relation_from_rows(row, self._participant_rows(row["id"])) for row in rows)

    def list_relations_for_target_by_types(
        self,
        *,
        target_type: str,
        target_id: str,
        relation_types: Sequence[str],
        limit: int,
    ) -> tuple[Relation, ...]:
        normalized_target_type = validate_relation_target_type(target_type).value
        normalized_target_id = require_non_empty("target_id", target_id)
        normalized_relation_types = tuple(
            require_non_empty("relation_type", relation_type) for relation_type in relation_types
        )
        normalized_limit = validate_positive_integer("limit", limit)
        if not normalized_relation_types:
            return ()

        placeholders = ", ".join("?" for _ in normalized_relation_types)
        rows = self._connection.execute(
            f"""
            SELECT DISTINCT
                r.id,
                r.relation_type,
                r.source_event_id,
                r.created_at,
                r.weight,
                r.schema_version
            FROM relations AS r
            JOIN relation_participants AS rp ON rp.relation_id = r.id
            WHERE rp.target_type = ?
                AND rp.target_id = ?
                AND r.relation_type IN ({placeholders})
            ORDER BY r.created_at, r.id
            LIMIT ?
            """,
            (
                normalized_target_type,
                normalized_target_id,
                *normalized_relation_types,
                normalized_limit,
            ),
        ).fetchall()
        return tuple(relation_from_rows(row, self._participant_rows(row["id"])) for row in rows)

    def find_relation_by_type_and_participants(
        self,
        *,
        relation_type: str,
        participants: Sequence[RelationParticipant],
    ) -> Relation | None:
        normalized_relation_type = require_non_empty("relation_type", relation_type)
        normalized_participants = tuple(participants)
        validate_relation_participants(normalized_participants)
        participant_predicates = []
        participant_parameters: list[object] = []
        for participant in normalized_participants:
            participant_predicates.append(
                """
                AND EXISTS (
                    SELECT 1
                    FROM relation_participants AS rp
                    WHERE rp.relation_id = r.id
                        AND rp.position = ?
                        AND rp.role = ?
                        AND rp.target_type = ?
                        AND rp.target_id = ?
                )
                """
            )
            participant_parameters.extend(
                (
                    participant.position,
                    participant.role,
                    participant.target_type.value,
                    participant.target_id,
                )
            )

        row = self._connection.execute(
            f"""
            SELECT
                r.id,
                r.relation_type,
                r.source_event_id,
                r.created_at,
                r.weight,
                r.schema_version
            FROM relations AS r
            WHERE r.relation_type = ?
                AND (
                    SELECT COUNT(*)
                    FROM relation_participants AS rp_count
                    WHERE rp_count.relation_id = r.id
                ) = ?
                {" ".join(participant_predicates)}
            ORDER BY r.created_at, r.id
            LIMIT 1
            """,
            (
                normalized_relation_type,
                len(normalized_participants),
                *participant_parameters,
            ),
        ).fetchone()
        if row is None:
            return None
        return relation_from_rows(row, self._participant_rows(row["id"]))

    def _relation_by_id(self, relation_id: str) -> Relation:
        relation = self.get_relation(relation_id)
        if relation is None:
            raise BraneValidationError(f"relation not found: {relation_id}.")
        return relation

    def _participant_rows(self, relation_id: str) -> tuple[sqlite3.Row, ...]:
        return participant_rows(self._connection, relation_id)


class RelationReadError(RuntimeError):
    """Raised when the relation registry cannot be read from SQLite."""


def read_relation_adjacency_window(
    path: Path,
    *,
    anchor_target_type: str,
    anchor_target_id: str,
    relation_type: str,
    after_sequence: int,
    limit: int,
) -> tuple[RelationAdjacencyEntry, ...]:
    normalized_anchor_target_type = require_non_empty("anchor_target_type", anchor_target_type)
    normalized_anchor_target_id = require_non_empty("anchor_target_id", anchor_target_id)
    normalized_relation_type = require_non_empty("relation_type", relation_type)
    normalized_after_sequence = validate_non_negative_integer("after_sequence", after_sequence)
    normalized_limit = validate_positive_integer("limit", limit)

    try:
        connection = connect_readonly_database(path)
        try:
            rows = connection.execute(
                """
                WITH page_sequences AS (
                    SELECT source_event_sequence
                    FROM (
                        SELECT DISTINCT source_event_sequence
                        FROM relation_adjacency
                        WHERE anchor_target_type = ?
                            AND anchor_target_id = ?
                            AND relation_type = ?
                            AND source_event_sequence > ?
                        ORDER BY source_event_sequence
                        LIMIT ?
                    )
                )
                SELECT
                    anchor_target_type,
                    anchor_target_id,
                    relation_type,
                    source_event_sequence,
                    relation_id,
                    peer_role,
                    peer_target_type,
                    peer_target_id,
                    relation_created_at,
                    source_event_id
                FROM relation_adjacency
                WHERE anchor_target_type = ?
                    AND anchor_target_id = ?
                    AND relation_type = ?
                    AND source_event_sequence IN (
                        SELECT source_event_sequence FROM page_sequences
                    )
                ORDER BY
                    source_event_sequence,
                    relation_id,
                    peer_role,
                    peer_target_type,
                    peer_target_id
                """,
                (
                    normalized_anchor_target_type,
                    normalized_anchor_target_id,
                    normalized_relation_type,
                    normalized_after_sequence,
                    normalized_limit,
                    normalized_anchor_target_type,
                    normalized_anchor_target_id,
                    normalized_relation_type,
                ),
            ).fetchall()
            return tuple(relation_adjacency_entry_from_row(row) for row in rows)
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise RelationReadError(str(exc)) from exc


def read_relation_adjacency_latest_window(
    path: Path,
    *,
    anchor_target_type: str,
    anchor_target_id: str,
    relation_type: str,
    limit: int,
) -> tuple[RelationAdjacencyEntry, ...]:
    normalized_anchor_target_type = require_non_empty("anchor_target_type", anchor_target_type)
    normalized_anchor_target_id = require_non_empty("anchor_target_id", anchor_target_id)
    normalized_relation_type = require_non_empty("relation_type", relation_type)
    normalized_limit = validate_positive_integer("limit", limit)

    try:
        connection = connect_readonly_database(path)
        try:
            rows = connection.execute(
                """
                WITH page_sequences AS (
                    SELECT source_event_sequence
                    FROM (
                        SELECT DISTINCT source_event_sequence
                        FROM relation_adjacency
                        WHERE anchor_target_type = ?
                            AND anchor_target_id = ?
                            AND relation_type = ?
                        ORDER BY source_event_sequence DESC
                        LIMIT ?
                    )
                )
                SELECT
                    anchor_target_type,
                    anchor_target_id,
                    relation_type,
                    source_event_sequence,
                    relation_id,
                    peer_role,
                    peer_target_type,
                    peer_target_id,
                    relation_created_at,
                    source_event_id
                FROM relation_adjacency
                WHERE anchor_target_type = ?
                    AND anchor_target_id = ?
                    AND relation_type = ?
                    AND source_event_sequence IN (
                        SELECT source_event_sequence FROM page_sequences
                    )
                ORDER BY
                    source_event_sequence DESC,
                    relation_id DESC,
                    peer_role DESC,
                    peer_target_type DESC,
                    peer_target_id DESC
                """,
                (
                    normalized_anchor_target_type,
                    normalized_anchor_target_id,
                    normalized_relation_type,
                    normalized_limit,
                    normalized_anchor_target_type,
                    normalized_anchor_target_id,
                    normalized_relation_type,
                ),
            ).fetchall()
            return tuple(relation_adjacency_entry_from_row(row) for row in rows)
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise RelationReadError(str(exc)) from exc


def read_relation_adjacency_before_window(
    path: Path,
    *,
    anchor_target_type: str,
    anchor_target_id: str,
    relation_type: str,
    before_sequence: int,
    limit: int,
) -> tuple[RelationAdjacencyEntry, ...]:
    normalized_anchor_target_type = require_non_empty("anchor_target_type", anchor_target_type)
    normalized_anchor_target_id = require_non_empty("anchor_target_id", anchor_target_id)
    normalized_relation_type = require_non_empty("relation_type", relation_type)
    normalized_before_sequence = validate_positive_integer("before_sequence", before_sequence)
    normalized_limit = validate_positive_integer("limit", limit)

    try:
        connection = connect_readonly_database(path)
        try:
            rows = connection.execute(
                """
                WITH page_sequences AS (
                    SELECT source_event_sequence
                    FROM (
                        SELECT DISTINCT source_event_sequence
                        FROM relation_adjacency
                        WHERE anchor_target_type = ?
                            AND anchor_target_id = ?
                            AND relation_type = ?
                            AND source_event_sequence < ?
                        ORDER BY source_event_sequence DESC
                        LIMIT ?
                    )
                )
                SELECT
                    anchor_target_type,
                    anchor_target_id,
                    relation_type,
                    source_event_sequence,
                    relation_id,
                    peer_role,
                    peer_target_type,
                    peer_target_id,
                    relation_created_at,
                    source_event_id
                FROM relation_adjacency
                WHERE anchor_target_type = ?
                    AND anchor_target_id = ?
                    AND relation_type = ?
                    AND source_event_sequence IN (
                        SELECT source_event_sequence FROM page_sequences
                    )
                ORDER BY
                    source_event_sequence DESC,
                    relation_id DESC,
                    peer_role DESC,
                    peer_target_type DESC,
                    peer_target_id DESC
                """,
                (
                    normalized_anchor_target_type,
                    normalized_anchor_target_id,
                    normalized_relation_type,
                    normalized_before_sequence,
                    normalized_limit,
                    normalized_anchor_target_type,
                    normalized_anchor_target_id,
                    normalized_relation_type,
                ),
            ).fetchall()
            return tuple(relation_adjacency_entry_from_row(row) for row in rows)
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise RelationReadError(str(exc)) from exc


def read_relations_for_target(
    path: Path,
    *,
    target_type: str,
    target_id: str,
    limit: int,
) -> tuple[Relation, ...]:
    try:
        connection = connect_readonly_database(path)
        try:
            rows = connection.execute(
                """
                SELECT DISTINCT
                    r.id,
                    r.relation_type,
                    r.source_event_id,
                    r.created_at,
                    r.weight,
                    r.schema_version
                FROM relations AS r
                JOIN relation_participants AS rp ON rp.relation_id = r.id
                WHERE rp.target_type = ?
                    AND rp.target_id = ?
                ORDER BY r.created_at, r.id
                LIMIT ?
                """,
                (target_type, target_id, limit),
            ).fetchall()
            return tuple(
                relation_from_rows(row, participant_rows(connection, row["id"])) for row in rows
            )
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise RelationReadError(str(exc)) from exc


def read_relation_results_for_target(
    path: Path,
    *,
    target_type: str,
    target_id: str,
    limit: int,
) -> tuple[RelationReadResult, ...]:
    try:
        connection = connect_readonly_database(path)
        try:
            rows = connection.execute(
                """
                SELECT DISTINCT
                    r.id,
                    r.relation_type,
                    r.source_event_id,
                    r.created_at,
                    r.weight,
                    r.schema_version
                FROM relations AS r
                JOIN relation_participants AS rp ON rp.relation_id = r.id
                WHERE rp.target_type = ?
                    AND rp.target_id = ?
                ORDER BY r.created_at, r.id
                LIMIT ?
                """,
                (target_type, target_id, limit),
            ).fetchall()
            return tuple(relation_read_result_from_row(connection, row) for row in rows)
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise RelationReadError(str(exc)) from exc


def read_relation_results_for_target_by_types(
    path: Path,
    *,
    target_type: str,
    target_id: str,
    relation_types: Sequence[str],
    limit: int,
) -> tuple[RelationReadResult, ...]:
    normalized_target_type = validate_relation_target_type(target_type).value
    normalized_target_id = require_non_empty("target_id", target_id)
    normalized_relation_types = tuple(
        require_non_empty("relation_type", relation_type) for relation_type in relation_types
    )
    normalized_limit = validate_positive_integer("limit", limit)
    if not normalized_relation_types:
        return ()

    placeholders = ", ".join("?" for _ in normalized_relation_types)
    try:
        connection = connect_readonly_database(path)
        try:
            rows = connection.execute(
                f"""
                SELECT DISTINCT
                    r.id,
                    r.relation_type,
                    r.source_event_id,
                    r.created_at,
                    r.weight,
                    r.schema_version
                FROM relations AS r
                JOIN relation_participants AS rp ON rp.relation_id = r.id
                WHERE rp.target_type = ?
                    AND rp.target_id = ?
                    AND r.relation_type IN ({placeholders})
                ORDER BY r.created_at, r.id
                LIMIT ?
                """,
                (
                    normalized_target_type,
                    normalized_target_id,
                    *normalized_relation_types,
                    normalized_limit,
                ),
            ).fetchall()
            return tuple(relation_read_result_from_row(connection, row) for row in rows)
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise RelationReadError(str(exc)) from exc


def read_relation_results_by_types(
    path: Path,
    *,
    relation_types: Sequence[str],
    limit: int,
) -> tuple[RelationReadResult, ...]:
    normalized_relation_types = tuple(
        require_non_empty("relation_type", relation_type) for relation_type in relation_types
    )
    normalized_limit = validate_positive_integer("limit", limit)
    if not normalized_relation_types:
        return ()

    placeholders = ", ".join("?" for _ in normalized_relation_types)
    try:
        connection = connect_readonly_database(path)
        try:
            rows = connection.execute(
                f"""
                SELECT
                    r.id,
                    r.relation_type,
                    r.source_event_id,
                    r.created_at,
                    r.weight,
                    r.schema_version
                FROM relations AS r
                WHERE r.relation_type IN ({placeholders})
                ORDER BY r.created_at, r.id
                LIMIT ?
                """,
                (
                    *normalized_relation_types,
                    normalized_limit,
                ),
            ).fetchall()
            return tuple(relation_read_result_from_row(connection, row) for row in rows)
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise RelationReadError(str(exc)) from exc


def project_relation_adjacency(
    connection: sqlite3.Connection,
    *,
    relation_id: str,
    relation_type: str,
    participants: Sequence[RelationParticipant],
    source_event_id: str,
) -> None:
    row = connection.execute(
        """
        SELECT
            r.created_at AS relation_created_at,
            r.source_event_id AS source_event_id,
            e.sequence AS source_event_sequence
        FROM relations AS r
        JOIN events AS e ON e.id = r.source_event_id
        WHERE r.id = ?
            AND r.source_event_id = ?
        """,
        (relation_id, source_event_id),
    ).fetchone()
    if row is None:
        raise BraneValidationError("relation adjacency source event could not be found.")

    ordered_participants = tuple(participants)
    adjacency_rows = []
    for anchor_index, anchor in enumerate(ordered_participants):
        for peer_index, peer in enumerate(ordered_participants):
            if anchor_index == peer_index:
                continue
            adjacency_rows.append(
                (
                    anchor.target_type.value,
                    anchor.target_id,
                    relation_type,
                    row["source_event_sequence"],
                    relation_id,
                    peer.role,
                    peer.target_type.value,
                    peer.target_id,
                    row["relation_created_at"],
                    row["source_event_id"],
                )
            )

    connection.executemany(
        """
        INSERT INTO relation_adjacency (
            anchor_target_type,
            anchor_target_id,
            relation_type,
            source_event_sequence,
            relation_id,
            peer_role,
            peer_target_type,
            peer_target_id,
            relation_created_at,
            source_event_id
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        adjacency_rows,
    )


def participant_rows(
    connection: sqlite3.Connection,
    relation_id: str,
) -> tuple[sqlite3.Row, ...]:
    rows = connection.execute(
        """
        SELECT role, target_type, target_id, position
        FROM relation_participants
        WHERE relation_id = ?
        ORDER BY position
        """,
        (relation_id,),
    ).fetchall()
    return tuple(rows)


def relation_adjacency_entry_from_row(row: sqlite3.Row) -> RelationAdjacencyEntry:
    return RelationAdjacencyEntry(
        anchor_target_type=row["anchor_target_type"],
        anchor_target_id=row["anchor_target_id"],
        relation_type=row["relation_type"],
        source_event_sequence=row["source_event_sequence"],
        relation_id=row["relation_id"],
        peer_role=row["peer_role"],
        peer_target_type=row["peer_target_type"],
        peer_target_id=row["peer_target_id"],
        relation_created_at=row["relation_created_at"],
        source_event_id=row["source_event_id"],
    )


def relation_read_result_from_row(
    connection: sqlite3.Connection,
    row: sqlite3.Row,
) -> RelationReadResult:
    try:
        relation = relation_from_rows(row, participant_rows(connection, row["id"]))
    except BraneValidationError:
        return RelationReadResult(
            relation_id=row["id"],
            relation_type=row["relation_type"],
            source_event_id=row["source_event_id"],
            created_at=row["created_at"],
            relation=None,
            error="relation invalid",
        )
    return RelationReadResult(
        relation_id=row["id"],
        relation_type=row["relation_type"],
        source_event_id=row["source_event_id"],
        created_at=row["created_at"],
        relation=relation,
        error=None,
    )


def validate_non_negative_integer(field_name: str, value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise BraneValidationError(f"{field_name} must be an integer.")
    if value < 0:
        raise BraneValidationError(f"{field_name} must be non-negative.")
    return value


def validate_positive_integer(field_name: str, value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise BraneValidationError(f"{field_name} must be an integer.")
    if value < 1:
        raise BraneValidationError(f"{field_name} must be positive.")
    return value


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
                target_type=row["target_type"],
                target_id=row["target_id"],
                position=row["position"],
            )
            for row in participant_rows
        ),
        source_event_id=relation_row["source_event_id"],
        created_at=relation_row["created_at"],
        weight=relation_row["weight"],
        schema_version=relation_row["schema_version"],
    )


def rollback_savepoint(connection: sqlite3.Connection, savepoint_name: str) -> None:
    connection.execute(f"ROLLBACK TO SAVEPOINT {savepoint_name}")
    connection.execute(f"RELEASE SAVEPOINT {savepoint_name}")
