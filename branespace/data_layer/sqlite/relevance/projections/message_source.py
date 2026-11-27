"""Canonical immutable message metadata and its bounded, contiguous change feed."""

from __future__ import annotations

import sqlite3

from branespace.data_layer.common.transactions.query_parts.message_sources import (
    decode_message_source_facts,
    message_source_statement,
    read_message_source_facts,
)
from branespace.kernel.domain.relevance.message_source import (
    MAX_MESSAGE_SOURCE_PAGE,
    MessageRelevanceChange,
    MessageRelevanceSource,
)
from branespace.kernel.domain.relevance.message_source import (
    MESSAGE_SOURCE_AUTHORITY_ID as MESSAGE_SOURCE_AUTHORITY_ID,
)
from branespace.kernel.domain.relevance.message_source import (
    MESSAGE_SOURCE_CORPUS_ID as MESSAGE_SOURCE_CORPUS_ID,
)
from branespace.kernel.domain.relevance.message_source import (
    MESSAGE_SOURCE_PLUGIN_ID as MESSAGE_SOURCE_PLUGIN_ID,
)


class SQLiteMessageRelevanceSource:
    def __init__(self, connection: sqlite3.Connection, *, transactions=None) -> None:
        self._connection = connection
        self._transactions = transactions

    def current_revision(self) -> tuple[int, int]:
        facts = read_message_source_facts(self)
        return facts.corpus_revision, facts.source_event_sequence

    def count(self) -> int:
        return read_message_source_facts(self).eligible_count

    def _read_facts(self):
        return decode_message_source_facts(
            self._connection.execute(message_source_statement("sqlite")).fetchone()
        )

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

    def get_many(self, message_ids: tuple[str, ...]) -> tuple[MessageRelevanceSource | None, ...]:
        """Read an exact bounded set without changing its order or absent slots."""
        if (
            type(message_ids) is not tuple
            or len(message_ids) > MAX_MESSAGE_SOURCE_PAGE
            or any(type(value) is not str or not value for value in message_ids)
        ):
            raise ValueError("message source selectors are invalid")
        if not message_ids:
            return ()
        selected = tuple(dict.fromkeys(message_ids))
        markers = ",".join("?" for _ in selected)
        rows = self._connection.execute(
            "SELECT * FROM conversation_relevance_messages WHERE message_id IN (" + markers + ")",
            selected,
        ).fetchall()
        found = {}
        for row in rows:
            value = self._decode(row)
            if value.message_id not in selected or value.message_id in found:
                raise ValueError("message source rows differ from exact selectors")
            found[value.message_id] = value
        return tuple(found.get(identity) for identity in message_ids)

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
