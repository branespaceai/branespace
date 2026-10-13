"""Managed private material in the caller's current namespace transaction."""

import hashlib

from branespace.app.services.governance.local_access.http_setup import (
    IDEMPOTENCY_TTL,
    timestamp_string,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecordState,
    CommandIdempotencyReservationState,
    CommandIdempotencyScope,
    command_idempotency_request_digest,
)
from branespace.kernel.domain.governance.commands import CommandDescriptor, CommandRequest
from branespace.kernel.domain.substrate.branes import RelationTargetType
from branespace.kernel.domain.substrate.objects import ObjectId, ObjectStoreIntegrityError
from branespace.kernel.ports.governance.managed_access import ManagedEndpointError
from branespace.kernel.services.branes.resource_ownership import record_resource_ownership
from branespace.kernel.services.branes.service import BraneRegistryService
from branespace.kernel.services.commands import CommandPolicy

from .commands import ARTIFACT_IMPORT_COMMAND, MAX_ARTIFACT_CONTENT_BYTES
from .graph import require_owned_artifact_version
from .publication import (
    CORE_ARTIFACT_HAS_CONTENT_OBJECT_RELATION_TYPE,
    CORE_ARTIFACT_HAS_VERSION_RELATION_TYPE,
    record_artifact_graph_in_current_transaction,
)

_POLICY = CommandPolicy(
    descriptors=(CommandDescriptor(ARTIFACT_IMPORT_COMMAND, ("managed.http",)),)
)


def import_private_artifact(
    *,
    session,
    scope,
    principal,
    stamp,
    objects,
    now,
    operation_id,
    content,
    display_name,
    media_type,
):
    """Inputs are validated by composition; receipt and graph commit together.

    Object publication remains subordinate to canonical graph commit. An object
    left by a failed transaction is not an imported artifact or a readable grant.
    """
    _POLICY.require_allowed(
        CommandRequest(ARTIFACT_IMPORT_COMMAND, "managed.http", actor_id=principal.principal_id)
    )
    session.require_participants(scope)
    session.ownership.require_private_scope(principal)
    receipt_scope = _receipt_scope(principal, stamp)
    content_id = ObjectId.from_bytes(content).value
    digest = command_idempotency_request_digest(
        scope=receipt_scope,
        payload={
            "content_object_id": content_id,
            "content_size_bytes": len(content),
            "display_name_sha256": hashlib.sha256(display_name.encode("utf-8")).hexdigest(),
            "media_type": media_type,
        },
    )
    timestamp = timestamp_string(now)
    reservation = session.idempotency.reserve(
        scope=receipt_scope,
        idempotency_key=operation_id,
        request_digest=digest,
        selected_provider_id=None,
        invocation_id=None,
        now=timestamp,
        expires_at=timestamp_string(now + IDEMPOTENCY_TTL),
    )
    if reservation.state is CommandIdempotencyReservationState.CONFLICT:
        raise ManagedEndpointError("conflict")
    if reservation.state is CommandIdempotencyReservationState.DUPLICATE_COMPLETED:
        record = _receipt_artifact(session, principal, objects, reservation.record)
        if (record["content_object_id"], record["content_size_bytes"]) != (
            content_id,
            len(content),
        ):
            raise ManagedEndpointError("unavailable")
        return {"artifact": record, "duplicate": True}
    if reservation.state is not CommandIdempotencyReservationState.RESERVED:
        raise ManagedEndpointError("outcome_unknown")
    stored = objects.put(content)
    registry = BraneRegistryService(
        branes=session.branes,
        relations=session.relations,
        events=session.events,
        transactions=session.transactions,
    )
    graph = record_artifact_graph_in_current_transaction(
        registry=registry, scope=scope, stored_object=stored, actor_id=principal.principal_id
    )
    record_resource_ownership(
        registry=registry,
        ownership=session.ownership,
        transaction_scope=scope,
        principal_scope=principal,
        resource_id=graph.artifact.id,
        actor_id=principal.principal_id,
    )
    event = session.events.get_event(graph.artifact.source_event_id)
    if event is None:
        raise ManagedEndpointError("unavailable")
    session.idempotency.complete(
        expected_reservation=reservation.record,
        scope=receipt_scope,
        idempotency_key=operation_id,
        selected_provider_id=None,
        invocation_id=graph.artifact.id,
        trace_event_id=event.id,
        trace_event_sequence=event.sequence,
        now=timestamp,
    )
    return {
        "artifact": {
            "artifact_id": graph.artifact.id,
            "version_id": graph.version.id,
            "content_object_id": stored.object_id.value,
            "content_size_bytes": stored.size_bytes,
        },
        "duplicate": False,
    }


