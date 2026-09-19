"""Read the canonical Core-local domain-record mutation feed by corpus revision."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from branespace.data_layer.sqlite.substrate.events.store import event_from_row
from branespace.kernel.domain.substrate.events import Event

DOMAIN_RECORD_EVENT_SOURCE = "kernel.domain_records"
MAX_RELEVANCE_DOMAIN_RECORD_CHANGES = 256


class DomainRecordRelevanceChangeFeedUnavailable(RuntimeError):
    """Raised when the canonical event ledger and corpus watermark disagree."""


@dataclass(frozen=True, slots=True)
class DomainRecordRelevanceChange:
    corpus_revision: int
    event: Event

    def __post_init__(self) -> None:
        if (
            type(self.corpus_revision) is not int
            or self.corpus_revision < 1
            or type(self.event) is not Event
            or self.event.source != DOMAIN_RECORD_EVENT_SOURCE
        ):
            raise DomainRecordRelevanceChangeFeedUnavailable(
                "domain-record relevance change feed unavailable."
            )


class SQLiteDomainRecordRelevanceChangeStore:
    """Bounded reader over append-only domain-record source events."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        if not isinstance(connection, sqlite3.Connection):
            raise TypeError("connection must be a SQLite connection.")
        self._connection = connection

    def current_revision(self) -> tuple[int, int]:
        row = self._connection.execute(
            """
            SELECT revision, latest_event_sequence
            FROM plugin_domain_record_corpus_revision
            WHERE singleton = 1
            """
        ).fetchone()
        if row is None:
            raise _unavailable()
        revision = int(row["revision"])
        latest_sequence = int(row["latest_event_sequence"])
        if (revision == 0) != (latest_sequence == 0):
            raise _unavailable()
        if revision:
            source_head = self._connection.execute(
                """
                SELECT source_event_sequence
                FROM plugin_domain_record_corpus_events
                WHERE corpus_revision = ?
                """,
                (revision,),
            ).fetchone()
            if source_head is None or int(source_head["source_event_sequence"]) != latest_sequence:
                raise _unavailable()
        elif (
            self._connection.execute(
                "SELECT 1 FROM plugin_domain_record_corpus_events LIMIT 1"
            ).fetchone()
            is not None
        ):
            raise _unavailable()
        return revision, latest_sequence

    def list_changes(
        self,
        *,
        after_revision: int,
        through_revision: int,
        limit: int,
    ) -> tuple[DomainRecordRelevanceChange, ...]:
        if (
            type(after_revision) is not int
            or after_revision < 0
            or type(through_revision) is not int
            or through_revision < after_revision
            or type(limit) is not int
            or not 1 <= limit <= MAX_RELEVANCE_DOMAIN_RECORD_CHANGES
        ):
            raise _unavailable()
        head, _ = self.current_revision()
        if through_revision > head:
            raise _unavailable()
        count = min(limit, through_revision - after_revision)
        if count == 0:
            return ()
        rows = self._connection.execute(
            """
            SELECT
                mapping.corpus_revision,
                event.sequence,
                event.id,
                event.event_type,
                event.actor_id,
                event.source,
                event.payload_json,
                event.created_at
            FROM plugin_domain_record_corpus_events AS mapping
            JOIN events AS event
              ON event.sequence = mapping.source_event_sequence
            WHERE mapping.corpus_revision > ?
              AND mapping.corpus_revision <= ?
            ORDER BY mapping.corpus_revision
            LIMIT ?
            """,
            (after_revision, through_revision, count),
        ).fetchall()
        if len(rows) != count:
            raise _unavailable()
        try:
            changes = tuple(
                DomainRecordRelevanceChange(
                    corpus_revision=int(row["corpus_revision"]),
                    event=event_from_row(row),
                )
                for row in rows
            )
        except Exception:
            raise _unavailable() from None
        expected = tuple(range(after_revision + 1, after_revision + count + 1))
        if tuple(item.corpus_revision for item in changes) != expected:
            raise _unavailable()
        return changes


def _unavailable() -> DomainRecordRelevanceChangeFeedUnavailable:
    return DomainRecordRelevanceChangeFeedUnavailable(
        "domain-record relevance change feed unavailable."
    )


__all__ = (
    "DOMAIN_RECORD_EVENT_SOURCE",
    "MAX_RELEVANCE_DOMAIN_RECORD_CHANGES",
    "DomainRecordRelevanceChange",
    "DomainRecordRelevanceChangeFeedUnavailable",
    "SQLiteDomainRecordRelevanceChangeStore",
)
