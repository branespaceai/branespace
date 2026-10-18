from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from branespace.app.services.extensions.domain_records.authority import (
    core_local_record_storage,
    publish_record_fields,
    require_expected_local_domain_record_authority,
)
from branespace.app.services.extensions.domain_records.catalog import (
    ActivatedDomainRecordType,
    DomainRecordCatalogUnavailable,
    list_activated_domain_record_types,
)
from branespace.app.services.extensions.domain_records.command_results import (
    DOMAIN_RECORD_CREATE_COMMAND,
    DOMAIN_RECORD_EVENT_SOURCE,
    DOMAIN_RECORD_REPLACE_COMMAND,
    DOMAIN_RECORD_TOMBSTONE_COMMAND,
    _duplicate_result,
    _known_failure_result,
    _lifecycle_payload,
    _success_result,
)
from branespace.app.services.extensions.domain_records.dtos import (
    DomainRecordCommandAuthority,
    DomainRecordMutationResult,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.domain_records.projections import (
    DomainRecordCurrentRow,
    DomainRecordLifecycleState,
    DomainRecordProjectionConflict,
)
from branespace.kernel.domain.extensions.domain_records import (
    DomainRecordReferenceDeclaration,
    DomainRecordValidationError,
    project_domain_record_text,
    validate_domain_record_action_id,
    validate_domain_record_document,
    validate_domain_record_revision,
    validate_domain_record_uuid,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecord,
    CommandIdempotencyReservationResult,
    CommandIdempotencyReservationState,
    CommandIdempotencyScope,
    command_idempotency_request_digest,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.branes import (
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.ports.extensions.domain_records import DomainRecordProjectionStore
from branespace.kernel.ports.governance.command_idempotency import CommandIdempotencyRegistry
from branespace.kernel.ports.substrate.transactions import (
    TransactionOutcomeUnknownError,
    TransactionScope,
)
from branespace.kernel.services.branes.resource_ownership import record_resource_ownership
from branespace.kernel.services.branes.service import BraneRegistryService
from branespace.kernel.services.extensions.records.references import (
    HistoricalReferenceUnavailable,
    create_historical_relations,
)

DOMAIN_RECORD_ACTOR_ID = "local.node.operator"
DOMAIN_RECORD_IDEMPOTENCY_TTL = timedelta(hours=24)

_MutationKind = Literal["create", "replace", "tombstone"]


class DomainRecordCommandRejected(ValueError):
    pass


class DomainRecordCommandUnavailable(RuntimeError):
    pass


class DomainRecordCommandOutcomeUnknown(DomainRecordCommandUnavailable):
    pass


def create_domain_record(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    authority_scope: str,
    idempotency_key: str,
    declaring_plugin_id: str,
    record_type_id: str,
    declaration_digest: str,
    action_id: str,
    document: Mapping[str, Any],
    expected_authority: Mapping[str, Any] | None = None,
    command_authority: DomainRecordCommandAuthority | None = None,
    storage=None,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> DomainRecordMutationResult:
    storage = core_local_record_storage(app_home, storage)
    plugin_source_roots = tuple(plugin_source_roots)
    actor_id = DOMAIN_RECORD_ACTOR_ID if command_authority is None else command_authority.actor_id
    activated, reference_targets, action_id = _preflight(
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
        declaring_plugin_id=declaring_plugin_id,
        record_type_id=record_type_id,
        declaration_digest=declaration_digest,
        action_id=action_id,
        idempotency_key=idempotency_key,
        storage=storage,
    )
    frozen = validate_domain_record_document(activated.declaration, document)
    label, summary, semantic_text = project_domain_record_text(
        activated.declaration,
        frozen,
    )
    content = _content_bytes(activated, frozen)
    content_object_id = ObjectId.from_bytes(content).value
    scope = _scope(
        command_name=DOMAIN_RECORD_CREATE_COMMAND,
        command_authority=command_authority,
        authority_scope=authority_scope,
        principal=storage.principal,
        activated=activated,
    )
    digest = command_idempotency_request_digest(
        scope=scope,
        payload={
            "action_id": action_id,
            "declaration_digest": declaration_digest,
            "content_object_id": content_object_id,
        },
    )
    with storage.open() as session:
        events, projections, idempotency = (
            session.events,
            session.domain_records,
            session.idempotency,
        )
        branes = BraneRegistryService(
            branes=session.branes,
            relations=session.relations,
            events=events,
            transactions=session.transactions,
        )
        try:
            with storage.transaction(session) as transaction:
                require_expected_local_domain_record_authority(
                    app_home=app_home,
                    plugin_source_roots=plugin_source_roots,
                    declaring_plugin_id=declaring_plugin_id,
                    expected_authority=expected_authority,
                    storage_session=session,
                )
                current_declaration, current_targets, _ = _preflight(
                    app_home=app_home,
                    plugin_source_roots=plugin_source_roots,
                    declaring_plugin_id=activated.declaring_plugin_id,
                    record_type_id=activated.declaration.record_type_id,
                    declaration_digest=activated.declaration_digest,
                    action_id=action_id,
                    idempotency_key=action_id,
                    storage_session=session,
                )
                if current_declaration != activated:
                    raise DomainRecordCommandUnavailable("The record declaration changed.")
                reference_targets = current_targets
                reservation = _reserve(
                    idempotency,
                    scope=scope,
                    action_id=action_id,
                    request_digest=digest,
                    clock=clock,
                )
                if reservation.state is not CommandIdempotencyReservationState.RESERVED:
                    return _duplicate_result(
                        reservation,
                        activated=activated,
                        action_id=action_id,
                        events=events,
                        projections=projections,
                    )
                stable = branes.create_brane_in_current_transaction(
                    scope=transaction,
                    brane_type=activated.declaration.stable_brane_type,
                    actor_id=actor_id,
                )
                record_resource_ownership(
                    registry=branes,
                    ownership=session.ownership,
                    transaction_scope=transaction,
                    principal_scope=storage.principal,
                    resource_id=stable.id,
                    actor_id=actor_id,
                )
                version = branes.create_brane_in_current_transaction(
                    scope=transaction,
                    brane_type=activated.declaration.version_brane_type,
                    actor_id=actor_id,
                )
                stored = session.structured_content.publish(
                    brane_id=version.id,
                    schema_id=activated.declaration.record_schema_id,
                    content=content,
                    scope=transaction,
                )
                _create_version_relations(
                    branes,
                    transaction=transaction,
                    activated=activated,
                    record_id=stable.id,
                    version_id=version.id,
                    content_object_id=stored.object_id.value,
                    document=frozen,
                    reference_targets=reference_targets,
                    projections=projections,
                    actor_id=actor_id,
                )
                create_historical_relations(
                    session,
                    branes,
                    activated.schema_request,
                    activated.declaration,
                    version.id,
                    frozen,
                    transaction,
                    actor_id,
                )
                event = events.append(
                    event_type=activated.declaration.created_event_type,
                    actor_id=actor_id,
                    source=DOMAIN_RECORD_EVENT_SOURCE,
                    payload=_lifecycle_payload(
                        activated=activated,
                        action_id=action_id,
                        record_id=stable.id,
                        revision=1,
                        version_id=version.id,
                        content_object_id=stored.object_id.value,
                    ),
                )
                row = projections.create(
                    DomainRecordCurrentRow(
                        declaring_plugin_id=activated.declaring_plugin_id,
                        record_type_id=activated.declaration.record_type_id,
                        record_id=stable.id,
                        declaration_digest=activated.declaration_digest,
                        stable_brane_type=activated.declaration.stable_brane_type,
                        version_brane_type=activated.declaration.version_brane_type,
                        revision=1,
                        current_version_brane_id=version.id,
                        content_object_id=stored.object_id.value,
                        lifecycle_state=DomainRecordLifecycleState.ACTIVE,
                        label=label,
                        summary=summary,
                        semantic_text=semantic_text,
                        created_event_id=event.id,
                        created_event_sequence=event.sequence,
                        created_event_at=event.created_at,
                        changed_event_id=event.id,
                        changed_event_sequence=event.sequence,
                        changed_event_at=event.created_at,
                    )
                )
                publish_record_fields(
                    session,
                    activated=activated,
                    row=row,
                    document=frozen,
                    scope=transaction,
                )
                corpus_revision = projections.advance_corpus_revision(
                    source_event_sequence=event.sequence
                )
                _complete(
                    idempotency,
                    reservation=reservation,
                    scope=scope,
                    action_id=action_id,
                    record_id=row.record_id,
                    event_id=event.id,
                    event_sequence=event.sequence,
                    clock=clock,
                )
                return _success_result(
                    activated=activated,
                    action_id=action_id,
                    state="created",
                    row=row,
                    corpus_revision=corpus_revision,
                )
        except HistoricalReferenceUnavailable as exc:
            raise DomainRecordCommandRejected(
                "An exact historical reference is unavailable or invalid."
            ) from exc
        except TransactionOutcomeUnknownError as exc:
            raise DomainRecordCommandOutcomeUnknown(
                "Domain-record create outcome is unknown; inspect the action before retrying."
            ) from exc


def replace_domain_record(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    authority_scope: str,
    idempotency_key: str,
    declaring_plugin_id: str,
    record_type_id: str,
    declaration_digest: str,
    action_id: str,
    record_id: str,
    expected_revision: int,
    document: Mapping[str, Any],
    expected_authority: Mapping[str, Any] | None = None,
    command_authority: DomainRecordCommandAuthority | None = None,
    storage=None,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> DomainRecordMutationResult:
    storage = core_local_record_storage(app_home, storage)
    plugin_source_roots = tuple(plugin_source_roots)
    activated, reference_targets, action_id = _preflight(
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
        declaring_plugin_id=declaring_plugin_id,
        record_type_id=record_type_id,
        declaration_digest=declaration_digest,
        action_id=action_id,
        idempotency_key=idempotency_key,
        storage=storage,
    )
    record_id = validate_domain_record_uuid("record_id", record_id)
    expected_revision = validate_domain_record_revision(
        expected_revision,
        field_name="expected_revision",
    )
    frozen = validate_domain_record_document(activated.declaration, document)
    label, summary, semantic_text = project_domain_record_text(
        activated.declaration,
        frozen,
    )
    content = _content_bytes(activated, frozen)
    content_object_id = ObjectId.from_bytes(content).value
    return _mutate_existing(
        kind="replace",
        storage=storage,
        command_authority=command_authority,
        expected_authority=expected_authority,
        plugin_source_roots=plugin_source_roots,
        app_home=app_home,
        authority_scope=authority_scope,
        activated=activated,
        action_id=action_id,
        record_id=record_id,
        expected_revision=expected_revision,
        request_payload={
            "action_id": action_id,
            "declaration_digest": declaration_digest,
            "record_id": record_id,
            "expected_revision": expected_revision,
            "content_object_id": content_object_id,
        },
        content=content,
        projected_text=(label, summary, semantic_text),
        reference_document=frozen,
        reference_targets=reference_targets,
        clock=clock,
    )


def tombstone_domain_record(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    authority_scope: str,
    idempotency_key: str,
    declaring_plugin_id: str,
    record_type_id: str,
    declaration_digest: str,
    action_id: str,
    record_id: str,
    expected_revision: int,
    expected_authority: Mapping[str, Any] | None = None,
    command_authority: DomainRecordCommandAuthority | None = None,
    storage=None,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> DomainRecordMutationResult:
    storage = core_local_record_storage(app_home, storage)
    plugin_source_roots = tuple(plugin_source_roots)
    activated, _reference_targets, action_id = _preflight(
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
        declaring_plugin_id=declaring_plugin_id,
        record_type_id=record_type_id,
        declaration_digest=declaration_digest,
        action_id=action_id,
        idempotency_key=idempotency_key,
        storage=storage,
    )
    record_id = validate_domain_record_uuid("record_id", record_id)
    expected_revision = validate_domain_record_revision(
        expected_revision,
        field_name="expected_revision",
    )
    return _mutate_existing(
        kind="tombstone",
        storage=storage,
        expected_authority=expected_authority,
        plugin_source_roots=plugin_source_roots,
        command_authority=command_authority,
        app_home=app_home,
        authority_scope=authority_scope,
        activated=activated,
        action_id=action_id,
        record_id=record_id,
        expected_revision=expected_revision,
        request_payload={
            "action_id": action_id,
            "declaration_digest": declaration_digest,
            "record_id": record_id,
            "expected_revision": expected_revision,
        },
        content=None,
        projected_text=None,
        reference_document=None,
        reference_targets={},
        clock=clock,
    )


def _mutate_existing(
    *,
    kind: Literal["replace", "tombstone"],
    storage,
    app_home: Path,
    authority_scope: str,
    activated: ActivatedDomainRecordType,
    action_id: str,
    record_id: str,
    expected_revision: int,
    request_payload: Mapping[str, Any],
    content: bytes | None,
    projected_text: tuple[str, str, str] | None,
    reference_document: Mapping[str, Any] | None,
    reference_targets: Mapping[str, ActivatedDomainRecordType],
    clock: Callable[[], datetime],
    expected_authority: Mapping[str, Any] | None = None,
    plugin_source_roots: Iterable[Path] = (),
    command_authority: DomainRecordCommandAuthority | None = None,
) -> DomainRecordMutationResult:
    actor_id = DOMAIN_RECORD_ACTOR_ID if command_authority is None else command_authority.actor_id
    command_name = (
        DOMAIN_RECORD_REPLACE_COMMAND if kind == "replace" else DOMAIN_RECORD_TOMBSTONE_COMMAND
    )
    scope = _scope(
        command_name=command_name,
        command_authority=command_authority,
        authority_scope=authority_scope,
        principal=storage.principal,
        activated=activated,
    )
    digest = command_idempotency_request_digest(scope=scope, payload=request_payload)
    with storage.open() as session:
        events, projections, idempotency = (
            session.events,
            session.domain_records,
            session.idempotency,
        )
        branes = BraneRegistryService(
            branes=session.branes,
            relations=session.relations,
            events=events,
            transactions=session.transactions,
        )
        try:
            with storage.transaction(session) as transaction:
                require_expected_local_domain_record_authority(
                    app_home=app_home,
                    plugin_source_roots=plugin_source_roots,
                    declaring_plugin_id=activated.declaring_plugin_id,
                    expected_authority=expected_authority,
                    storage_session=session,
                )
                current_declaration, current_targets, _ = _preflight(
                    app_home=app_home,
                    plugin_source_roots=plugin_source_roots,
                    declaring_plugin_id=activated.declaring_plugin_id,
                    record_type_id=activated.declaration.record_type_id,
                    declaration_digest=activated.declaration_digest,
                    action_id=action_id,
                    idempotency_key=action_id,
                    storage_session=session,
                )
                if current_declaration != activated:
                    raise DomainRecordCommandUnavailable("The record declaration changed.")
                reference_targets = current_targets
                reservation = _reserve(
                    idempotency,
                    scope=scope,
                    action_id=action_id,
                    request_digest=digest,
                    clock=clock,
                )
                if reservation.state is not CommandIdempotencyReservationState.RESERVED:
                    return _duplicate_result(
                        reservation,
                        activated=activated,
                        action_id=action_id,
                        events=events,
                        projections=projections,
                    )
                current = projections.get(
                    declaring_plugin_id=activated.declaring_plugin_id,
                    record_type_id=activated.declaration.record_type_id,
                    record_id=record_id,
                )
                failure = _mutation_precondition_failure(
                    current,
                    activated=activated,
                    expected_revision=expected_revision,
                )
                if failure is not None:
                    _fail(
                        idempotency,
                        reservation=reservation,
                        scope=scope,
                        action_id=action_id,
                        record_id=record_id,
                        reason=failure,
                        clock=clock,
                    )
                    return _known_failure_result(
                        activated=activated,
                        action_id=action_id,
                        state=failure,
                        record_id=record_id,
                        revision=(current.revision if current is not None else None),
                        lifecycle_state=(
                            current.lifecycle_state.value if current is not None else None
                        ),
                    )
                if current is None:
                    raise DomainRecordProjectionConflict(
                        "domain record projection disappeared during mutation."
                    )
                if kind == "replace":
                    if content is None or projected_text is None:
                        raise DomainRecordCommandUnavailable(
                            "Domain-record replacement content is unavailable."
                        )
                    version = branes.create_brane_in_current_transaction(
                        scope=transaction,
                        brane_type=activated.declaration.version_brane_type,
                        actor_id=actor_id,
                    )
                    content_object_id = session.structured_content.publish(
                        brane_id=version.id,
                        schema_id=activated.declaration.record_schema_id,
                        content=content,
                        scope=transaction,
                    ).object_id.value
                    _create_version_relations(
                        branes,
                        transaction=transaction,
                        activated=activated,
                        record_id=record_id,
                        version_id=version.id,
                        content_object_id=content_object_id,
                        document=reference_document,
                        reference_targets=reference_targets,
                        projections=projections,
                        actor_id=actor_id,
                    )
                    create_historical_relations(
                        session,
                        branes,
                        activated.schema_request,
                        activated.declaration,
                        version.id,
                        reference_document,
                        transaction,
                        actor_id,
                    )
                    next_revision = expected_revision + 1
                    event_type = activated.declaration.replaced_event_type
                    event = events.append(
                        event_type=event_type,
                        actor_id=actor_id,
                        source=DOMAIN_RECORD_EVENT_SOURCE,
                        payload=_lifecycle_payload(
                            activated=activated,
                            action_id=action_id,
                            record_id=record_id,
                            revision=next_revision,
                            version_id=version.id,
                            content_object_id=content_object_id,
                        ),
                    )
                    row = projections.replace(
                        declaring_plugin_id=activated.declaring_plugin_id,
                        record_type_id=activated.declaration.record_type_id,
                        record_id=record_id,
                        declaration_digest=activated.declaration_digest,
                        expected_revision=expected_revision,
                        current_version_brane_id=version.id,
                        content_object_id=content_object_id,
                        label=projected_text[0],
                        summary=projected_text[1],
                        semantic_text=projected_text[2],
                        changed_event_id=event.id,
                        changed_event_sequence=event.sequence,
                        changed_event_at=event.created_at,
                    )
                    publish_record_fields(
                        session,
                        activated=activated,
                        row=row,
                        document=reference_document,
                        scope=transaction,
                    )
                    result_state = "updated"
                else:
                    event = events.append(
                        event_type=activated.declaration.tombstoned_event_type,
                        actor_id=actor_id,
                        source=DOMAIN_RECORD_EVENT_SOURCE,
                        payload=_lifecycle_payload(
                            activated=activated,
                            action_id=action_id,
                            record_id=record_id,
                            revision=current.revision,
                            version_id=current.current_version_brane_id,
                            content_object_id=current.content_object_id,
                        ),
                    )
                    row = projections.tombstone(
                        declaring_plugin_id=activated.declaring_plugin_id,
                        record_type_id=activated.declaration.record_type_id,
                        record_id=record_id,
                        declaration_digest=activated.declaration_digest,
                        expected_revision=expected_revision,
                        changed_event_id=event.id,
                        changed_event_sequence=event.sequence,
                        changed_event_at=event.created_at,
                    )
                    result_state = "tombstoned"
                corpus_revision = projections.advance_corpus_revision(
                    source_event_sequence=event.sequence
                )
                _complete(
                    idempotency,
                    reservation=reservation,
                    scope=scope,
                    action_id=action_id,
                    record_id=record_id,
                    event_id=event.id,
                    event_sequence=event.sequence,
                    clock=clock,
                )
                return _success_result(
                    activated=activated,
                    action_id=action_id,
                    state=result_state,
                    row=row,
                    corpus_revision=corpus_revision,
                )
        except HistoricalReferenceUnavailable as exc:
            raise DomainRecordCommandRejected(
                "An exact historical reference is unavailable or invalid."
            ) from exc
        except TransactionOutcomeUnknownError as exc:
            raise DomainRecordCommandOutcomeUnknown(
                "Domain-record mutation outcome is unknown; inspect the action before retrying."
            ) from exc


def _preflight(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    declaring_plugin_id: str,
    record_type_id: str,
    declaration_digest: str,
    action_id: str,
    idempotency_key: str,
    storage=None,
    storage_session=None,
) -> tuple[
    ActivatedDomainRecordType,
    Mapping[str, ActivatedDomainRecordType],
    str,
]:
    try:
        if storage_session is None:
            with storage.snapshot() as session:
                return _preflight(
                    app_home=app_home,
                    plugin_source_roots=plugin_source_roots,
                    declaring_plugin_id=declaring_plugin_id,
                    record_type_id=record_type_id,
                    declaration_digest=declaration_digest,
                    action_id=action_id,
                    idempotency_key=idempotency_key,
                    storage_session=session,
                )
        catalog = list_activated_domain_record_types(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            storage_session=storage_session,
        )
        matches = tuple(
            item
            for item in catalog
            if item.declaring_plugin_id == declaring_plugin_id
            and item.declaration.record_type_id == record_type_id
            and item.declaration_digest == declaration_digest
        )
        if len(matches) != 1:
            raise DomainRecordCatalogUnavailable(
                "The exact activated domain-record declaration is unavailable."
            )
        activated = matches[0]
        reference_targets: dict[str, ActivatedDomainRecordType] = {}
        for reference in activated.declaration.record_references:
            if type(reference) is not DomainRecordReferenceDeclaration:
                continue
            target_matches = tuple(
                item
                for item in catalog
                if item.declaring_plugin_id == declaring_plugin_id
                and item.declaration.record_type_id == reference.target_record_type_id
            )
            if len(target_matches) != 1:
                raise DomainRecordCatalogUnavailable(
                    "An activated domain-record reference target is unavailable."
                )
            reference_targets[reference.field] = target_matches[0]
        action_id = validate_domain_record_action_id(action_id)
    except DomainRecordCatalogUnavailable as exc:
        raise DomainRecordCommandUnavailable(str(exc)) from exc
    except DomainRecordValidationError as exc:
        raise DomainRecordCommandRejected(str(exc)) from exc
    if idempotency_key != action_id:
        raise DomainRecordCommandRejected("Idempotency-Key must equal action_id.")
    return activated, reference_targets, action_id


def _scope(
    *,
    command_name: str,
    principal,
    authority_scope: str,
    activated: ActivatedDomainRecordType,
    command_authority: DomainRecordCommandAuthority | None = None,
) -> CommandIdempotencyScope:
    return CommandIdempotencyScope(
        command_name=command_name,
        command_origin=(
            LOCAL_HTTP_COMMAND_ORIGIN
            if command_authority is None
            else command_authority.command_origin
        ),
        authority_scope=canonical_json_bytes(
            [authority_scope, principal.principal_id, principal.private_space_id]
        ).decode("utf-8"),
        caller_plugin_id=(
            activated.declaring_plugin_id
            if command_authority is None
            else command_authority.caller_plugin_id
        ),
        capability_name=activated.declaration.record_type_id,
    )


def _reserve(
    registry: CommandIdempotencyRegistry,
    *,
    scope: CommandIdempotencyScope,
    action_id: str,
    request_digest: str,
    clock: Callable[[], datetime],
) -> CommandIdempotencyReservationResult:
    now = clock().astimezone(UTC).replace(microsecond=0)
    return registry.reserve(
        scope=scope,
        idempotency_key=action_id,
        request_digest=request_digest,
        selected_provider_id=None,
        invocation_id=None,
        now=_timestamp(now),
        expires_at=_timestamp(now + DOMAIN_RECORD_IDEMPOTENCY_TTL),
    )


def _complete(
    registry: CommandIdempotencyRegistry,
    *,
    reservation: CommandIdempotencyReservationResult,
    scope: CommandIdempotencyScope,
    action_id: str,
    record_id: str,
    event_id: str,
    event_sequence: int,
    clock: Callable[[], datetime],
) -> CommandIdempotencyRecord:
    return registry.complete(
        expected_reservation=reservation.record,
        scope=scope,
        idempotency_key=action_id,
        selected_provider_id=None,
        invocation_id=record_id,
        trace_event_id=event_id,
        trace_event_sequence=event_sequence,
        now=_timestamp(clock().astimezone(UTC).replace(microsecond=0)),
    )


def _fail(
    registry: CommandIdempotencyRegistry,
    *,
    reservation: CommandIdempotencyReservationResult,
    scope: CommandIdempotencyScope,
    action_id: str,
    record_id: str,
    reason: str,
    clock: Callable[[], datetime],
) -> CommandIdempotencyRecord:
    return registry.fail(
        expected_reservation=reservation.record,
        scope=scope,
        idempotency_key=action_id,
        selected_provider_id=None,
        invocation_id=record_id,
        trace_event_id=None,
        trace_event_sequence=None,
        failure_category="domain_record",
        failure_reason=reason,
        now=_timestamp(clock().astimezone(UTC).replace(microsecond=0)),
    )


def _create_version_relations(
    branes: BraneRegistryService,
    *,
    transaction: TransactionScope,
    activated: ActivatedDomainRecordType,
    record_id: str,
    version_id: str,
    content_object_id: str,
    document: Mapping[str, Any],
    reference_targets: Mapping[str, ActivatedDomainRecordType],
    projections: DomainRecordProjectionStore,
    actor_id: str,
) -> None:
    branes.create_relation_in_current_transaction(
        scope=transaction,
        relation_type=activated.declaration.has_version_relation_type,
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
        actor_id=actor_id,
    )
    for reference in activated.declaration.record_references:
        if type(reference) is not DomainRecordReferenceDeclaration:
            continue
        target_id = document.get(reference.field)
        if target_id is None:
            continue
        target = reference_targets.get(reference.field)
        if target is None:
            raise DomainRecordCommandUnavailable(
                "The activated domain-record reference target is unavailable."
            )
        target_row = projections.get(
            declaring_plugin_id=activated.declaring_plugin_id,
            record_type_id=target.declaration.record_type_id,
            record_id=str(target_id),
        )
        target_brane = branes.get_brane(str(target_id))
        if (
            target_row is None
            or target_row.lifecycle_state is not DomainRecordLifecycleState.ACTIVE
            or target_row.declaration_digest != target.declaration_digest
            or target_brane is None
            or target_brane.brane_type != target.declaration.stable_brane_type
        ):
            raise DomainRecordCommandRejected(
                f"domain record reference {reference.field} must identify an active "
                "record from the declared target type."
            )
        branes.create_relation_in_current_transaction(
            scope=transaction,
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
                    target_id=target_row.record_id,
                    position=2,
                ),
            ),
            actor_id=actor_id,
        )
    branes.create_relation_in_current_transaction(
        scope=transaction,
        relation_type=activated.declaration.version_content_relation_type,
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
        actor_id=actor_id,
    )


def _mutation_precondition_failure(
    current: DomainRecordCurrentRow | None,
    *,
    activated: ActivatedDomainRecordType,
    expected_revision: int,
) -> str | None:
    if current is None:
        return "not_found"
    if (
        current.declaration_digest != activated.declaration_digest
        or current.stable_brane_type != activated.declaration.stable_brane_type
        or current.version_brane_type != activated.declaration.version_brane_type
    ):
        raise DomainRecordCommandUnavailable(
            "The domain-record projection does not match its activated declaration."
        )
    if current.lifecycle_state is DomainRecordLifecycleState.TOMBSTONED:
        return "already_tombstoned"
    if current.revision != expected_revision:
        return "revision_conflict"
    return None


def _content_bytes(
    activated: ActivatedDomainRecordType,
    document: Mapping[str, Any],
) -> bytes:
    return canonical_json_bytes(
        {
            "record_schema_id": activated.declaration.record_schema_id,
            "value": document,
        }
    )


def _timestamp(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
