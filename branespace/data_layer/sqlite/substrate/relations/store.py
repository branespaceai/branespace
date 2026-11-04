from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import connect_readonly_database
from branespace.kernel.domain.substrate.branes import (
    BraneValidationError,
    Relation,
    RelationParticipant,
    require_non_empty,
    validate_relation_participants,
    validate_relation_schema_version,
    validate_relation_target_type,
    validate_relation_weight,
)
from branespace.kernel.ports.substrate.relations import (
    RELATION_READ_FAILED_REASON,
    RelationAdjacencyEntry,
    RelationReadError,
    RelationReadResult,
)

CREATE_RELATION_SAVEPOINT = "create_relation_projection"
SQLITE_MAX_INTEGER = (1 << 63) - 1


class SQLiteRelationStore:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def read_results_for_target(
        self, *, target_type: str, target_id: str, limit: int
    ) -> tuple[RelationReadResult, ...]:
        target_type = validate_relation_target_type(target_type).value
        target_id = require_non_empty("target_id", target_id)
        if type(limit) is not int or not 1 <= limit <= 100:
            raise RelationReadError("relation inspection limit must be between 1 and 100.")
        try:
            rows = self._connection.execute(
                "SELECT r.id, r.relation_type, r.source_event_id, r.created_at, "
                "r.weight, r.schema_version FROM relations r "
                "WHERE EXISTS (SELECT 1 FROM relation_participants p "
                "WHERE p.relation_id = r.id AND p.target_type = ? "
                "AND p.target_id COLLATE BINARY = ?) "
                "ORDER BY r.created_at COLLATE BINARY, r.id COLLATE BINARY LIMIT ?",
                (target_type, target_id, limit),
            ).fetchall()
            return tuple(relation_read_result_from_row(self._connection, row) for row in rows)
        except sqlite3.Error, OSError, OverflowError:
            raise RelationReadError(RELATION_READ_FAILED_REASON) from None

    def read_results_by_types(
        self, *, relation_types: Sequence[str], limit: int
    ) -> tuple[RelationReadResult, ...]:
        if type(limit) is not int or not 1 <= limit <= 101:
            raise RelationReadError("relation inspection limit must be between 1 and 101.")
        types = tuple(require_non_empty("relation_type", value) for value in relation_types)
        if not types:
            return ()
        placeholders = ", ".join("?" for _ in types)
        try:
            rows = self._connection.execute(
                "SELECT id, relation_type, source_event_id, created_at, weight, schema_version "
                f"FROM relations WHERE relation_type IN ({placeholders}) "
                "ORDER BY created_at COLLATE BINARY, id COLLATE BINARY LIMIT ?",
                (*types, limit),
            ).fetchall()
            return tuple(relation_read_result_from_row(self._connection, row) for row in rows)
        except sqlite3.Error, OSError, OverflowError:
            raise RelationReadError(RELATION_READ_FAILED_REASON) from None

    def read_adjacency_window(
        self,
        *,
        anchor_target_type: str,
        anchor_target_id: str,
        relation_type: str,
        limit: int,
        after_sequence: int | None = None,
        before_sequence: int | None = None,
    ) -> tuple[RelationAdjacencyEntry, ...]:
        if type(limit) is not int or not 1 <= limit <= 101:
            raise RelationReadError("relation window limit must be between 1 and 101.")
        if after_sequence is not None and before_sequence is not None:
            raise RelationReadError("relation window cursors are mutually exclusive.")
        predicate, parameters = "1 = 1", ()
        try:
            if after_sequence is not None:
                predicate, parameters = (
                    "source_event_sequence > ?",
                    (validate_non_negative_integer("after_sequence", after_sequence),),
                )
            elif before_sequence is not None:
                predicate, parameters = (
                    "source_event_sequence < ?",
                    (validate_positive_integer("before_sequence", before_sequence),),
                )
        except BraneValidationError:
            raise RelationReadError("relation window cursor is invalid.") from None
        return _read_adjacency_in_session(
            self._connection,
            anchor_target_type=validate_relation_target_type(anchor_target_type).value,
            anchor_target_id=require_non_empty("anchor_target_id", anchor_target_id),
            relation_type=require_non_empty("relation_type", relation_type),
            limit=limit,
            cursor_predicate=predicate,
            cursor_parameters=parameters,
            descending=after_sequence is None,
        )

    def create_relations(self, projections):
        from branespace.data_layer.agent_custody.graph_sets.write import create_relation_projections

        return create_relation_projections(self, projections, dialect="sqlite")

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
            row = self._connection.execute(
                """
                INSERT INTO relations (
                    id,
                    relation_type,
                    source_event_id,
                    weight,
                    schema_version
                )
                VALUES (?, ?, ?, ?, ?)
                RETURNING id, relation_type, source_event_id, created_at, weight, schema_version
                """,
                (
                    normalized_relation_id,
                    normalized_relation_type,
                    normalized_source_event_id,
                    normalized_weight,
                    normalized_schema_version,
                ),
            ).fetchone()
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

        return Relation(
            **dict(row),
            participants=normalized_participants,
        )

    def read_matches(self, selectors):
        from branespace.data_layer.agent_custody.graph_sets.read import read_relation_matches

        return read_relation_matches(
            self._connection, selectors, dialect='sqlite', decode=relation_from_rows
        )

    def get_relations(self, relation_ids) -> dict[str, Relation]:
        """Read exact graph witnesses in bounded sets within the caller's snapshot."""
        identities = tuple(
            dict.fromkeys(require_non_empty("relation_id", value) for value in relation_ids)
        )
        result = {}
        query = (
            "SELECT r.id,r.relation_type,r.source_event_id,r.created_at,r.weight,r.schema_version,"
            "p.role,p.target_type,p.target_id,p.position FROM relations r "
            "LEFT JOIN relation_participants p ON p.relation_id=r.id "
            "WHERE r.id IN ({}) ORDER BY r.id,p.position"
        )
        for offset in range(0, len(identities), 500):
            batch = identities[offset : offset + 500]
            placeholders = ",".join("?" for _ in batch)
            found = self._connection.execute(query.format(placeholders), batch).fetchall()
            grouped = {}
            for row in found:
                record, participants = grouped.setdefault(
                    row["id"],
                    (
                        {
                            key: row[key]
                            for key in (
                                "id",
                                "relation_type",
                                "source_event_id",
                                "created_at",
                                "weight",
                                "schema_version",
                            )
                        },
                        [],
                    ),
                )
                if row["position"] is not None:
                    participants.append(
                        {key: row[key] for key in ("role", "target_type", "target_id", "position")}
                    )
            result.update(
                {
                    identity: relation_from_rows(record, participants)
                    for identity, (record, participants) in grouped.items()
                }
            )
        return result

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
    return _read_relation_adjacency_entries(
        path,
        anchor_target_type=normalized_anchor_target_type,
        anchor_target_id=normalized_anchor_target_id,
        relation_type=normalized_relation_type,
        cursor_predicate="source_event_sequence > ?",
        cursor_parameters=(normalized_after_sequence,),
        descending=False,
        limit=normalized_limit,
    )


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
    return _read_relation_adjacency_entries(
        path,
        anchor_target_type=normalized_anchor_target_type,
        anchor_target_id=normalized_anchor_target_id,
        relation_type=normalized_relation_type,
        cursor_predicate="1 = 1",
        cursor_parameters=(),
        descending=True,
        limit=normalized_limit,
    )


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

    return _read_relation_adjacency_entries(
        path,
        anchor_target_type=normalized_anchor_target_type,
        anchor_target_id=normalized_anchor_target_id,
        relation_type=normalized_relation_type,
        cursor_predicate="source_event_sequence < ?",
        cursor_parameters=(normalized_before_sequence,),
        descending=True,
        limit=normalized_limit,
    )