def inspect_private_import(*, session, scope, principal, stamp, objects, operation_id):
    session.require_participants(scope)
    session.ownership.require_private_scope(principal)
    record = session.idempotency.get(
        scope=_receipt_scope(principal, stamp), idempotency_key=operation_id
    )
    artifact = None
    if record is not None and record.state is CommandIdempotencyRecordState.COMPLETED:
        artifact = _receipt_artifact(session, principal, objects, record)
    return {
        "operation_id": operation_id,
        "state": "confirmed" if artifact is not None else "unresolved",
        "artifact": artifact,
    }


def read_private_artifact(*, session, scope, principal, objects, artifact_id, version_id):
    session.require_participants(scope)
    record = _artifact(session, principal, objects, artifact_id, version_id)
    content = objects.get_bounded(
        ObjectId(record["content_object_id"]), max_bytes=record["content_size_bytes"]
    )
    if content is None or len(content) != record["content_size_bytes"]:
        raise ObjectStoreIntegrityError("Private artifact content changed.")
    return content


def _artifact(session, principal, objects, artifact_id, version_id):
    # Ownership comes before graph traversal, metadata probes or byte access.
    session.ownership.require_private_scope(principal)
    if session.ownership.get_owned(artifact_id, principal) is None:
        raise ManagedEndpointError("not_found")
    relation = _one_relation(session, version_id, CORE_ARTIFACT_HAS_CONTENT_OBJECT_RELATION_TYPE)
    content = tuple(
        value.target_id
        for value in relation.participants
        if value.role == "content" and value.target_type is RelationTargetType.OBJECT
    )
    if len(content) != 1:
        raise ManagedEndpointError("unavailable")
    require_owned_artifact_version(
        session,
        principal,
        artifact_id=artifact_id,
        version_id=version_id,
        content_object_id=content[0],
    )
    metadata = objects.inspect_metadata(ObjectId(content[0]))
    if metadata.size_bytes > MAX_ARTIFACT_CONTENT_BYTES:
        raise ManagedEndpointError("unavailable")
    return {
        "artifact_id": artifact_id,
        "version_id": version_id,
        "content_object_id": content[0],
        "content_size_bytes": metadata.size_bytes,
    }


def _receipt_artifact(session, principal, objects, receipt):
    identity = receipt.invocation_id
    if identity is None or session.ownership.get_owned(identity, principal) is None:
        raise ManagedEndpointError("unavailable")
    artifact = session.branes.get_brane(identity)
    event = None if artifact is None else session.events.get_event(artifact.source_event_id)
    if event is None or (event.id, event.sequence) != (
        receipt.trace_event_id,
        receipt.trace_event_sequence,
    ):
        raise ManagedEndpointError("unavailable")
    relation = _one_relation(session, identity, CORE_ARTIFACT_HAS_VERSION_RELATION_TYPE)
    versions = tuple(
        value.target_id
        for value in relation.participants
        if value.role == "version" and value.target_type is RelationTargetType.BRANE
    )
    if len(versions) != 1:
        raise ManagedEndpointError("unavailable")
    return _artifact(session, principal, objects, identity, versions[0])


def _one_relation(session, target, relation_type):
    values = session.relations.list_relations_for_target_by_types(
        target_type="brane", target_id=target, relation_types=(relation_type,), limit=2
    )
    if len(values) != 1:
        raise ManagedEndpointError("unavailable")
    return values[0]


def _receipt_scope(principal, stamp):
    return CommandIdempotencyScope(
        command_name=ARTIFACT_IMPORT_COMMAND,
        command_origin="managed.http",
        authority_scope=(
            f"managed:{stamp.store_id}:{stamp.history_id}"
            f"|principal={principal.principal_id}|space={principal.private_space_id}"
        ),
        profile_namespace="artifact.private.v1",
    )
