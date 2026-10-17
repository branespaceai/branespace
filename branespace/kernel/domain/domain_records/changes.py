"""Bounded canonical record mutation coordinates, independent of persistence engine."""

from dataclasses import dataclass

from branespace.kernel.domain.substrate.events import Event

CORE_LOCAL_DOMAIN_RECORD_SOURCE_AUTHORITY_ID = "kernel.domain_records/core_local"
DOMAIN_RECORD_EVENT_SOURCE = "kernel.domain_records"
MAX_RELEVANCE_DOMAIN_RECORD_CHANGES = 256


class DomainRecordRelevanceChangeFeedUnavailable(RuntimeError):
    """The canonical record ledger and its corpus watermark disagree."""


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
