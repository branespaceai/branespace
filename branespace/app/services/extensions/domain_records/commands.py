from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from branespace.app.services.extensions.domain_records.authority import (
    require_expected_local_domain_record_authority,
)
from branespace.app.services.extensions.domain_records.catalog import (
    ActivatedDomainRecordType,
    DomainRecordCatalogUnavailable,
    list_activated_domain_record_types,
)
from branespace.app.services.extensions.domain_records.dtos import DomainRecordMutationResult
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.data_layer.sqlite.database.manager import (
    DatabaseConnection,
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.domain_records.store import (
    DomainRecordCurrentRow,
    DomainRecordLifecycleState,
    DomainRecordProjectionConflict,
    SQLiteDomainRecordProjectionStore,
)
from branespace.data_layer.sqlite.governance.command_idempotency.store import (
    SQLiteCommandIdempotencyRegistry,
)
from branespace.data_layer.sqlite.serialization.json_codec import encode_canonical_json
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.domain_records import (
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
from branespace.kernel.ports.substrate.transactions import (
    TransactionOutcomeUnknownError,
    TransactionScope,
)
from branespace.kernel.services.branes.service import BraneRegistryService

DOMAIN_RECORD_CREATE_COMMAND = "domain.record.create"
DOMAIN_RECORD_REPLACE_COMMAND = "domain.record.replace"
DOMAIN_RECORD_TOMBSTONE_COMMAND = "domain.record.tombstone"
DOMAIN_RECORD_EVENT_SOURCE = "kernel.domain_records"
DOMAIN_RECORD_ACTOR_ID = "local.node.operator"
DOMAIN_RECORD_IDEMPOTENCY_TTL = timedelta(hours=24)

_KNOWN_FAILURES = frozenset(("not_found", "revision_conflict", "already_tombstoned"))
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
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> DomainRecordMutationResult:
    activated, reference_targets, action_id = _preflight(
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
        declaring_plugin_id=declaring_plugin_id,
        record_type_id=record_type_id,
        declaration_digest=declaration_digest,
        action_id=action_id,
        idempotency_key=idempotency_key,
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
        authority_scope=authority_scope,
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
    connection = connect_existing_database(database_path(app_home))
    try:
        uow, events, branes, projections, idempotency = _transaction_services(connection)
        try:
            with uow.transaction() as transaction:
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
                stored = LocalObjectStore(root=app_home / "objects").put(content)
                stable = branes.create_brane_in_current_transaction(
                    scope=transaction,
                    brane_type=activated.declaration.stable_brane_type,
                    actor_id=DOMAIN_RECORD_ACTOR_ID,
                )
                version = branes.create_brane_in_current_transaction(
                    scope=transaction,
                    brane_type=activated.declaration.version_brane_type,
                    actor_id=DOMAIN_RECORD_ACTOR_ID,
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
                )
                event = events.append(
                    event_type=activated.declaration.created_event_type,
                    actor_id=DOMAIN_RECORD_ACTOR_ID,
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
        except TransactionOutcomeUnknownError as exc:
            raise DomainRecordCommandOutcomeUnknown(
                "Domain-record create outcome is unknown; inspect the action before retrying."
            ) from exc
    finally:
        connection.close()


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
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> DomainRecordMutationResult:
    plugin_source_roots = tuple(plugin_source_roots)
    activated, reference_targets, action_id = _preflight(
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
        declaring_plugin_id=declaring_plugin_id,
        record_type_id=record_type_id,
        declaration_digest=declaration_digest,
        action_id=action_id,
        idempotency_key=idempotency_key,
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
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> DomainRecordMutationResult:
    activated, _reference_targets, action_id = _preflight(
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
        declaring_plugin_id=declaring_plugin_id,
        record_type_id=record_type_id,
        declaration_digest=declaration_digest,
        action_id=action_id,
        idempotency_key=idempotency_key,
    )
    record_id = validate_domain_record_uuid("record_id", record_id)
    expected_revision = validate_domain_record_revision(
        expected_revision,
        field_name="expected_revision",
    )
    return _mutate_existing(
        kind="tombstone",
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
) -> DomainRecordMutationResult:
    command_name = (
        DOMAIN_RECORD_REPLACE_COMMAND if kind == "replace" else DOMAIN_RECORD_TOMBSTONE_COMMAND
    )
    scope = _scope(
        command_name=command_name,
        authority_scope=authority_scope,
        activated=activated,
    )
    digest = command_idempotency_request_digest(scope=scope, payload=request_payload)
    connection = connect_existing_database(database_path(app_home))
    try:
        uow, events, branes, projections, idempotency = _transaction_services(connection)
        try:
            with uow.transaction() as transaction:
                # BEGIN IMMEDIATE holds settings writes until this mutation commits.
                require_expected_local_domain_record_authority(
                    app_home=app_home,
                    plugin_source_roots=plugin_source_roots,
                    declaring_plugin_id=activated.declaring_plugin_id,
                    expected_authority=expected_authority,
                )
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
                    content_object_id = (
                        LocalObjectStore(root=app_home / "objects").put(content).object_id.value
                    )
                    version = branes.create_brane_in_current_transaction(
                        scope=transaction,
                        brane_type=activated.declaration.version_brane_type,
                        actor_id=DOMAIN_RECORD_ACTOR_ID,
                    )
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
                    )
                    next_revision = expected_revision + 1
                    event_type = activated.declaration.replaced_event_type
                    event = events.append(
                        event_type=event_type,
                        actor_id=DOMAIN_RECORD_ACTOR_ID,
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
                    result_state = "updated"
                else:
                    event = events.append(
                        event_type=activated.declaration.tombstoned_event_type,
                        actor_id=DOMAIN_RECORD_ACTOR_ID,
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
        except TransactionOutcomeUnknownError as exc:
            raise DomainRecordCommandOutcomeUnknown(
                "Domain-record mutation outcome is unknown; inspect the action before retrying."
            ) from exc
    finally:
        connection.close()


def _preflight(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    declaring_plugin_id: str,
    record_type_id: str,
    declaration_digest: str,
    action_id: str,
    idempotency_key: str,
) -> tuple[
    ActivatedDomainRecordType,
    Mapping[str, ActivatedDomainRecordType],
    str,
]:
    try:
        catalog = list_activated_domain_record_types(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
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


def _transaction_services(
    connection: DatabaseConnection,
) -> tuple[
    SQLiteUnitOfWork,
    SQLiteEventStore,
    BraneRegistryService,
    SQLiteDomainRecordProjectionStore,
    SQLiteCommandIdempotencyRegistry,
]:
    uow = SQLiteUnitOfWork(connection)
    events = SQLiteEventStore(connection)
    branes = BraneRegistryService(
        branes=SQLiteBraneStore(connection),
        relations=SQLiteRelationStore(connection),
        events=events,
        transactions=uow,
    )
    return (
        uow,
        events,
        branes,
        SQLiteDomainRecordProjectionStore(connection),
        SQLiteCommandIdempotencyRegistry(connection),
    )


def _scope(
    *,
    command_name: str,
    authority_scope: str,
    activated: ActivatedDomainRecordType,
) -> CommandIdempotencyScope:
    return CommandIdempotencyScope(
        command_name=command_name,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        authority_scope=authority_scope,
        caller_plugin_id=activated.declaring_plugin_id,
        capability_name=activated.declaration.record_type_id,
    )


def _reserve(
    registry: SQLiteCommandIdempotencyRegistry,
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
    registry: SQLiteCommandIdempotencyRegistry,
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
    registry: SQLiteCommandIdempotencyRegistry,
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
    projections: SQLiteDomainRecordProjectionStore,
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
        actor_id=DOMAIN_RECORD_ACTOR_ID,
    )
    for reference in activated.declaration.record_references:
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
            actor_id=DOMAIN_RECORD_ACTOR_ID,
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
        actor_id=DOMAIN_RECORD_ACTOR_ID,
    )


def _lifecycle_payload(
    *,
    activated: ActivatedDomainRecordType,
    action_id: str,
    record_id: str,
    revision: int,
    version_id: str,
    content_object_id: str,
) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "declaring_plugin_id": activated.declaring_plugin_id,
        "record_type_id": activated.declaration.record_type_id,
        "declaration_digest": activated.declaration_digest,
        "action_id": action_id,
        "record_id": record_id,
        "revision": revision,
        "version_brane_id": version_id,
        "content_object_id": content_object_id,
    }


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


def _duplicate_result(
    reservation: CommandIdempotencyReservationResult,
    *,
    activated: ActivatedDomainRecordType,
    action_id: str,
    events: SQLiteEventStore,
    projections: SQLiteDomainRecordProjectionStore,
) -> DomainRecordMutationResult:
    record = reservation.record
    if reservation.state is CommandIdempotencyReservationState.CONFLICT:
        state = "idempotency_conflict"
    elif reservation.state is CommandIdempotencyReservationState.DUPLICATE_IN_PROGRESS:
        state = "duplicate_in_progress"
    elif reservation.state is CommandIdempotencyReservationState.DUPLICATE_FAILED:
        state = (
            record.failure_reason
            if record.failure_reason in _KNOWN_FAILURES
            else "duplicate_failed"
        )
    else:
        state = "duplicate_completed"
    revision: int | None = None
    lifecycle_state: str | None = None
    corpus_revision: int | None = None
    if record.invocation_id is not None:
        current = projections.get(
            declaring_plugin_id=activated.declaring_plugin_id,
            record_type_id=activated.declaration.record_type_id,
            record_id=record.invocation_id,
        )
        if current is not None:
            revision = current.revision
            lifecycle_state = current.lifecycle_state.value
            corpus_revision, _ = projections.corpus_revision()
    if record.trace_event_id is not None:
        event = events.get_event(record.trace_event_id)
        if event is not None:
            if type(event.payload.get("revision")) is int:
                revision = event.payload["revision"]
            if event.event_type == activated.declaration.tombstoned_event_type:
                lifecycle_state = DomainRecordLifecycleState.TOMBSTONED.value
            elif event.event_type in {
                activated.declaration.created_event_type,
                activated.declaration.replaced_event_type,
            }:
                lifecycle_state = DomainRecordLifecycleState.ACTIVE.value
    return DomainRecordMutationResult(
        declaring_plugin_id=activated.declaring_plugin_id,
        record_type_id=activated.declaration.record_type_id,
        declaration_digest=activated.declaration_digest,
        action_id=action_id,
        result_state=state,
        record_id=record.invocation_id,
        revision=revision,
        lifecycle_state=lifecycle_state,
        corpus_revision=corpus_revision,
        replayed=True,
    )


def _success_result(
    *,
    activated: ActivatedDomainRecordType,
    action_id: str,
    state: str,
    row: DomainRecordCurrentRow,
    corpus_revision: int,
) -> DomainRecordMutationResult:
    return DomainRecordMutationResult(
        declaring_plugin_id=activated.declaring_plugin_id,
        record_type_id=activated.declaration.record_type_id,
        declaration_digest=activated.declaration_digest,
        action_id=action_id,
        result_state=state,
        record_id=row.record_id,
        revision=row.revision,
        lifecycle_state=row.lifecycle_state.value,
        corpus_revision=corpus_revision,
        replayed=False,
    )


def _known_failure_result(
    *,
    activated: ActivatedDomainRecordType,
    action_id: str,
    state: str,
    record_id: str,
    revision: int | None,
    lifecycle_state: str | None,
) -> DomainRecordMutationResult:
    return DomainRecordMutationResult(
        declaring_plugin_id=activated.declaring_plugin_id,
        record_type_id=activated.declaration.record_type_id,
        declaration_digest=activated.declaration_digest,
        action_id=action_id,
        result_state=state,
        record_id=record_id,
        revision=revision,
        lifecycle_state=lifecycle_state,
        corpus_revision=None,
        replayed=False,
    )


def _content_bytes(
    activated: ActivatedDomainRecordType,
    document: Mapping[str, Any],
) -> bytes:
    return encode_canonical_json(
        {
            "record_schema_id": activated.declaration.record_schema_id,
            "value": document,
        }
    ).encode("utf-8")


def _timestamp(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