def _read_relation_adjacency_entries(
    path: Path,
    *,
    anchor_target_type: str,
    anchor_target_id: str,
    relation_type: str,
    cursor_predicate: str,
    cursor_parameters: tuple[object, ...],
    descending: bool,
    limit: int,
) -> tuple[RelationAdjacencyEntry, ...]:
    try:
        connection = connect_readonly_database(path)
        try:
            return _read_adjacency_in_session(
                connection,
                anchor_target_type=anchor_target_type,
                anchor_target_id=anchor_target_id,
                relation_type=relation_type,
                cursor_predicate=cursor_predicate,
                cursor_parameters=cursor_parameters,
                descending=descending,
                limit=limit,
            )
        finally:
            connection.close()
    except (OSError, sqlite3.Error, OverflowError) as exc:
        raise RelationReadError(RELATION_READ_FAILED_REASON) from exc


def _read_adjacency_in_session(
    connection: sqlite3.Connection,
    *,
    anchor_target_type: str,
    anchor_target_id: str,
    relation_type: str,
    cursor_predicate: str,
    cursor_parameters: tuple[object, ...],
    descending: bool,
    limit: int,
) -> tuple[RelationAdjacencyEntry, ...]:
    direction = "DESC" if descending else "ASC"
    try:
        rows = connection.execute(
            f"""
            WITH page_sequences AS (
                SELECT source_event_sequence
                FROM (
                    SELECT DISTINCT source_event_sequence
                    FROM relation_adjacency
                    WHERE anchor_target_type = ?
                        AND anchor_target_id = ?
                        AND relation_type = ?
                        AND ({cursor_predicate})
                    ORDER BY source_event_sequence {direction}
                    LIMIT ?
                )
            )
            SELECT
                adjacency.anchor_target_type,
                adjacency.anchor_target_id,
                adjacency.relation_type,
                adjacency.source_event_sequence,
                adjacency.relation_id,
                adjacency.peer_role,
                adjacency.peer_target_type,
                adjacency.peer_target_id,
                adjacency.relation_created_at,
                adjacency.source_event_id,
                canonical_relation.id AS canonical_relation_id,
                canonical_relation.relation_type AS canonical_relation_type,
                canonical_relation.source_event_id AS canonical_source_event_id,
                canonical_relation.created_at AS canonical_relation_created_at,
                canonical_event.id AS canonical_event_id,
                canonical_event.sequence AS canonical_source_event_sequence,
                EXISTS (
                    SELECT 1
                    FROM relation_participants AS canonical_anchor
                    JOIN relation_participants AS canonical_peer
                        ON canonical_peer.relation_id = canonical_anchor.relation_id
                        AND canonical_peer.position <> canonical_anchor.position
                    WHERE canonical_anchor.relation_id = adjacency.relation_id
                        AND canonical_anchor.target_type = adjacency.anchor_target_type
                        AND canonical_anchor.target_id = adjacency.anchor_target_id
                        AND canonical_peer.role = adjacency.peer_role
                        AND canonical_peer.target_type = adjacency.peer_target_type
                        AND canonical_peer.target_id = adjacency.peer_target_id
                ) AS canonical_participant_pair_exists
            FROM relation_adjacency AS adjacency
            LEFT JOIN relations AS canonical_relation
                ON canonical_relation.id = adjacency.relation_id
            LEFT JOIN events AS canonical_event
                ON canonical_event.id = canonical_relation.source_event_id
            WHERE adjacency.anchor_target_type = ?
                AND adjacency.anchor_target_id = ?
                AND adjacency.relation_type = ?
                AND adjacency.source_event_sequence IN (
                    SELECT source_event_sequence FROM page_sequences
                )
            ORDER BY
                adjacency.source_event_sequence {direction},
                adjacency.relation_id {direction},
                adjacency.peer_role {direction},
                adjacency.peer_target_type {direction},
                adjacency.peer_target_id {direction}
            """,
            (
                anchor_target_type,
                anchor_target_id,
                relation_type,
                *cursor_parameters,
                limit,
                anchor_target_type,
                anchor_target_id,
                relation_type,
            ),
        ).fetchall()
        return relation_adjacency_entries_from_rows(rows)
    except (OSError, sqlite3.Error, OverflowError) as exc:
        raise RelationReadError(RELATION_READ_FAILED_REASON) from exc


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
    except (OSError, sqlite3.Error, OverflowError) as exc:
        raise RelationReadError(RELATION_READ_FAILED_REASON) from exc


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
    except (OSError, sqlite3.Error, OverflowError) as exc:
        raise RelationReadError(RELATION_READ_FAILED_REASON) from exc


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
    except (OSError, sqlite3.Error, OverflowError) as exc:
        raise RelationReadError(RELATION_READ_FAILED_REASON) from exc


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
    except (OSError, sqlite3.Error, OverflowError) as exc:
        raise RelationReadError(RELATION_READ_FAILED_REASON) from exc


