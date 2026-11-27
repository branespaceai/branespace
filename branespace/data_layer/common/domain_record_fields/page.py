"""One private record page's complete, bounded, detached native acquisition."""

from collections import defaultdict

from branespace.data_layer.common.domain_record_fields import page_graph
from branespace.data_layer.common.domain_record_fields.page_fields import PageFields
from branespace.data_layer.common.domain_record_fields.page_native import PageNative
from branespace.kernel.domain.domain_records.pages import (
    RecordHistoricalVersion,
    RecordPageEvidence,
    RecordPageRequest,
    RecordSetEvidence,
    RecordSetRequest,
)
from branespace.kernel.domain.domain_records.references import (
    DomainRecordReferenceDeclaration,
    DomainRecordVersionReferenceDeclaration,
    reference_values,
)
from branespace.kernel.domain.domain_records.storage import (
    RecordFieldsIntegrityError,
    RecordVersionKey,
)
from branespace.kernel.domain.extensions.domain_records import validate_domain_record_uuid
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.services.extensions.records.references import participants


def _pair(kind, left_role, left_id, right_role, right_id, right_type=RelationTargetType.BRANE):
    return kind, (
        RelationParticipant(left_role, RelationTargetType.BRANE, left_id, 1),
        RelationParticipant(right_role, right_type, right_id, 2),
    )


def _version_graph(selectors, declaration, record_id, version_id, content_id):
    selectors.extend(
        (
            _pair(
                declaration.has_version_relation_type, "record", record_id, "version", version_id
            ),
            _pair(
                declaration.version_content_relation_type,
                "version",
                version_id,
                "content",
                content_id,
                RelationTargetType.OBJECT,
            ),
        )
    )


def read_page(store, request, *, engine, fields):
    if type(request) is not RecordPageRequest:
        raise RecordFieldsIntegrityError("Record page requires an exact request.")
    native = PageNative(engine, store)
    with native.original_owner(fields):
        native.budget.add(request)
        raw = store._page_rows(**request.selection())
        for row in raw:
            native.budget.add(dict(row))
        rows = tuple(store._decode_row(row) for row in raw)
        return _evidence(native, request, fields, rows, RecordPageEvidence)


def read_set(store, request, *, engine, fields):
    from branespace.data_layer.common.domain_record_fields.current_set import current_rows

    if type(request) is not RecordSetRequest:
        raise RecordFieldsIntegrityError("Record set requires an exact request.")
    request.__post_init__()
    native = PageNative(engine, store)
    with native.original_owner(fields):
        native.budget.add(request)
        rows = tuple(row for row in current_rows(native, request.selectors) if row is not None)
        return _evidence(native, request, fields, rows, RecordSetEvidence)


def _evidence(native, request, fields, rows, evidence_type):
    store = native.store
    owner_facts = page_graph.ownerships(native, {row.record_id for row in rows})
    corpus, head = store.corpus_revision()
    field_sets = PageFields(native, fields, request.schema)
    documents = field_sets.documents(
        request.record_type_id,
        tuple(
            RecordVersionKey(
                row.record_id,
                row.revision,
                row.current_version_brane_id,
                row.content_object_id,
            )
            for row in rows
        ),
    )
    lifecycle_ids = {
        identity for row in rows for identity in (row.created_event_id, row.changed_event_id)
    }
    lifecycle = page_graph.events(native, lifecycle_ids)
    by_event = {event.id: event for event in lifecycle}
    brane_ids, selectors, targets, captures, stable_targets = set(), [], defaultdict(set), [], set()
    declaration = request.declaration
    declarations = {item.record_type_id: item for item in request.schema.declarations}
    for row, document in zip(rows, documents, strict=True):
        brane_ids.update((row.record_id, row.current_version_brane_id))
        _version_graph(
            selectors,
            declaration,
            row.record_id,
            row.current_version_brane_id,
            row.content_object_id,
        )
        # Coordinates only select facts here. The host still validates the complete event,
        # its source, declared type, action, revision, sequence and projected timestamp.
        created = by_event[row.created_event_id]
        created_version = validate_domain_record_uuid(
            "created version", created.payload.get("version_brane_id")
        )
        created_content = created.payload.get("content_object_id")
        RecordVersionKey(row.record_id, 1, created_version, created_content)
        brane_ids.add(created_version)
        _version_graph(selectors, declaration, row.record_id, created_version, created_content)
        for reference in declaration.record_references:
            if type(reference) is DomainRecordReferenceDeclaration:
                target_id = document.document.get(reference.field)
                if target_id is not None:
                    validate_domain_record_uuid("reference target", target_id)
                    stable_targets.add(target_id)
                    brane_ids.add(target_id)
                    selectors.append(
                        _pair(
                            reference.relation_type,
                            "version",
                            row.current_version_brane_id,
                            "target_record",
                            target_id,
                        )
                    )
            elif type(reference) is DomainRecordVersionReferenceDeclaration:
                for positions, record_id, revision in reference_values(
                    reference, document.document
                ):
                    targets[reference.target_record_type_id].add((record_id, revision))
                    captures.append(
                        (reference, positions, row.current_version_brane_id, record_id, revision)
                    )
    historical, versions = [], {}
    for record_type_id, coordinates in sorted(targets.items()):
        for version in field_sets.historical(record_type_id, coordinates):
            historical.append(RecordHistoricalVersion(record_type_id, version))
            versions[(record_type_id, version.record_id, version.revision)] = version
            stable_targets.add(version.record_id)
            brane_ids.update((version.record_id, version.version_id))
            lifecycle_ids.add(version.lifecycle_event_id)
            _version_graph(
                selectors,
                declarations[record_type_id],
                version.record_id,
                version.version_id,
                version.content_object_id,
            )
    for reference, positions, source, record_id, revision in captures:
        target = versions[(reference.target_record_type_id, record_id, revision)]
        selectors.append(
            (reference.relation_type, participants(source, target.version_id, positions))
        )
    # Bound derived selector work before issuing SQL, including array captures.
    native.budget.add(tuple(selectors))
    native.budget.add(tuple(captures))
    already_owned = {fact.resource_id for fact in owner_facts}
    owner_facts += page_graph.ownerships(native, stable_targets - already_owned)
    relation_facts = page_graph.relations(native, selectors)
    brane_facts = page_graph.branes(native, brane_ids)
    source_ids = {fact.source_event_id for fact in (*brane_facts, *relation_facts)}
    additional_events = page_graph.events(native, (lifecycle_ids | source_ids) - set(by_event))
    return evidence_type(
        request=request,
        principal=store._principal_scope,
        rows=rows,
        corpus_revision=corpus,
        latest_event_sequence=head,
        documents=documents,
        branes=brane_facts,
        events=(*lifecycle, *additional_events),
        relations=relation_facts,
        ownerships=owner_facts,
        historical_versions=tuple(historical),
    )
