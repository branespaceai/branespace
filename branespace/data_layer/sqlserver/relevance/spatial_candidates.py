"""Native SQLServer metadata for scoped, bounded one-shot spatial candidates."""

import json
from contextlib import closing
from itertools import islice

from branespace.data_layer.sqlserver.database.statements import iter_rows
from branespace.data_layer.sqlserver.database.statements import numbered_bindings as native_bindings
from branespace.data_layer.sqlserver.database.statements import row as native_row
from branespace.data_layer.sqlserver.database.statements import rows as native_rows
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnValidationError,
    validate_uuid,
)
from branespace.kernel.domain.governance.identity import PrincipalScope, ResourceAuthorityError
from branespace.kernel.domain.spatial.semantic_neighborhood_rank import (
    MAX_SPATIAL_CANDIDATE_SESSIONS,
    MAX_SPATIAL_CANDIDATE_TURNS,
    MAX_SPATIAL_CANDIDATE_TURNS_PER_SESSION,
    MAX_SPATIAL_FOCUS_TURNS,
)
from branespace.kernel.ports.relevance.spatial_candidates import (
    MAX_SPATIAL_SEMANTIC_FOCUS_PAGE_TURNS,
    SpatialSemanticCandidateRecord,
    SpatialSemanticCandidateSnapshot,
    SpatialSemanticFocusPage,
    SpatialSemanticFocusPageCursor,
    SpatialSemanticFocusPageValidationError,
    SpatialSemanticFocusRecordSet,
    _validate_corpus_revision,
    _validate_turn_ids,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


class SQLServerSpatialCandidateReader:
    def __init__(self, connection, *, ownership) -> None:
        self._connection, self._ownership = (connection, ownership)

    def _private_focus(self, principal_scope, focus_session_id):
        if self._ownership._connection is not self._connection:
            raise TransactionScopeError("Spatial focus requires the owning session snapshot.")
        self._ownership._transactions.require_readable(self._connection)
        self._ownership.require_private_scope(principal_scope)
        validate_uuid("focus_session_id", focus_session_id)
        return self._ownership.get_owned(focus_session_id, principal_scope) is not None

    def read_private_focus_page(self, *, principal_scope, focus_session_id, **coordinates):
        if not self._private_focus(principal_scope, focus_session_id):
            return None
        return SQLServerSpatialFocusPageStore(self._connection).read_page(
            focus_session_id=focus_session_id, **coordinates
        )

    def read_private_focus_records(self, *, principal_scope, focus_session_id, **coordinates):
        if not self._private_focus(principal_scope, focus_session_id):
            return None
        return SQLServerSpatialFocusPageStore(self._connection).read_records(
            focus_session_id=focus_session_id, **coordinates
        )

    def read_private_snapshot(self, *, principal_scope, focus_session_id, focus_turn_id):
        if self._ownership._connection is not self._connection:
            raise TransactionScopeError("Spatial candidates require the owning session snapshot.")
        self._ownership._transactions.require_readable(self._connection)
        self._ownership.require_private_scope(principal_scope)
        focus_session_id = validate_uuid("focus_session_id", focus_session_id)
        if focus_turn_id is not None:
            focus_turn_id = validate_uuid("focus_turn_id", focus_turn_id)
        if self._ownership.get_owned(focus_session_id, principal_scope) is None:
            return None
        session = native_row(
            self._connection,
            "SELECT title_override, archived FROM conversation_agent_sessions WHERE conversation_id = %(1)s",
            native_bindings((focus_session_id,)),
        )
        if session is None:
            return None
        candidates = self._candidate_records(
            focus_session_id=focus_session_id, principal_scope=principal_scope
        )
        for conversation_id in {record.session_id for record in candidates}:
            if self._ownership.get_owned(conversation_id, principal_scope) is None:
                raise ResourceAuthorityError("Spatial candidate ownership is unavailable.")
        return SpatialSemanticCandidateSnapshot(
            focus_archived=bool(session["archived"]),
            focus_title=session["title_override"],
            focus_records=self._focus_records(
                focus_session_id=focus_session_id, focus_turn_id=focus_turn_id
            ),
            candidate_records=candidates,
        )

    def _focus_records(
        self, *, focus_session_id: str, focus_turn_id: str | None
    ) -> tuple[SpatialSemanticCandidateRecord, ...]:
        rows = native_rows(
            self._connection,
            (
                f"{_COMPLETED_TURN_SELECT}"
                f" WHERE t.conversation_id=%(session_id)s AND t.state='completed' AND "
                f"(%(turn_id)s IS NULL OR t.turn_id=%(turn_id)s) ORDER BY "
                f"t.accepted_event_sequence DESC,t.turn_id DESC OFFSET 0 ROWS FETCH NEXT "
                f"%(limit)s ROWS ONLY"
            ),
            {
                "session_id": focus_session_id,
                "turn_id": focus_turn_id,
                "limit": 1 if focus_turn_id is not None else MAX_SPATIAL_FOCUS_TURNS,
            },
        )
        return tuple(_record(record) for record in rows)

    def _candidate_records(
        self, *, focus_session_id: str, principal_scope: PrincipalScope
    ) -> tuple[SpatialSemanticCandidateRecord, ...]:
        ownership_parameters = (principal_scope.principal_id, principal_scope.private_space_id)
        rows = native_rows(
            self._connection,
            (
                "\n            WITH eligible_sessions AS (\n                SELECT\n          "
                "          s.conversation_id,\n                    s.title_override,\n       "
                "             GREATEST(\n                        s.updated_at,\n             "
                "           COALESCE(\n                            (\n                       "
                "         SELECT t2.updated_at\n                                FROM "
                "conversation_agent_turns t2\n                                WHERE "
                "t2.conversation_id = s.conversation_id\n                                "
                "ORDER BY t2.accepted_event_sequence DESC, t2.turn_id DESC\n                "
                "                OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY\n                     "
                "       ),\n                            s.updated_at\n                       "
                " )\n                    ) AS session_updated_at\n                FROM "
                "conversation_agent_sessions s\n                JOIN branes b ON b.id = "
                "s.conversation_id\n                WHERE b.brane_type = "
                "'core.conversation'\n                  AND s.archived = 0\n                 "
                " AND s.conversation_id != %(1)s\n                  AND EXISTS (SELECT 1 "
                "FROM resource_ownerships o WHERE o.resource_id = s.conversation_id AND "
                "o.principal_id = %(2)s AND o.private_space_id = %(3)s)\n                "
                "ORDER BY session_updated_at DESC, s.conversation_id DESC\n                "
                "OFFSET 0 ROWS FETCH NEXT %(4)s ROWS ONLY\n            ),\n            "
                "ranked_turns AS (\n                SELECT\n                    "
                "t.conversation_id AS session_id,\n                    es.title_override AS "
                "session_title,\n                    es.session_updated_at AS "
                "session_updated_at,\n                    t.turn_id,\n                    "
                "t.submitted_message_id,\n                    "
                "t.submitted_content_object_id,\n                    t.output_message_id,\n  "
                "                  t.output_content_object_id,\n                    "
                "t.created_at AS submitted_at,\n                    COALESCE(t.terminal_at, "
                "t.updated_at) AS output_at,\n                    "
                "t.accepted_event_sequence,\n                    t.latest_event_sequence AS "
                "completed_event_sequence,\n                    ROW_NUMBER() OVER (\n        "
                "                PARTITION BY t.conversation_id\n                        "
                "ORDER BY t.accepted_event_sequence DESC, t.turn_id DESC\n                  "
                "  ) AS session_turn_rank\n                FROM conversation_agent_turns t\n "
                "               JOIN eligible_sessions es ON es.conversation_id = "
                "t.conversation_id\n                WHERE t.state = 'completed'\n            "
                "      AND t.output_message_id IS NOT NULL\n                  AND "
                "t.output_content_object_id IS NOT NULL\n            )\n            SELECT\n  "
                "              session_id,\n                session_title,\n                "
                "session_updated_at,\n                turn_id,\n                "
                "submitted_message_id,\n                submitted_content_object_id,\n       "
                "         output_message_id,\n                output_content_object_id,\n    "
                "            submitted_at,\n                output_at,\n                "
                "accepted_event_sequence,\n                completed_event_sequence\n        "
                "    FROM ranked_turns\n            WHERE session_turn_rank <= %(5)s\n       "
                "     ORDER BY\n                session_updated_at DESC,\n                "
                "session_id DESC,\n                accepted_event_sequence DESC,\n           "
                "     turn_id DESC\n            OFFSET 0 ROWS FETCH NEXT %(6)s ROWS ONLY\n   "
                "         "
            ),
            native_bindings(
                (
                    focus_session_id,
                    *ownership_parameters,
                    MAX_SPATIAL_CANDIDATE_SESSIONS,
                    MAX_SPATIAL_CANDIDATE_TURNS_PER_SESSION,
                    MAX_SPATIAL_CANDIDATE_TURNS,
                )
            ),
        )
        return tuple(_record(row) for row in rows)


_COMPLETED_TURN_SELECT = (
    "\nSELECT\n    t.conversation_id AS session_id,\n    s.title_override AS session_title,\n "
    "   s.updated_at AS session_updated_at,\n    t.turn_id,\n    t.submitted_message_id,\n   "
    " t.submitted_content_object_id,\n    t.output_message_id,\n    "
    "t.output_content_object_id,\n    t.created_at AS submitted_at,\n    "
    "COALESCE(t.terminal_at, t.updated_at) AS output_at,\n    t.accepted_event_sequence,\n  "
    "  t.latest_event_sequence AS completed_event_sequence\nFROM conversation_agent_turns "
    "t\nJOIN conversation_agent_sessions s ON s.conversation_id = t.conversation_id\n"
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


_FOCUS_PAGE_LOOKAHEAD_TURNS = MAX_SPATIAL_SEMANTIC_FOCUS_PAGE_TURNS + 1


class SQLServerSpatialFocusPageStore:
    """Read deterministic pages without owning corpus-revision authority."""

    def __init__(self, connection: object) -> None:
        self._connection = connection

    def read_page(
        self,
        *,
        focus_session_id: str,
        focus_turn_id: str | None,
        corpus_revision: int,
        cursor: SpatialSemanticFocusPageCursor | None = None,
    ) -> SpatialSemanticFocusPage | None:
        try:
            focus_session_id = validate_uuid("focus_session_id", focus_session_id)
            if focus_turn_id is not None:
                focus_turn_id = validate_uuid("focus_turn_id", focus_turn_id)
        except AgentSessionTurnValidationError as exc:
            raise SpatialSemanticFocusPageValidationError(
                "focus page identity is invalid."
            ) from exc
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
        session = native_row(
            self._connection,
            (
                "\n            SELECT s.title_override, s.archived\n            FROM "
                "conversation_agent_sessions s\n            JOIN branes b ON b.id = "
                "s.conversation_id\n            WHERE s.conversation_id = %(1)s\n            "
                "  AND b.brane_type = 'core.conversation'\n            "
            ),
            native_bindings((focus_session_id,)),
        )
        if session is None:
            return None
        focus_archived = bool(session["archived"])
        if focus_archived:
            return SpatialSemanticFocusPage(
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                corpus_revision=corpus_revision,
                focus_archived=True,
                focus_title=session["title_override"],
                records=(),
                next_cursor=None,
            )
        if focus_turn_id is not None:
            rows = self._read_exact_turn(
                focus_session_id=focus_session_id, focus_turn_id=focus_turn_id
            )
        else:
            rows = self._read_latest_page(focus_session_id=focus_session_id, cursor=cursor)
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
            focus_archived=False,
            focus_title=session["title_override"],
            records=records,
            next_cursor=next_cursor,
        )

    def read_records(
        self, *, focus_session_id: str, turn_ids: tuple[str, ...], corpus_revision: int
    ) -> SpatialSemanticFocusRecordSet | None:
        """Read at most one page's exact completed turns in canonical order."""
        try:
            focus_session_id = validate_uuid("focus_session_id", focus_session_id)
            normalized_turn_ids = _validate_turn_ids(turn_ids)
        except AgentSessionTurnValidationError as exc:
            raise SpatialSemanticFocusPageValidationError(
                "focus record identity is invalid."
            ) from exc
        corpus_revision = _validate_corpus_revision(corpus_revision)
        session = native_row(
            self._connection,
            (
                "\n            SELECT s.archived\n            FROM "
                "conversation_agent_sessions s\n            JOIN branes b ON b.id = "
                "s.conversation_id\n            WHERE s.conversation_id = %(1)s\n            "
                "  AND b.brane_type = 'core.conversation'\n            "
            ),
            native_bindings((focus_session_id,)),
        )
        if session is None:
            return None
        focus_archived = bool(session["archived"])
        records: tuple[SpatialSemanticCandidateRecord, ...] = ()
        if not focus_archived:
            rows = self._bounded_rows(
                (
                    f"{_COMPLETED_FOCUS_TURN_SELECT}"
                    f" WHERE t.conversation_id=%(session_id)s"
                    f"{_ELIGIBLE_COMPLETED_TURN_CLAUSE}"
                    f" AND t.turn_id IN (SELECT turn_id FROM (SELECT j.[value] AS turn_id "
                    f"FROM OPENJSON(%(turn_ids)s) j) AS derived_0) ORDER BY "
                    f"t.accepted_event_sequence DESC,t.turn_id DESC OFFSET 0 ROWS FETCH "
                    f"NEXT %(limit)s ROWS ONLY"
                ),
                {
                    "session_id": focus_session_id,
                    "turn_ids": json.dumps(normalized_turn_ids),
                    "limit": MAX_SPATIAL_SEMANTIC_FOCUS_PAGE_TURNS,
                },
                maximum_rows=MAX_SPATIAL_SEMANTIC_FOCUS_PAGE_TURNS,
            )
            records = tuple(_record(row) for row in rows)
        return SpatialSemanticFocusRecordSet(
            focus_session_id=focus_session_id,
            corpus_revision=corpus_revision,
            focus_archived=focus_archived,
            records=records,
        )

    def _read_exact_turn(self, *, focus_session_id: str, focus_turn_id: str) -> tuple[dict, ...]:
        return self._bounded_rows(
            (
                f"{_COMPLETED_FOCUS_TURN_SELECT}"
                f" WHERE t.conversation_id=%(session_id)s AND t.turn_id=%(turn_id)s"
                f"{_ELIGIBLE_COMPLETED_TURN_CLAUSE}"
                f" ORDER BY t.accepted_event_sequence DESC,t.turn_id DESC OFFSET 0 ROWS FETCH "
                f"NEXT 1 ROWS ONLY"
            ),
            {"session_id": focus_session_id, "turn_id": focus_turn_id},
            maximum_rows=1,
        )

    def _read_latest_page(
        self, *, focus_session_id: str, cursor: SpatialSemanticFocusPageCursor | None
    ) -> tuple[dict, ...]:
        sequence, turn_id = (None, None) if cursor is None else cursor._sql_coordinate()
        return self._bounded_rows(
            (
                f"{_COMPLETED_FOCUS_TURN_SELECT}"
                f" WHERE t.conversation_id=%(session_id)s"
                f"{_ELIGIBLE_COMPLETED_TURN_CLAUSE}"
                f" AND (%(before_sequence)s IS NULL OR t.accepted_event_sequence<%(before_sequen"
                f"ce)s OR (t.accepted_event_sequence=%(before_sequence)s AND "
                f"t.turn_id<%(turn_id)s)) ORDER BY t.accepted_event_sequence DESC,t.turn_id "
                f"DESC OFFSET 0 ROWS FETCH NEXT %(limit)s ROWS ONLY"
            ),
            {
                "session_id": focus_session_id,
                "before_sequence": sequence,
                "turn_id": turn_id,
                "limit": _FOCUS_PAGE_LOOKAHEAD_TURNS,
            },
            maximum_rows=_FOCUS_PAGE_LOOKAHEAD_TURNS,
        )

    def _bounded_rows(
        self, sql: str, parameters: tuple[object, ...], *, maximum_rows: int
    ) -> tuple[dict, ...]:
        with closing(
            iter_rows(
                self._connection,
                sql,
                parameters,
            )
        ) as records:
            return tuple(islice(records, maximum_rows))


_COMPLETED_FOCUS_TURN_SELECT = (
    "\nSELECT\n    t.conversation_id AS session_id,\n    s.title_override AS session_title,\n "
    "   s.updated_at AS session_updated_at,\n    t.turn_id,\n    t.submitted_message_id,\n   "
    " t.submitted_content_object_id,\n    t.output_message_id,\n    "
    "t.output_content_object_id,\n    t.created_at AS submitted_at,\n    "
    "COALESCE(t.terminal_at, t.updated_at) AS output_at,\n    t.accepted_event_sequence,\n  "
    "  t.latest_event_sequence AS completed_event_sequence\nFROM conversation_agent_turns "
    "t\nJOIN conversation_agent_sessions s ON s.conversation_id = t.conversation_id\nJOIN "
    "branes b ON b.id = t.conversation_id\n"
)
_ELIGIBLE_COMPLETED_TURN_CLAUSE = (
    "\n AND b.brane_type = 'core.conversation'\n AND s.archived = 0\n AND t.state = "
    "'completed'\n AND t.output_message_id IS NOT NULL\n AND t.output_content_object_id IS "
    "NOT NULL\n"
)
