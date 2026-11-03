"""Detached, bounded facts for one private record page, never read authority."""

from collections.abc import Mapping
from dataclasses import dataclass, fields, is_dataclass

from branespace.kernel.domain.domain_records.projections import DomainRecordCurrentRow
from branespace.kernel.domain.domain_records.storage import (
    RecordFieldsIntegrityError,
    RecordSchemaRequest,
    RecordVersion,
    RecordVersionKey,
)
from branespace.kernel.domain.extensions.domain_records import (
    domain_record_declaration_digest,
    validate_domain_record_uuid,
)
from branespace.kernel.domain.governance.identity import PrincipalScope, ResourceOwnership
from branespace.kernel.domain.substrate.branes import Brane, Relation
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.json_values import FrozenJsonArray, freeze_json_like

MAX_RECORD_PAGE_ROWS = 51
MAX_RECORD_PAGE_FACTS = 131_072
MAX_RECORD_PAGE_EVIDENCE_BYTES = 16 * 1024 * 1024


class RecordEvidenceBudgetExceeded(RecordFieldsIntegrityError):
    """Retry a smaller acquisition in the same owner; never a corruption signal."""


@dataclass(frozen=True, slots=True)
class RecordPageRequest:
    schema: RecordSchemaRequest
    record_type_id: str
    declaration_digest: str
    limit: int
    after_changed_event_sequence: int | None = None
    after_record_id: str | None = None

    def __post_init__(self):
        if type(self.schema) is not RecordSchemaRequest:
            raise RecordFieldsIntegrityError("Record page requires an exact schema request.")
        matches = tuple(
            d for d in self.schema.declarations if d.record_type_id == self.record_type_id
        )
        if len(matches) != 1 or self.declaration_digest != domain_record_declaration_digest(
            self.schema.plugin_id, matches[0]
        ):
            raise RecordFieldsIntegrityError("Record page declaration differs.")
        if type(self.limit) is not int or not 1 <= self.limit <= MAX_RECORD_PAGE_ROWS:
            raise RecordFieldsIntegrityError("Record page row bound is invalid.")
        if (self.after_changed_event_sequence is None) != (self.after_record_id is None):
            raise RecordFieldsIntegrityError("Record page cursor is incomplete.")
        if self.after_record_id is not None:
            validate_domain_record_uuid("after_record_id", self.after_record_id)
            if type(self.after_changed_event_sequence) is not int or not (
                1 <= self.after_changed_event_sequence < 2**63
            ):
                raise RecordFieldsIntegrityError("Record page cursor sequence is invalid.")

    @property
    def declaration(self):
        return next(d for d in self.schema.declarations if d.record_type_id == self.record_type_id)

    def selection(self):
        return dict(
            declaring_plugin_id=self.schema.plugin_id,
            record_type_id=self.record_type_id,
            declaration_digest=self.declaration_digest,
            limit=self.limit,
            after_changed_event_sequence=self.after_changed_event_sequence,
            after_record_id=self.after_record_id,
        )


@dataclass(frozen=True, slots=True)
class RecordSetRequest:
    """Exact same-declaration IDs; missing rows and tombstones remain distinguishable."""

    schema: RecordSchemaRequest
    record_type_id: str
    declaration_digest: str
    record_ids: tuple[str, ...]

    def __post_init__(self):
        # Reuse the exact schema/declaration validation, without page selection semantics.
        RecordPageRequest(self.schema, self.record_type_id, self.declaration_digest, 1)
        if (
            type(self.record_ids) is not tuple
            or not 1 <= len(self.record_ids) <= MAX_RECORD_PAGE_ROWS
            or any(type(value) is not str for value in self.record_ids)
            or len(set(self.record_ids)) != len(self.record_ids)
        ):
            raise RecordFieldsIntegrityError("Record set IDs are invalid.")
        for identity in self.record_ids:
            validate_domain_record_uuid("record_id", identity)

    @property
    def declaration(self):
        return next(d for d in self.schema.declarations if d.record_type_id == self.record_type_id)

    @property
    def selectors(self):
        return tuple(
            (self.schema.plugin_id, self.record_type_id, identity) for identity in self.record_ids
        )


@dataclass(frozen=True, slots=True)
class RecordDocumentEvidence:
    version: RecordVersionKey
    document: Mapping

    def __post_init__(self):
        if type(self.version) is not RecordVersionKey or not isinstance(self.document, Mapping):
            raise RecordFieldsIntegrityError("Record document evidence is invalid.")
        object.__setattr__(self, "document", freeze_json_like(self.document))


