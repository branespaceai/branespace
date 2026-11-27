"""Closed message-source facts, acquired together inside the owning snapshot.

This is an adapter implementation detail. The count is a database-maintained
projection; the canonical change-feed head remains independently authoritative.
"""

from dataclasses import dataclass

from branespace.data_layer.common.transactions.phase import read_observed_record
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


@dataclass(frozen=True, slots=True)
class MessageSourceFacts:
    corpus_revision: int
    source_event_sequence: int
    eligible_count: int
    projection_revision: int


def message_source_statement(dialect: str) -> str:
    if dialect not in {"sqlite", "postgresql", "mysql", "oracle", "sqlserver"}:
        raise ValueError("Unknown message source dialect.")
    head = "SELECT " + ("TOP (1) " if dialect == "sqlserver" else "")
    head += "corpus_revision,source_event_sequence FROM conversation_relevance_changes ORDER BY corpus_revision DESC"
    if dialect in {"sqlite", "postgresql", "mysql"}:
        head += " LIMIT 1"
    elif dialect == "oracle":
        head += " FETCH FIRST 1 ROWS ONLY"
    return (
        "SELECT COALESCE(c.corpus_revision,0) AS corpus_revision,"
        "COALESCE(c.source_event_sequence,0) AS source_event_sequence,"
        "s.eligible_count,s.projection_revision FROM conversation_relevance_state s "
        "LEFT JOIN (" + head + ") c ON 1=1 WHERE s.singleton=1"
    )


def decode_message_source_facts(row) -> MessageSourceFacts:
    try:
        values = tuple(row[name] for name in MessageSourceFacts.__dataclass_fields__)
    except TypeError, KeyError, IndexError:
        raise CoreStorageUnavailable("Message source state is unavailable.") from None
    if any(type(value) is not int or not 0 <= value <= 9223372036854775807 for value in values):
        raise CoreStorageUnavailable("Message source state is invalid.")
    return MessageSourceFacts(*values)


def read_message_source_facts(source) -> MessageSourceFacts:
    return read_observed_record(
        source,
        participant="relevance_messages",
        key="message_source_facts",
        read=source._read_facts,
    )
