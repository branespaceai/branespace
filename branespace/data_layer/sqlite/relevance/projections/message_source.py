"""Canonical immutable message metadata and its bounded, contiguous change feed."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

MESSAGE_SOURCE_PLUGIN_ID = "ai.branespace.core.conversations"
MESSAGE_SOURCE_AUTHORITY_ID = MESSAGE_SOURCE_PLUGIN_ID + "/local"
MESSAGE_SOURCE_CORPUS_ID = "core.conversation.messages"
MAX_MESSAGE_SOURCE_PAGE = 256


@dataclass(frozen=True, slots=True)
class MessageRelevanceSource:
    message_id: str
    conversation_id: str
    turn_id: str
    content_object_id: str
    role: str
    eligible: bool
    source_event_sequence: int
    changed_event_sequence: int

    @property
    def reference(self) -> dict[str, str]:
        return {
            "authority_id": MESSAGE_SOURCE_AUTHORITY_ID,
            "brane_type_id": "core.message",
            "brane_id": self.message_id,
            "version_brane_type_id": "core.message",
            "version_brane_id": self.message_id,
        }


@dataclass(frozen=True, slots=True)
class MessageRelevanceChange:
    corpus_revision: int
    event_sequence: int
    source: MessageRelevanceSource


class SQLiteMessageRelevanceSource:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def current_revision(self) -> tuple[int, int]:
        row = self._connection.execute(
            "SELECT corpus_revision, source_event_sequence FROM conversation_relevance_changes "
            "ORDER BY corpus_revision DESC LIMIT 1"
        ).fetchone()
        return (0, 0) if row is None else (row[0], row[1])

    def count(self) -> int:
        return self._connection.execute(
            "SELECT COUNT(*) FROM conversation_relevance_messages WHERE eligible=1"
        ).fetchone()[0]

    def growth_preserves_messages(self, *, after_revision: int, minimum_revision: int) -> bool:
        """Prove bounded append-only growth, including any newer observed changes.

        Immutable new messages cannot obsolete a sealed older batch. Archive,
        restore (including change-back), deletion, gaps and an unreadable or
        oversized change window provide no such proof.
        """
        if not 0 <= after_revision < minimum_revision:
            return False
        rows = self._connection.execute(
            "SELECT c.corpus_revision,c.source_event_sequence AS change_sequence,"
            "m.source_event_sequence,m.changed_event_sequence,m.eligible "
            "FROM conversation_relevance_changes c "
            "LEFT JOIN conversation_relevance_messages m ON m.message_id=c.message_id "
            "WHERE c.corpus_revision>? ORDER BY c.corpus_revision LIMIT ?",
            (after_revision, MAX_MESSAGE_SOURCE_PAGE + 1),
        ).fetchall()
        return (
            0 < len(rows) <= MAX_MESSAGE_SOURCE_PAGE
            and rows[-1]["corpus_revision"] >= minimum_revision
            and all(
                row["corpus_revision"] == after_revision + index
                and row["eligible"] == 1
                and row["change_sequence"] == row["source_event_sequence"]
                and row["changed_event_sequence"] == row["source_event_sequence"]
                for index, row in enumerate(rows, 1)
            )
        )

    def get(self, message_id: str) -> MessageRelevanceSource | None:
        row = self._connection.execute(
            "SELECT * FROM conversation_relevance_messages WHERE message_id=?", (message_id,)
        ).fetchone()
        return None if row is None else self._decode(row)

    def focus_page(
        self, conversation_id: str, *, after: str = "", limit: int = MAX_MESSAGE_SOURCE_PAGE
    ) -> tuple[MessageRelevanceSource, ...]:
        self._limit(limit)
        rows = self._connection.execute(
            "SELECT * FROM conversation_relevance_messages "
            "WHERE conversation_id=? AND eligible=1 AND message_id>? "
            "ORDER BY message_id LIMIT ?",
            (conversation_id, after, limit),
        ).fetchall()
        return tuple(self._decode(row) for row in rows)

    def focus_revision(self, conversation_id: str) -> tuple[int, int]:
        row = self._connection.execute(
            "SELECT COUNT(*), COALESCE(MAX(changed_event_sequence),0) "
            "FROM conversation_relevance_messages WHERE conversation_id=? AND eligible=1",
            (conversation_id,),
        ).fetchone()
        return row[0], row[1]

    def list_changes(
        self, *, after_revision: int, through_revision: int, limit: int
    ) -> tuple[MessageRelevanceChange, ...]:
        self._limit(limit)
        head, _ = self.current_revision()
        if not 0 <= after_revision <= through_revision <= head:
            raise ValueError("message source revision is unavailable")
        rows = self._connection.execute(
            "SELECT c.corpus_revision, c.source_event_sequence AS change_event_sequence, m.* "
            "FROM conversation_relevance_changes c "
            "JOIN conversation_relevance_messages m ON m.message_id=c.message_id "
            "WHERE c.corpus_revision>? AND c.corpus_revision<=? "
            "ORDER BY c.corpus_revision LIMIT ?",
            (after_revision, through_revision, limit),
        ).fetchall()
        if [row["corpus_revision"] for row in rows] != list(
            range(after_revision + 1, min(after_revision + limit, through_revision) + 1)
        ):
            raise ValueError("message source feed is not contiguous")
        return tuple(
            MessageRelevanceChange(
                row["corpus_revision"], row["change_event_sequence"], self._decode(row)
            )
            for row in rows
        )

    @staticmethod
    def _limit(value: int) -> None:
        if type(value) is not int or not 1 <= value <= MAX_MESSAGE_SOURCE_PAGE:
            raise ValueError("message source page size is invalid")

    @staticmethod
    def _decode(row: sqlite3.Row) -> MessageRelevanceSource:
        return MessageRelevanceSource(
            **{
                name: bool(row[name]) if name == "eligible" else row[name]
                for name in MessageRelevanceSource.__dataclass_fields__
            }
        )
