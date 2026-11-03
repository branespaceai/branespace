from __future__ import annotations

import base64
import json
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from branespace.app.services.extensions.domain_records.authority import (
    core_local_record_storage_scope,
    read_record_fields,
    require_expected_local_domain_record_authority,
)
from branespace.app.services.extensions.domain_records.catalog import (
    ActivatedDomainRecordType,
    list_activated_domain_record_types,
    resolve_activated_domain_record_type,
)
from branespace.app.services.extensions.domain_records.dtos import (
    DomainRecordDisplayResult,
    DomainRecordPageResult,
    DomainRecordReadResult,
    DomainRecordRelevanceSource,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.domain_records.pages import RecordPageRequest
from branespace.kernel.domain.domain_records.projections import (
    DomainRecordCurrentRow,
    DomainRecordLifecycleState,
)
from branespace.kernel.domain.domain_records.storage import RecordFieldsIntegrityError
from branespace.kernel.domain.extensions.domain_records import (
    DomainRecordReferenceDeclaration,
    DomainRecordTypeDeclaration,
    DomainRecordValidationError,
    project_domain_record_text,
    validate_domain_record_action_id,
    validate_domain_record_uuid,
)
from branespace.kernel.domain.substrate.branes import (
    BraneValidationError,
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.objects import (
    ObjectId,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.branes import BraneReadError, BraneStore
from branespace.kernel.ports.substrate.events import EventReadError
from branespace.kernel.ports.substrate.relations import RelationReadError, RelationStore
from branespace.kernel.services.extensions.records.references import require_historical_relations

MAX_DOMAIN_RECORD_PAGE_ITEMS = 50
MAX_DOMAIN_RECORD_CURSOR_BYTES = 1_024


class DomainRecordQueryRejected(ValueError):
    pass


class DomainRecordQueryUnavailable(RuntimeError):
    pass


def list_domain_record_types(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    storage=None,
) -> tuple[ActivatedDomainRecordType, ...]:
    with (
        core_local_record_storage_scope(app_home, storage) as storage,
        storage.snapshot() as session,
    ):
        return list_activated_domain_record_types(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            storage_session=session,
        )


def read_domain_record(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    declaring_plugin_id: str,
    record_type_id: str,
    declaration_digest: str,
    record_id: str,
    expected_authority: Mapping[str, Any] | None = None,
    storage=None,
) -> DomainRecordReadResult | None:
    source_roots = tuple(plugin_source_roots)
    with (
        core_local_record_storage_scope(app_home, storage) as storage,
        storage.snapshot() as session,
    ):
        activated = resolve_activated_domain_record_type(
            storage_session=session,
            app_home=app_home,
            plugin_source_roots=source_roots,
            declaring_plugin_id=declaring_plugin_id,
            record_type_id=record_type_id,
            declaration_digest=declaration_digest,
        )
        require_expected_local_domain_record_authority(
            storage_session=session,
            app_home=app_home,
            plugin_source_roots=source_roots,
            declaring_plugin_id=declaring_plugin_id,
            expected_authority=expected_authority,
        )
        reference_target_types = _reference_target_brane_types(
            storage_session=session,
            app_home=app_home,
            plugin_source_roots=source_roots,
            activated=activated,
        )
        validate_domain_record_uuid("record_id", record_id)
        exact_document: Mapping[str, Any] | None = None
        store = session.domain_records
        row = store.get(
            declaring_plugin_id=declaring_plugin_id,
            record_type_id=record_type_id,
            record_id=record_id,
        )
        corpus_revision, _ = store.corpus_revision()
        if row is not None:
            _require_row_matches_declaration(row, activated)
            exact_document = _read_exact_document(
                session,
                row=row,
                activated=activated,
            )
            _require_graph_matches_declaration(
                session,
                principal=storage.principal,
                row=row,
                activated=activated,
                document=exact_document,
                reference_target_types=reference_target_types,
            )
    if row is None:
        return None
    if exact_document is None:
        raise DomainRecordQueryUnavailable(
            "The domain-record content could not be proven current and valid."
        )
    document = exact_document if row.lifecycle_state is DomainRecordLifecycleState.ACTIVE else None
    return DomainRecordReadResult(
        record=_display_result(row),
        version_brane_id=row.current_version_brane_id,
        document=document,
        corpus_revision=corpus_revision,
    )


def read_domain_record_relevance_source(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    declaring_plugin_id: str,
    record_type_id: str,
    declaration_digest: str,
    record_id: str,
    storage=None,
) -> DomainRecordRelevanceSource | None:
    """Read the exact current canonical version for projection maintenance.

    This is deliberately separate from ``read_domain_record`` because
    projection maintenance needs one flat DTO containing the exact durable
    version plus its materialization and event-currentness inputs.
    """

    source_roots = tuple(plugin_source_roots)
    with (
        core_local_record_storage_scope(app_home, storage) as storage,
        storage.snapshot() as session,
    ):
        activated = resolve_activated_domain_record_type(
            storage_session=session,
            app_home=app_home,
            plugin_source_roots=source_roots,
            declaring_plugin_id=declaring_plugin_id,
            record_type_id=record_type_id,
            declaration_digest=declaration_digest,
        )
        require_expected_local_domain_record_authority(
            app_home=app_home,
            plugin_source_roots=source_roots,
            declaring_plugin_id=declaring_plugin_id,
            expected_authority=None,
            storage_session=session,
        )
        reference_target_types = _reference_target_brane_types(
            storage_session=session,
            app_home=app_home,
            plugin_source_roots=source_roots,
            activated=activated,
        )
        validate_domain_record_uuid("record_id", record_id)
        exact_document: Mapping[str, Any] | None = None
        store = session.domain_records
        row = store.get(
            declaring_plugin_id=declaring_plugin_id,
            record_type_id=record_type_id,
            record_id=record_id,
        )
        corpus_revision, _ = store.corpus_revision()
        if row is not None:
            _require_row_matches_declaration(row, activated)
            exact_document = _read_exact_document(
                session,
                row=row,
                activated=activated,
            )
            _require_graph_matches_declaration(
                session,
                principal=storage.principal,
                row=row,
                activated=activated,
                document=exact_document,
                reference_target_types=reference_target_types,
            )
    if row is None:
        return None
    if exact_document is None:
        raise DomainRecordQueryUnavailable(
            "The domain-record content could not be proven current and valid."
        )
    document = exact_document if row.lifecycle_state is DomainRecordLifecycleState.ACTIVE else None
    return DomainRecordRelevanceSource(
        declaring_plugin_id=row.declaring_plugin_id,
        record_type_id=row.record_type_id,
        declaration_digest=row.declaration_digest,
        record_id=row.record_id,
        revision=row.revision,
        current_version_brane_id=row.current_version_brane_id,
        lifecycle_state=row.lifecycle_state.value,
        document=document,
        corpus_revision=corpus_revision,
        changed_event_sequence=row.changed_event_sequence,
    )


def query_domain_records(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    declaring_plugin_id: str,
    record_type_id: str,
    declaration_digest: str,
    limit: int,
    cursor: str | None,
    expected_authority: Mapping[str, Any] | None = None,
    storage=None,
) -> DomainRecordPageResult:
    if type(limit) is not int or not 1 <= limit <= MAX_DOMAIN_RECORD_PAGE_ITEMS:
        raise DomainRecordQueryRejected("limit must be between one and fifty.")
    source_roots = tuple(plugin_source_roots)
    with (
        core_local_record_storage_scope(app_home, storage) as storage,
        storage.snapshot() as session,
    ):
        activated = resolve_activated_domain_record_type(
            storage_session=session,
            app_home=app_home,
            plugin_source_roots=source_roots,
            declaring_plugin_id=declaring_plugin_id,
            record_type_id=record_type_id,
            declaration_digest=declaration_digest,
        )
        require_expected_local_domain_record_authority(
            storage_session=session,
            app_home=app_home,
            plugin_source_roots=source_roots,
            declaring_plugin_id=declaring_plugin_id,
            expected_authority=expected_authority,
        )
        reference_target_types = _reference_target_brane_types(
            storage_session=session,
            app_home=app_home,
            plugin_source_roots=source_roots,
            activated=activated,
        )
        after_sequence, after_record_id = _decode_cursor(
            cursor,
            declaring_plugin_id=declaring_plugin_id,
            record_type_id=record_type_id,
            declaration_digest=declaration_digest,
        )
        store = session.domain_records
        request = RecordPageRequest(
            activated.schema_request,
            record_type_id,
            declaration_digest,
            limit + 1,
            after_changed_event_sequence=after_sequence,
            after_record_id=after_record_id,
        )
        try:
            evidence = store.read_page_evidence(request)
            _validate_record_evidence(
                evidence,
                principal=storage.principal,
                activated=activated,
                reference_target_types=reference_target_types,
            )
        except RecordFieldsIntegrityError as exc:
            raise DomainRecordQueryUnavailable("The complete record page is unavailable.") from exc
        if evidence.request != request:
            raise DomainRecordQueryUnavailable("The record page acquisition selector differs.")
        rows, corpus_revision = evidence.rows, evidence.corpus_revision
    visible = rows[:limit]
    next_cursor = None
    if len(rows) > limit:
        last = visible[-1]
        next_cursor = _encode_cursor(
            declaring_plugin_id=declaring_plugin_id,
            record_type_id=record_type_id,
            declaration_digest=declaration_digest,
            changed_event_sequence=last.changed_event_sequence,
            record_id=last.record_id,
        )
    return DomainRecordPageResult(
        declaring_plugin_id=declaring_plugin_id,
        record_type_id=record_type_id,
        declaration_digest=declaration_digest,
        corpus_revision=corpus_revision,
        records=tuple(_display_result(row) for row in visible),
        next_cursor=next_cursor,
    )


def _display_result(row: DomainRecordCurrentRow) -> DomainRecordDisplayResult:
    return DomainRecordDisplayResult(
        declaring_plugin_id=row.declaring_plugin_id,
        record_type_id=row.record_type_id,
        declaration_digest=row.declaration_digest,
        record_id=row.record_id,
        revision=row.revision,
        lifecycle_state=row.lifecycle_state.value,
        label=row.label,
        summary=row.summary,
        created_event_sequence=row.created_event_sequence,
        created_at=row.created_event_at,
        changed_event_sequence=row.changed_event_sequence,
        changed_at=row.changed_event_at,
    )


def _require_row_matches_declaration(
    row: DomainRecordCurrentRow,
    activated: ActivatedDomainRecordType,
) -> None:
    declaration = activated.declaration
    if (
        row.declaring_plugin_id != activated.declaring_plugin_id
        or row.record_type_id != declaration.record_type_id
        or row.declaration_digest != activated.declaration_digest
        or row.stable_brane_type != declaration.stable_brane_type
        or row.version_brane_type != declaration.version_brane_type
    ):
        raise DomainRecordQueryUnavailable(
            "The domain-record projection does not match its activated declaration."
        )


def _require_graph_matches_declaration(
    session,
    *,
    row: DomainRecordCurrentRow,
    activated: ActivatedDomainRecordType,
    document: Mapping[str, Any],
    reference_target_types: Mapping[str, str],
    principal,
) -> None:
    declaration = activated.declaration
    try:
        branes = session.branes
        stable = branes.get_brane(row.record_id)
        version = branes.get_brane(row.current_version_brane_id)
        relations = session.relations
        version_relation = relations.find_relation_by_type_and_participants(
            relation_type=declaration.has_version_relation_type,
            participants=(
                RelationParticipant(
                    role="record",
                    target_type=RelationTargetType.BRANE,
                    target_id=row.record_id,
                    position=1,
                ),
                RelationParticipant(
                    role="version",
                    target_type=RelationTargetType.BRANE,
                    target_id=row.current_version_brane_id,
                    position=2,
                ),
            ),
        )
        content_relation = relations.find_relation_by_type_and_participants(
            relation_type=declaration.version_content_relation_type,
            participants=(
                RelationParticipant(
                    role="version",
                    target_type=RelationTargetType.BRANE,
                    target_id=row.current_version_brane_id,
                    position=1,
                ),
                RelationParticipant(
                    role="content",
                    target_type=RelationTargetType.OBJECT,
                    target_id=row.content_object_id,
                    position=2,
                ),
            ),
        )
        events = session.events
        created_event = events.get_event(row.created_event_id)
        changed_event = events.get_event(row.changed_event_id)
    except (
        BraneValidationError,
        ValueError,
        BraneReadError,
        RelationReadError,
        EventReadError,
    ) as exc:
        raise DomainRecordQueryUnavailable(
            "The domain-record graph cannot be proven current and valid."
        ) from exc
    if (
        stable is None
        or stable.brane_type != declaration.stable_brane_type
        or version is None
        or version.brane_type != declaration.version_brane_type
        or version_relation is None
        or content_relation is None
        or created_event is None
        or changed_event is None
    ):
        raise DomainRecordQueryUnavailable(
            "The domain-record graph does not match its activated declaration."
        )
    created_version_id, created_content_object_id = _require_lifecycle_event(
        created_event,
        expected_event_type=declaration.created_event_type,
        expected_event_sequence=row.created_event_sequence,
        expected_event_at=row.created_event_at,
        expected_revision=1,
        row=row,
        activated=activated,
    )
    expected_changed_event_type = (
        declaration.tombstoned_event_type
        if row.lifecycle_state is DomainRecordLifecycleState.TOMBSTONED
        else (
            declaration.created_event_type if row.revision == 1 else declaration.replaced_event_type
        )
    )
    changed_version_id, changed_content_object_id = _require_lifecycle_event(
        changed_event,
        expected_event_type=expected_changed_event_type,
        expected_event_sequence=row.changed_event_sequence,
        expected_event_at=row.changed_event_at,
        expected_revision=row.revision,
        row=row,
        activated=activated,
    )
    if (
        changed_version_id != row.current_version_brane_id
        or changed_content_object_id != row.content_object_id
    ):
        raise DomainRecordQueryUnavailable(
            "The domain-record changed fact does not match its current projection."
        )
    if (
        created_version_id == row.current_version_brane_id
        and created_content_object_id != row.content_object_id
    ):
        raise DomainRecordQueryUnavailable(
            "The domain-record created fact does not match its version graph."
        )
    _require_version_graph(
        branes=branes,
        relations=relations,
        declaration=declaration,
        record_id=row.record_id,
        version_id=created_version_id,
        content_object_id=created_content_object_id,
    )
    try:
        require_historical_relations(
            session,
            activated.schema_request,
            declaration,
            row.current_version_brane_id,
            document,
        )
    except (RecordFieldsIntegrityError, ValueError) as exc:
        raise DomainRecordQueryUnavailable(
            "The historical reference graph is unavailable."
        ) from exc
    _require_reference_graph(
        branes=branes,
        relations=relations,
        ownership=session.ownership,
        principal=principal,
        declaration=declaration,
        version_id=row.current_version_brane_id,
        document=document,
        reference_target_types=reference_target_types,
    )


def _require_reference_graph(
    *,
    branes: BraneStore,
    relations: RelationStore,
    ownership,
    declaration: DomainRecordTypeDeclaration,
    version_id: str,
    document: Mapping[str, Any],
    reference_target_types: Mapping[str, str],
    principal,
) -> None:
    try:
        for reference in declaration.record_references:
            if type(reference) is not DomainRecordReferenceDeclaration:
                continue
            target_id = document.get(reference.field)
            if target_id is None:
                continue
            if ownership.get_owned(str(target_id), principal) is None:
                raise DomainRecordQueryUnavailable("The private reference is unavailable.")
            target = branes.get_brane(str(target_id))
            expected_brane_type = reference_target_types.get(reference.field)
            relation = relations.find_relation_by_type_and_participants(
                relation_type=reference.relation_type,
                participants=(
                    RelationParticipant(
                        role="version",
                        target_type=RelationTargetType.BRANE,
                        target_id=version_id,
                        position=1,
                    ),
                    RelationParticipant(
                        role="target_record",
                        target_type=RelationTargetType.BRANE,
                        target_id=str(target_id),
                        position=2,
                    ),
                ),
            )
            if (
                target is None
                or expected_brane_type is None
                or target.brane_type != expected_brane_type
                or relation is None
            ):
                raise DomainRecordQueryUnavailable(
                    "The domain-record reference graph does not match canonical content."
                )
    except (
        BraneValidationError,
        ValueError,
        BraneReadError,
        RelationReadError,
        EventReadError,
    ) as exc:
        raise DomainRecordQueryUnavailable(
            "The domain-record reference graph cannot be proven current and valid."
        ) from exc


def _reference_target_brane_types(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    activated: ActivatedDomainRecordType,
    storage_session=None,
) -> Mapping[str, str]:
    if not activated.declaration.record_references:
        return {}
    active = list_activated_domain_record_types(
        storage_session=storage_session,
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
    )
    by_type = {(item.declaring_plugin_id, item.declaration.record_type_id): item for item in active}
    return _reference_target_brane_types_from_catalog(
        activated=activated,
        active_by_key=by_type,
    )


def _reference_target_brane_types_from_catalog(
    *,
    activated: ActivatedDomainRecordType,
    active_by_key: Mapping[tuple[str, str], ActivatedDomainRecordType],
) -> Mapping[str, str]:
    target_types: dict[str, str] = {}
    for reference in activated.declaration.record_references:
        if type(reference) is not DomainRecordReferenceDeclaration:
            continue
        target = active_by_key.get((activated.declaring_plugin_id, reference.target_record_type_id))
        if target is None:
            raise DomainRecordQueryUnavailable(
                "The domain-record reference declaration is unavailable."
            )
        target_types[reference.field] = target.declaration.stable_brane_type
    return target_types


def _require_lifecycle_event(
    event: Event,
    *,
    expected_event_type: str,
    expected_event_sequence: int,
    expected_event_at: str,
    expected_revision: int,
    row: DomainRecordCurrentRow,
    activated: ActivatedDomainRecordType,
) -> tuple[str, str]:
    try:
        event_type = event.event_type
        sequence = event.sequence
        created_at = event.created_at
        payload = event.payload
        if not isinstance(payload, Mapping):
            raise TypeError
        if set(payload) != {
            "schema_version",
            "declaring_plugin_id",
            "record_type_id",
            "declaration_digest",
            "action_id",
            "record_id",
            "revision",
            "version_brane_id",
            "content_object_id",
        }:
            raise ValueError
        validate_domain_record_action_id(payload["action_id"])
        version_id = validate_domain_record_uuid(
            "event version_brane_id",
            payload["version_brane_id"],
        )
        content_object_id = ObjectId(payload["content_object_id"]).value
    except (AttributeError, DomainRecordValidationError, TypeError, ValueError) as exc:
        raise DomainRecordQueryUnavailable("The domain-record lifecycle fact is invalid.") from exc
    if (
        event_type != expected_event_type
        or sequence != expected_event_sequence
        or created_at != expected_event_at
        or payload["schema_version"] != 1
        or payload["declaring_plugin_id"] != activated.declaring_plugin_id
        or payload["record_type_id"] != activated.declaration.record_type_id
        or payload["declaration_digest"] != activated.declaration_digest
        or payload["record_id"] != row.record_id
        or payload["revision"] != expected_revision
    ):
        raise DomainRecordQueryUnavailable(
            "The domain-record lifecycle fact does not match its current projection."
        )
    return version_id, content_object_id


def _require_version_graph(
    *,
    branes: BraneStore,
    relations: RelationStore,
    declaration: DomainRecordTypeDeclaration,
    record_id: str,
    version_id: str,
    content_object_id: str,
) -> None:
    try:
        version = branes.get_brane(version_id)
        has_version_relation = relations.find_relation_by_type_and_participants(
            relation_type=declaration.has_version_relation_type,
            participants=(
                RelationParticipant(
                    role="record",
                    target_type=RelationTargetType.BRANE,
                    target_id=record_id,
                    position=1,
                ),
                RelationParticipant(
                    role="version",
                    target_type=RelationTargetType.BRANE,
                    target_id=version_id,
                    position=2,
                ),
            ),
        )
        content_relation = relations.find_relation_by_type_and_participants(
            relation_type=declaration.version_content_relation_type,
            participants=(
                RelationParticipant(
                    role="version",
                    target_type=RelationTargetType.BRANE,
                    target_id=version_id,
                    position=1,
                ),
                RelationParticipant(
                    role="content",
                    target_type=RelationTargetType.OBJECT,
                    target_id=content_object_id,
                    position=2,
                ),
            ),
        )
    except (
        BraneValidationError,
        ValueError,
        BraneReadError,
        RelationReadError,
        EventReadError,
    ) as exc:
        raise DomainRecordQueryUnavailable(
            "The domain-record version graph cannot be proven current and valid."
        ) from exc
    if (
        version is None
        or version.brane_type != declaration.version_brane_type
        or has_version_relation is None
        or content_relation is None
    ):
        raise DomainRecordQueryUnavailable(
            "The domain-record version graph does not match its lifecycle fact."
        )


def _read_exact_document(
    storage_session,
    *,
    row: DomainRecordCurrentRow,
    activated: ActivatedDomainRecordType,
) -> Mapping[str, Any]:
    try:
        document = read_record_fields(storage_session, activated=activated, row=row)
        label, summary, semantic_text = project_domain_record_text(
            activated.declaration,
            document,
        )
    except (
        CoreStorageUnavailable,
        RecordFieldsIntegrityError,
        ValueError,
        DomainRecordValidationError,
    ) as exc:
        raise DomainRecordQueryUnavailable(
            "The domain-record object cannot be proven current and valid."
        ) from exc
    if (label, summary, semantic_text) != (row.label, row.summary, row.semantic_text):
        raise DomainRecordQueryUnavailable(
            "The domain-record projection does not match canonical content."
        )
    if not isinstance(document, Mapping):
        raise DomainRecordQueryUnavailable("The domain-record document is invalid.")
    return document


def _validate_record_evidence(evidence, *, activated, reference_target_types, principal):
    """Pure page/set proof using the exact scalar document and graph validators."""
    from branespace.kernel.domain.domain_records.pages import RecordPageEvidence, RecordSetEvidence
    from branespace.kernel.services.extensions.records.page_facts import RecordPageFacts

    if (
        type(evidence) not in (RecordPageEvidence, RecordSetEvidence)
        or evidence.principal != principal
        or evidence.request.schema != activated.schema_request
        or evidence.request.record_type_id != activated.declaration.record_type_id
        or evidence.request.declaration_digest != activated.declaration_digest
    ):
        raise DomainRecordQueryUnavailable("The record page acquisition selector differs.")
    try:
        facts = RecordPageFacts(evidence)
    except RecordFieldsIntegrityError as exc:
        raise DomainRecordQueryUnavailable(
            "The record page graph evidence is inconsistent."
        ) from exc
    page = type(evidence) is RecordPageEvidence
    seen, previous = set(), None
    for row in evidence.rows:
        order = (-row.changed_event_sequence, row.record_id)
        cursor = evidence.request.after_changed_event_sequence if page else None
        if (
            row.record_id in seen
            or (page and previous is not None and order <= previous)
            or (page and row.lifecycle_state is not DomainRecordLifecycleState.ACTIVE)
            or (cursor is not None and order <= (-cursor, evidence.request.after_record_id))
            or facts.get_owned(row.record_id, principal) is None
        ):
            raise DomainRecordQueryUnavailable("The record page selection is inconsistent.")
        _require_row_matches_declaration(row=row, activated=activated)
        document = _read_exact_document(facts, row=row, activated=activated)
        _require_graph_matches_declaration(
            facts,
            row=row,
            activated=activated,
            document=document,
            reference_target_types=reference_target_types,
            principal=principal,
        )
        seen.add(row.record_id)
        previous = order
    return facts


def _read_verified_record_set(session, rows, *, activated, reference_target_types, principal):
    """One declared record set, split only for bounded acquisition, inside the same owner."""
    from branespace.kernel.domain.domain_records.pages import (
        MAX_RECORD_PAGE_ROWS,
        RecordEvidenceBudgetExceeded,
        RecordSetRequest,
    )

    result = []
    for offset in range(0, len(rows), MAX_RECORD_PAGE_ROWS):
        selected = rows[offset : offset + MAX_RECORD_PAGE_ROWS]
        request = RecordSetRequest(
            activated.schema_request,
            activated.declaration.record_type_id,
            activated.declaration_digest,
            tuple(row.record_id for row in selected),
        )
        try:
            evidence = session.domain_records.read_set_evidence(request)
        except RecordEvidenceBudgetExceeded:
            if len(selected) > 1:
                middle = len(selected) // 2
                for part in (selected[:middle], selected[middle:]):
                    result.extend(
                        _read_verified_record_set(
                            session,
                            part,
                            activated=activated,
                            reference_target_types=reference_target_types,
                            principal=principal,
                        )
                    )
            else:
                # A valid single document/history can exceed a batch budget. Keep the
                # original complete scalar validator in this exact native snapshot.
                row = selected[0]
                _require_row_matches_declaration(row, activated)
                document = _read_exact_document(session, row=row, activated=activated)
                _require_graph_matches_declaration(
                    session,
                    principal=principal,
                    row=row,
                    activated=activated,
                    document=document,
                    reference_target_types=reference_target_types,
                )
                result.append((row, document))
            continue
        except RecordFieldsIntegrityError as error:
            raise DomainRecordQueryUnavailable(
                "The record set evidence is inconsistent."
            ) from error
        if evidence.request != request or evidence.rows != selected:
            raise DomainRecordQueryUnavailable("The record set changed its exact selected rows.")
        _validate_record_evidence(
            evidence,
            activated=activated,
            principal=principal,
            reference_target_types=reference_target_types,
        )
        result.extend(
            (row, document.document)
            for row, document in zip(evidence.rows, evidence.documents, strict=True)
        )
    return tuple(result)


def _encode_cursor(
    *,
    declaring_plugin_id: str,
    record_type_id: str,
    declaration_digest: str,
    changed_event_sequence: int,
    record_id: str,
) -> str:
    value = {
        "schema_version": 1,
        "declaring_plugin_id": declaring_plugin_id,
        "record_type_id": record_type_id,
        "declaration_digest": declaration_digest,
        "changed_event_sequence": changed_event_sequence,
        "record_id": record_id,
    }
    encoded = canonical_json_bytes(value)
    return base64.urlsafe_b64encode(encoded).decode("ascii").rstrip("=")


def _decode_cursor(
    cursor: str | None,
    *,
    declaring_plugin_id: str,
    record_type_id: str,
    declaration_digest: str,
) -> tuple[int | None, str | None]:
    if cursor is None:
        return None, None
    if (
        type(cursor) is not str
        or not cursor
        or len(cursor.encode("ascii", errors="ignore")) > (MAX_DOMAIN_RECORD_CURSOR_BYTES)
    ):
        raise DomainRecordQueryRejected("cursor is invalid.")
    try:
        padding = "=" * (-len(cursor) % 4)
        raw = base64.b64decode(cursor + padding, altchars=b"-_", validate=True)
        value = json.loads(raw, object_pairs_hook=_reject_duplicate_pairs)
    except UnicodeEncodeError, ValueError, json.JSONDecodeError, RecursionError:
        raise DomainRecordQueryRejected("cursor is invalid.") from None
    expected_keys = {
        "schema_version",
        "declaring_plugin_id",
        "record_type_id",
        "declaration_digest",
        "changed_event_sequence",
        "record_id",
    }
    if not isinstance(value, dict) or set(value) != expected_keys:
        raise DomainRecordQueryRejected("cursor is invalid.")
    if (
        value["schema_version"] != 1
        or value["declaring_plugin_id"] != declaring_plugin_id
        or value["record_type_id"] != record_type_id
        or value["declaration_digest"] != declaration_digest
        or type(value["changed_event_sequence"]) is not int
        or value["changed_event_sequence"] < 1
    ):
        raise DomainRecordQueryRejected("cursor does not match the requested declaration.")
    try:
        record_id = validate_domain_record_uuid("cursor record_id", value["record_id"])
    except DomainRecordValidationError:
        raise DomainRecordQueryRejected("cursor is invalid.") from None
    return value["changed_event_sequence"], record_id


def _reject_duplicate_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate cursor member")
        result[key] = value
    return result