def project_relation_adjacency(
    connection: sqlite3.Connection,
    *,
    relation_id: str,
    relation_type: str,
    participants: Sequence[RelationParticipant],
    source_event_id: str,
) -> None:
    ordered = tuple(participants)
    values = tuple(
        (
            anchor.target_type.value,
            anchor.target_id,
            relation_type,
            peer.role,
            peer.target_type.value,
            peer.target_id,
            relation_id,
            source_event_id,
        )
        for anchor_index, anchor in enumerate(ordered)
        for peer_index, peer in enumerate(ordered)
        if anchor_index != peer_index
    )
    cursor = connection.executemany(
        """
        INSERT INTO relation_adjacency (
            anchor_target_type, anchor_target_id, relation_type, source_event_sequence,
            relation_id, peer_role, peer_target_type, peer_target_id,
            relation_created_at, source_event_id
        )
        SELECT ?, ?, ?, e.sequence, r.id, ?, ?, ?, r.created_at, e.id
        FROM relations r JOIN events e ON e.id = r.source_event_id
        WHERE r.id = ? AND r.source_event_id = ?
        """,
        values,
    )
    if cursor.rowcount != len(values):
        raise BraneValidationError("relation adjacency source event could not be found.")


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


def relation_adjacency_entries_from_rows(
    rows: Sequence[sqlite3.Row],
) -> tuple[RelationAdjacencyEntry, ...]:
    try:
        return tuple(relation_adjacency_entry_from_row(row) for row in rows)
    except (IndexError, TypeError, ValueError) as exc:
        raise RelationReadError("relation adjacency contains invalid data.") from exc


