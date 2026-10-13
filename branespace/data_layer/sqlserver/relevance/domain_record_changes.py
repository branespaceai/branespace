"""Native bounded canonical record mutation feed by corpus revision."""

from branespace.data_layer.sqlserver.database.statements import numbered_bindings as native_bindings
from branespace.data_layer.sqlserver.database.statements import row as native_row
from branespace.data_layer.sqlserver.database.statements import rows as native_rows
from branespace.data_layer.sqlserver.substrate.events import _event as event_from_row
from branespace.kernel.domain.domain_records.changes import (
    DOMAIN_RECORD_EVENT_SOURCE,
    MAX_RELEVANCE_DOMAIN_RECORD_CHANGES,
    DomainRecordRelevanceChange,
    DomainRecordRelevanceChangeFeedUnavailable,
)


class SQLServerDomainRecordRelevanceChangeStore:
    """Bounded reader over append-only domain-record source events."""

    def __init__(self, connection) -> None:
        self._connection = connection

    def current_revision(self) -> tuple[int, int]:
        row = native_row(
            self._connection,
            (
                " SELECT revision, latest_event_sequence FROM plugin_domain_record_corpus_revision WHERE "
                "singleton = 1 "
            ),
        )
        if row is None:
            raise _unavailable()
        revision = int(row["revision"])
        latest_sequence = int(row["latest_event_sequence"])
        if (revision == 0) != (latest_sequence == 0):
            raise _unavailable()
        if revision:
            source_head = native_row(
                self._connection,
                " SELECT source_event_sequence FROM plugin_domain_record_corpus_events WHERE corpus_revision = %(1)s ",
                native_bindings((revision,)),
            )
            if source_head is None or int(source_head["source_event_sequence"]) != latest_sequence:
                raise _unavailable()
        elif (
            native_row(
                self._connection,
                "SELECT TOP (1) 1 FROM plugin_domain_record_corpus_events ",
            )
            is not None
        ):
            raise _unavailable()
        return (revision, latest_sequence)

    def list_changes(
        self, *, after_revision: int, through_revision: int, limit: int
    ) -> tuple[DomainRecordRelevanceChange, ...]:
        if (
            type(after_revision) is not int
            or after_revision < 0
            or type(through_revision) is not int
            or (through_revision < after_revision)
            or (type(limit) is not int)
            or (not 1 <= limit <= MAX_RELEVANCE_DOMAIN_RECORD_CHANGES)
        ):
            raise _unavailable()
        head, _ = self.current_revision()
        if through_revision > head:
            raise _unavailable()
        count = min(limit, through_revision - after_revision)
        if count == 0:
            return ()
        rows = native_rows(
            self._connection,
            (
                " SELECT mapping.corpus_revision, event.sequence, event.id, event.event_type, "
                "event.actor_id, event.source, event.payload_json, event.created_at FROM "
                "plugin_domain_record_corpus_events mapping JOIN events event ON "
                "event.sequence = mapping.source_event_sequence WHERE mapping.corpus_revision "
                "> %(1)s AND mapping.corpus_revision <= %(2)s ORDER BY mapping.corpus_revision "
                "OFFSET 0 ROWS FETCH NEXT %(3)s ROWS ONLY "
            ),
            native_bindings((after_revision, through_revision, count)),
        )
        if len(rows) != count:
            raise _unavailable()
        try:
            changes = tuple(
                DomainRecordRelevanceChange(
                    corpus_revision=int(row["corpus_revision"]), event=event_from_row(row)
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
    "SQLServerDomainRecordRelevanceChangeStore",
)
