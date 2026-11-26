"""Exact historical record graph checks shared by mutation and inspection."""

from branespace.kernel.domain.domain_records.changes import DOMAIN_RECORD_EVENT_SOURCE
from branespace.kernel.domain.domain_records.references import (
    DomainRecordVersionReferenceDeclaration,
    reference_values,
)
from branespace.kernel.domain.domain_records.storage import RecordFieldsIntegrityError
from branespace.kernel.domain.extensions.domain_records import (
    domain_record_declaration_digest,
    validate_domain_record_action_id,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType


class HistoricalReferenceUnavailable(RecordFieldsIntegrityError):
    """The exact captured target cannot be admitted for this record operation."""


def participants(source_version, target_version, positions):
    # The declaration fixes the object path; source array ordinals distinguish
    # repeated captures of one target without inventing a new domain object.
    source_role = "version" + "".join(f"[{position}]" for position in positions)
    return (
        RelationParticipant(source_role, RelationTargetType.BRANE, source_version, 1),
        RelationParticipant("target_version", RelationTargetType.BRANE, target_version, 2),
    )


def _relation(
    session, relation_type, left_role, left_kind, left_id, right_role, right_kind, right_id
):
    return session.relations.find_relation_by_type_and_participants(
        relation_type=relation_type,
        participants=(
            RelationParticipant(left_role, left_kind, left_id, 1),
            RelationParticipant(right_role, right_kind, right_id, 2),
        ),
    )


def resolve_historical_version(
    session, request, target, record_id, revision, *, before_sequence=None
):
    """Prove the exact private version, optionally as of a later capture event."""
    version = session.record_fields.resolve_version(
        request=request,
        record_type_id=target.record_type_id,
        record_id=record_id,
        revision=revision,
    )
    if version is None:
        raise HistoricalReferenceUnavailable("The exact historical target version is unavailable.")
    stable = session.branes.get_brane(record_id)
    version_brane = session.branes.get_brane(version.version_id)
    event = session.events.get_event(version.lifecycle_event_id)
    kind = RelationTargetType.BRANE
    if (
        stable is None
        or stable.brane_type != target.stable_brane_type
        or version_brane is None
        or version_brane.brane_type != target.version_brane_type
        or not _relation(
            session,
            target.has_version_relation_type,
            "record",
            kind,
            record_id,
            "version",
            kind,
            version.version_id,
        )
        or not _relation(
            session,
            target.version_content_relation_type,
            "version",
            kind,
            version.version_id,
            "content",
            RelationTargetType.OBJECT,
            version.content_object_id,
        )
        or event is None
        or (before_sequence is not None and event.sequence >= before_sequence)
        or event.source != DOMAIN_RECORD_EVENT_SOURCE
        or event.event_type
        != (target.created_event_type if revision == 1 else target.replaced_event_type)
    ):
        raise HistoricalReferenceUnavailable(
            "Historical target graph or lifecycle identity differs."
        )
    if (
        type(event.payload.get("schema_version")) is not int
        or type(event.payload.get("revision")) is not int
    ):
        raise HistoricalReferenceUnavailable("Historical lifecycle numbers must be exact integers.")
    try:
        validate_domain_record_action_id(event.payload.get("action_id"))
    except ValueError as exc:
        raise HistoricalReferenceUnavailable("Historical lifecycle action is invalid.") from exc
    expected = dict(
        schema_version=1,
        declaring_plugin_id=request.plugin_id,
        record_type_id=target.record_type_id,
        declaration_digest=domain_record_declaration_digest(request.plugin_id, target),
        record_id=record_id,
        revision=revision,
        version_brane_id=version.version_id,
        content_object_id=version.content_object_id,
    )
    if set(event.payload) != {*expected, "action_id"} or any(
        event.payload[key] != value for key, value in expected.items()
    ):
        raise HistoricalReferenceUnavailable("Historical target lifecycle coordinates differ.")
    return version


def historical_references(session, request, declaration, document):
    references = [
        ref
        for ref in declaration.record_references
        if type(ref) is DomainRecordVersionReferenceDeclaration
    ]
    if not references:
        return ()
    if request is None:
        raise HistoricalReferenceUnavailable(
            "Historical references require selected native storage."
        )
    targets = {item.record_type_id: item for item in request.declarations}
    cache, resolved = {}, []
    for reference in references:
        target = targets.get(reference.target_record_type_id)
        if target is None:
            raise HistoricalReferenceUnavailable("Historical target declaration is unavailable.")
        for positions, record_id, revision in reference_values(reference, document):
            key = (target.record_type_id, record_id, revision)
            if key not in cache:
                try:
                    cache[key] = resolve_historical_version(
                        session, request, target, record_id, revision
                    )
                except RecordFieldsIntegrityError as exc:
                    raise HistoricalReferenceUnavailable(
                        "The exact private target is unavailable."
                    ) from exc
            resolved.append((reference, positions, cache[key]))
    return tuple(resolved)


def create_historical_relations(
    session, registry, request, declaration, version_id, document, scope, actor_id
):
    for reference, positions, target in historical_references(
        session, request, declaration, document
    ):
        registry.create_relation_in_current_transaction(
            scope=scope,
            relation_type=reference.relation_type,
            participants=participants(version_id, target.version_id, positions),
            actor_id=actor_id,
        )


def require_historical_relations(session, request, declaration, version_id, document):
    for reference, positions, target in historical_references(
        session, request, declaration, document
    ):
        if (
            session.relations.find_relation_by_type_and_participants(
                relation_type=reference.relation_type,
                participants=participants(version_id, target.version_id, positions),
            )
            is None
        ):
            raise HistoricalReferenceUnavailable(
                "Historical reference graph differs from its source child."
            )