def relation_adjacency_entry_from_row(row: sqlite3.Row) -> RelationAdjacencyEntry:
    anchor_target_type = validate_relation_target_type(row["anchor_target_type"]).value
    anchor_target_id = require_non_empty("anchor_target_id", row["anchor_target_id"])
    relation_type = require_non_empty("relation_type", row["relation_type"])
    source_event_sequence = validate_positive_integer(
        "source_event_sequence",
        row["source_event_sequence"],
    )
    relation_id = require_non_empty("relation_id", row["relation_id"])
    peer_role = require_non_empty("peer_role", row["peer_role"])
    peer_target_type = validate_relation_target_type(row["peer_target_type"]).value
    peer_target_id = require_non_empty("peer_target_id", row["peer_target_id"])
    relation_created_at = require_non_empty(
        "relation_created_at",
        row["relation_created_at"],
    )
    source_event_id = require_non_empty("source_event_id", row["source_event_id"])

    canonical_relation_id = require_non_empty(
        "canonical_relation_id",
        row["canonical_relation_id"],
    )
    canonical_relation_type = require_non_empty(
        "canonical_relation_type",
        row["canonical_relation_type"],
    )
    canonical_source_event_id = require_non_empty(
        "canonical_source_event_id",
        row["canonical_source_event_id"],
    )
    canonical_relation_created_at = require_non_empty(
        "canonical_relation_created_at",
        row["canonical_relation_created_at"],
    )
    canonical_event_id = require_non_empty("canonical_event_id", row["canonical_event_id"])
    canonical_source_event_sequence = validate_positive_integer(
        "canonical_source_event_sequence",
        row["canonical_source_event_sequence"],
    )
    canonical_participant_pair_exists = row["canonical_participant_pair_exists"]
    if (
        relation_id != canonical_relation_id
        or relation_type != canonical_relation_type
        or relation_created_at != canonical_relation_created_at
        or source_event_id != canonical_source_event_id
        or source_event_id != canonical_event_id
        or source_event_sequence != canonical_source_event_sequence
        or canonical_participant_pair_exists != 1
    ):
        raise BraneValidationError("relation adjacency does not match canonical relation facts.")

    return RelationAdjacencyEntry(
        anchor_target_type=anchor_target_type,
        anchor_target_id=anchor_target_id,
        relation_type=relation_type,
        source_event_sequence=source_event_sequence,
        relation_id=relation_id,
        peer_role=peer_role,
        peer_target_type=peer_target_type,
        peer_target_id=peer_target_id,
        relation_created_at=relation_created_at,
        source_event_id=source_event_id,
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
    if value > SQLITE_MAX_INTEGER:
        raise BraneValidationError(f"{field_name} exceeds SQLite integer range.")
    return value


def validate_positive_integer(field_name: str, value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise BraneValidationError(f"{field_name} must be an integer.")
    if value < 1:
        raise BraneValidationError(f"{field_name} must be positive.")
    if value > SQLITE_MAX_INTEGER:
        raise BraneValidationError(f"{field_name} exceeds SQLite integer range.")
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