@dataclass(frozen=True, slots=True)
class RecordHistoricalVersion:
    record_type_id: str
    version: RecordVersion

    def __post_init__(self):
        if type(self.record_type_id) is not str or type(self.version) is not RecordVersion:
            raise RecordFieldsIntegrityError("Historical record evidence is invalid.")


@dataclass(frozen=True, slots=True)
class RecordPageEvidence:
    request: RecordPageRequest
    principal: PrincipalScope
    rows: tuple[DomainRecordCurrentRow, ...]
    corpus_revision: int
    latest_event_sequence: int
    documents: tuple[RecordDocumentEvidence, ...]
    branes: tuple[Brane, ...]
    events: tuple[Event, ...]
    relations: tuple[Relation, ...]
    ownerships: tuple[ResourceOwnership, ...]
    historical_versions: tuple[RecordHistoricalVersion, ...]

    def __post_init__(self):
        expected_request = (
            RecordPageRequest if type(self) is RecordPageEvidence else RecordSetRequest
        )
        if (
            type(self) not in (RecordPageEvidence, RecordSetEvidence)
            or type(self.request) is not expected_request
            or type(self.principal) is not PrincipalScope
        ):
            raise RecordFieldsIntegrityError("Record page custody facts are invalid.")
        for name, kind in (
            ("rows", DomainRecordCurrentRow),
            ("documents", RecordDocumentEvidence),
            ("branes", Brane),
            ("events", Event),
            ("relations", Relation),
            ("ownerships", ResourceOwnership),
            ("historical_versions", RecordHistoricalVersion),
        ):
            values = getattr(self, name)
            if type(values) is not tuple or any(type(v) is not kind for v in values):
                raise RecordFieldsIntegrityError("Record page contains invalid typed facts.")
        limit = (
            self.request.limit
            if type(self.request) is RecordPageRequest
            else len(self.request.record_ids)
        )
        if len(self.rows) > limit or len(self.documents) != len(self.rows):
            raise RecordFieldsIntegrityError("Record page is incomplete or exceeds its row bound.")
        if any(
            type(v) is not int or not 0 <= v < 2**63
            for v in (
                self.corpus_revision,
                self.latest_event_sequence,
            )
        ):
            raise RecordFieldsIntegrityError("Record page revision is invalid.")
        count, size = evidence_cost(self)
        if count > MAX_RECORD_PAGE_FACTS or size > MAX_RECORD_PAGE_EVIDENCE_BYTES:
            raise RecordEvidenceBudgetExceeded("Record evidence acquisition budget exceeded.")


@dataclass(frozen=True, slots=True)
class RecordSetEvidence(RecordPageEvidence):
    request: RecordSetRequest

    def __post_init__(self):
        if type(self.request) is not RecordSetRequest:
            raise RecordFieldsIntegrityError("Record set request is invalid.")
        RecordPageEvidence.__post_init__(self)
        by_id = {row.record_id: row for row in self.rows}
        if (
            len(by_id) != len(self.rows)
            or tuple(by_id) != tuple(value for value in self.request.record_ids if value in by_id)
            or any(
                (row.declaring_plugin_id, row.record_type_id, row.declaration_digest)
                != (
                    self.request.schema.plugin_id,
                    self.request.record_type_id,
                    self.request.declaration_digest,
                )
                for row in self.rows
            )
        ):
            raise RecordFieldsIntegrityError("Record set rows differ from their exact selectors.")

    @property
    def missing_record_ids(self):
        present = {row.record_id for row in self.rows}
        return tuple(value for value in self.request.record_ids if value not in present)


def evidence_cost(value):
    """Conservative content/count bound without serializing a second whole page."""
    if value is None:
        return 1, 4
    if type(value) in (str, bytes):
        return 1, len(value.encode("utf-8") if type(value) is str else value) + 8
    if type(value) in (int, float, bool):
        return 1, 24
    if is_dataclass(value) and not isinstance(value, type):
        children = (getattr(value, field.name) for field in fields(value))
    elif isinstance(value, Mapping):
        children = (item for pair in value.items() for item in pair)
    elif type(value) in (tuple, list, FrozenJsonArray):
        children = iter(value)
    else:
        # Domain string enums retain their string representation.
        from enum import Enum

        if isinstance(value, Enum):
            return evidence_cost(value.value)
        raise RecordFieldsIntegrityError("Record page contains an unsupported fact value.")
    count, size = 1, 64
    for child in children:
        nested_count, nested_size = evidence_cost(child)
        count += nested_count
        size += nested_size
        if count > MAX_RECORD_PAGE_FACTS or size > MAX_RECORD_PAGE_EVIDENCE_BYTES:
            raise RecordEvidenceBudgetExceeded("Record evidence acquisition budget exceeded.")
    return count, size
