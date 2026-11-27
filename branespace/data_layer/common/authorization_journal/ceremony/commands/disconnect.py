"""Canonical disconnect admission fence and complete local custody retirement."""

from dataclasses import dataclass, replace
from uuid import UUID, uuid5

from branespace.data_layer.common.authorization_journal.ceremony.projection.ceremony_records import (
    _LIFECYCLE,
)
from branespace.data_layer.common.authorization_journal.ceremony.projection.custody import (
    CUSTODY_OBSERVED,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.ports.external_authorizations.ceremonies import AuthorizationCeremonyConflict
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.credentials import (
    BINDING_SCHEMA_ID,
    POINTER_SCHEMA_ID,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.custody_events import (
    custody_intent_digest,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.events import (
    OPERATION_EVENT_SOURCE,
    OPERATION_RESERVED_EVENT,
    OPERATION_SETTLED_EVENT,
    OPERATION_STAGED_EVENT,
    operation_reserved_event,
    operation_settled_event,
    operation_staged_event,
    replay_operation_event,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    bounded_value,
    identity,
    record,
    value_digest,
)

REQUEST_SCHEMA = "connection.authorization.oauth.disconnect.request.v1"
INVENTORY_SCHEMA = "connection.authorization.oauth.disconnect.inventory.v1"
PROOF_SCHEMA = "connection.authorization.oauth.disconnect.proof.v1"
REQUESTED = "kernel.connection_authorization.oauth.disconnect.requested"
RETIRED = "kernel.connection_authorization.oauth.disconnect.retired"
PROVEN = "kernel.connection_authorization.oauth.disconnect.proven"
_BASE = frozenset(("schema_version", "subject_id", "authorization_id", "operation_id"))
_REQUEST_FIELDS = _BASE | {
    "connection_id",
    "expected_authorization_revision",
    "requested_at_epoch_ms",
}
_RETIRE_FIELDS = _BASE | {
    "lease_generation",
    "request_digest",
    "custody_inventory_digest",
    "binding_digest",
    "pointer_digest",
    "expected_binding_revision",
    "binding_revision",
    "expected_pointer_revision",
    "pointer_revision",
}
_PROOF_FIELDS = _BASE | {
    "lease_generation",
    "request_digest",
    "custody_inventory_digest",
    "deletion_evidence_digest",
}


def _base(authorization_id, operation_id):
    return {
        "schema_version": 1,
        "subject_id": str(uuid5(UUID(authorization_id), f"{REQUEST_SCHEMA}:{operation_id}")),
        "authorization_id": authorization_id,
        "operation_id": operation_id,
    }


def _checked(event, fields):
    v = record(bounded_value(event.payload, maximum_bytes=8192), fields)
    identity(v["authorization_id"])
    identity(v["operation_id"])
    if (
        type(v["schema_version"]) is not int
        or (event.source, event.actor_id) != (OPERATION_EVENT_SOURCE, "local.node.operator")
        or any(v[k] != item for k, item in _base(v["authorization_id"], v["operation_id"]).items())
    ):
        raise AuthorizationCeremonyConflict
    for key, item in v.items():
        if (key.endswith("revision") or key in ("lease_generation", "requested_at_epoch_ms")) and (
            type(item) is not int or not 0 <= item < 2**63
        ):
            raise AuthorizationCeremonyConflict
    return v


def inventory_digest(custody):
    """Rolling metadata commitment is bounded per entry, including arbitrarily old generations."""
    result = value_digest(INVENTORY_SCHEMA, None)
    for item in sorted(custody, key=lambda c: c.record["subject_id"]):
        result = value_digest(
            INVENTORY_SCHEMA,
            {
                "previous": result,
                "reservation": item.record,
                "status": item.state.status,
                "revision": item.state.revision,
            },
        )
    return result


@dataclass(frozen=True, slots=True)
class DisconnectSnapshot:
    request: object
    retirement: object = None
    proof: object = None

    @property
    def digest(self):
        return value_digest(REQUEST_SCHEMA, self.request)


class DisconnectReplay:
    def __init__(self, graph):
        self._graph, self.items, self.events = graph, {}, {}

    @property
    def active(self):
        return next((d for d in reversed(tuple(self.items.values())) if d.proof is None), None)

    def request(self, event, *, lifecycle, operations):
        v = _checked(event, _REQUEST_FIELDS)
        initial = next(iter(operations.values()), None)
        if (
            initial is None
            or self.active is not None
            or v["operation_id"] in operations
            or v["operation_id"] in self.items
            or v["connection_id"] != initial.record.payload["connection_id"]
            or type(v["expected_authorization_revision"]) is not int
            or v["expected_authorization_revision"] != lifecycle.revision
            or type(v["requested_at_epoch_ms"]) is not int
            or not 0 < v["requested_at_epoch_ms"] < 2**63
        ):
            raise AuthorizationCeremonyConflict
        self.items[v["operation_id"]] = DisconnectSnapshot(v)
        self.events[v["operation_id"]] = event

    def require_operation(self, operation):
        d = self.active
        if (
            d is None
            or operation.payload["operation_id"] != d.request["operation_id"]
            or operation.payload["request_commitment_digest"] != d.digest
        ):
            raise AuthorizationCeremonyConflict
        return d

    def apply(self, event, *, operation, lease, publications, custody, previous):
        fields = _RETIRE_FIELDS if event.event_type == RETIRED else _PROOF_FIELDS
        v = _checked(event, fields)
        d = self.require_operation(operation.record)
        if (
            operation.state.kind != "disconnect"
            or operation.state.stage != "disconnecting"
            or lease.unresolved
            or (lease.operation_id, lease.generation) != (v["operation_id"], v["lease_generation"])
            or v["request_digest"] != d.digest
        ):
            raise AuthorizationCeremonyConflict
        if event.event_type == RETIRED:
            if (
                d.retirement is not None
                or previous is None
                or previous.event_type != OPERATION_STAGED_EVENT
                or previous.sequence + 1 != event.sequence
                or v != retirement_payload(d, operation, publications, custody)
            ):
                raise AuthorizationCeremonyConflict
            publications.binding = publications.pointer = None
            publications.binding_revision = v["binding_revision"]
            publications.pointer_revision = v["pointer_revision"]
            self.items[v["operation_id"]] = replace(d, retirement=v)
        elif event.event_type == PROVEN:
            if (
                d.retirement is None
                or d.proof is not None
                or any(c.state.status != "proven_deleted" for c in custody)
                or v != proof_payload(d, operation, custody)
            ):
                raise AuthorizationCeremonyConflict
            self.items[v["operation_id"]] = replace(d, proof=v)
        else:
            raise AuthorizationCeremonyConflict

    def require_settlement(self, operation, payload, previous, event):
        d = self.items.get(operation.record.payload["operation_id"])
        if (
            d is None
            or d.proof is None
            or previous is None
            or previous.event_type != PROVEN
            or previous.sequence + 1 != event.sequence
            or payload["settlement_evidence_digest"] != value_digest(PROOF_SCHEMA, d.proof)
        ):
            raise AuthorizationCeremonyConflict

    def finish(self, *, repair):
        for key, d in self.items.items():
            event = self.events[key]
            subject, auth = d.request["subject_id"], d.request["authorization_id"]
            self._graph._brane(subject, REQUEST_SCHEMA, event, repair)
            self._graph._relation(
                subject,
                f"{REQUEST_SCHEMA}.authorization",
                (
                    RelationParticipant("request", RelationTargetType.BRANE, subject, 1),
                    RelationParticipant("authorization", RelationTargetType.BRANE, auth, 2),
                ),
                event,
                repair,
            )
        return tuple(self.items.values())


def retirement_payload(request, operation, current, custody):
    return {
        **_base(
            operation.record.payload["authorization_id"], operation.record.payload["operation_id"]
        ),
        "lease_generation": operation.record.payload["lease_generation"],
        "request_digest": request.digest,
        "custody_inventory_digest": inventory_digest(custody),
        "binding_digest": None
        if current.binding is None
        else value_digest(BINDING_SCHEMA_ID, current.binding),
        "pointer_digest": None
        if current.pointer is None
        else value_digest(POINTER_SCHEMA_ID, current.pointer),
        "expected_binding_revision": current.binding_revision,
        "binding_revision": current.binding_revision + 1,
        "expected_pointer_revision": current.pointer_revision,
        "pointer_revision": current.pointer_revision + 1,
    }


def proof_payload(request, operation, custody):
    return {
        **_base(
            operation.record.payload["authorization_id"], operation.record.payload["operation_id"]
        ),
        "lease_generation": operation.record.payload["lease_generation"],
        "request_digest": request.digest,
        "custody_inventory_digest": request.retirement["custody_inventory_digest"],
        "deletion_evidence_digest": value_digest(
            PROOF_SCHEMA,
            {
                "retirement": request.retirement,
                "deleted_inventory": inventory_digest(custody),
            },
        ),
    }


def request_disconnect(
    journal, *, scope, expected, operation_id, requested_at_epoch_ms, require_operator
):
    with journal._mutation(scope):
        current = journal._read(expected.authorization_id)[0]
        if (
            current != expected
            or journal._run_callback(scope, require_operator, current, scope) is not None
        ):
            raise AuthorizationCeremonyConflict
        if current.disconnect_requested or current.lifecycle.state == "disconnected":
            return current
        payload = {
            **_base(current.authorization_id, operation_id),
            "connection_id": current.operations[0].record.payload["connection_id"],
            "expected_authorization_revision": current.lifecycle.revision,
            "requested_at_epoch_ms": requested_at_epoch_ms,
        }
        journal._append(REQUESTED, payload)
        return journal._read(current.authorization_id, repair=True)[0]


def reserve_disconnect(journal, *, scope, expected, operation, require_owner):
    return _reserve_disconnect(
        journal,
        scope=scope,
        expected=expected,
        operation=operation,
        require_owner=require_owner,
        complete_inventory=True,
    )


def _reserve_disconnect_owned(journal, *, scope, expected, operation, require_owner):
    return _reserve_disconnect(
        journal,
        scope=scope,
        expected=expected,
        operation=operation,
        require_owner=require_owner,
        complete_inventory=True,
    )


def _reserve_disconnect(journal, *, scope, expected, operation, require_owner, complete_inventory):
    with journal._mutation(scope):
        owner, current, callback_current = _disconnect_inputs(
            journal, expected, complete_inventory=complete_inventory
        )
        if (
            current != expected
            or journal._run_callback(scope, require_owner, callback_current, scope) is not None
        ):
            raise AuthorizationCeremonyConflict
        journal._require_slot(operation, current)
        request = current.disconnects[-1]
        if operation.payload["request_commitment_digest"] != request.digest:
            raise AuthorizationCeremonyConflict
        payload = operation_reserved_event(operation)
        journal._append(OPERATION_RESERVED_EVENT, payload)
        reserved = replay_operation_event(None, OPERATION_RESERVED_EVENT, payload)
        staged = operation_staged_event(
            reserved, successor="disconnecting", commitment_digest=request.digest
        )
        journal._append(OPERATION_STAGED_EVENT, staged)
        journal._append(RETIRED, retirement_payload(request, reserved, current, current.custody))
        for item in current.custody:
            if item.state.status in ("proven_deleted", "deletion_pending"):
                continue
            successor = item.state.observe(expected=item.state, successor="deletion_pending")
            journal._append(
                CUSTODY_OBSERVED,
                {
                    **item.record,
                    "operation_id": operation.payload["operation_id"],
                    "lease_generation": operation.payload["lease_generation"],
                    "revision": successor.revision,
                    "expected_revision": item.state.revision,
                    "from_status": item.state.status,
                    "to_status": "deletion_pending",
                    "evidence_digest": custody_intent_digest(item.record, "deletion_pending"),
                },
            )
        return (
            journal._read(current.authorization_id, repair=True)[0]
            if owner is None
            else owner._confirm_disconnect_inventory(current.authorization_id)
        )


def settle_disconnect(journal, *, scope, expected, require_owner):
    return _settle_disconnect(
        journal,
        scope=scope,
        expected=expected,
        require_owner=require_owner,
        complete_inventory=True,
    )


def _settle_disconnect_owned(journal, *, scope, expected, require_owner):
    return _settle_disconnect(
        journal,
        scope=scope,
        expected=expected,
        require_owner=require_owner,
        complete_inventory=True,
    )


def _settle_disconnect(journal, *, scope, expected, require_owner, complete_inventory):
    with journal._mutation(scope):
        owner, current, callback_current = _disconnect_inputs(
            journal, expected, complete_inventory=complete_inventory
        )
        if (
            current != expected
            or journal._run_callback(scope, require_owner, callback_current, scope) is not None
        ):
            raise AuthorizationCeremonyConflict
        operation = next(
            o
            for o in current.operations
            if o.record.payload["operation_id"] == current.lease.operation_id
        )
        if operation.state.kind != "disconnect" or any(
            c.state.status != "proven_deleted" for c in current.custody
        ):
            raise AuthorizationCeremonyConflict
        proof = proof_payload(current.disconnects[-1], operation, current.custody)
        journal._append(PROVEN, proof)
        journal._append(
            OPERATION_SETTLED_EVENT,
            operation_settled_event(
                operation,
                outcome="succeeded",
                diagnostic_code="credentials_removed",
                evidence_digest=value_digest(PROOF_SCHEMA, proof),
            ),
        )
        journal._append(
            _LIFECYCLE,
            journal._lifecycle_event(
                current,
                operation,
                current.lifecycle.disconnect(expected=current.lifecycle),
                "credentials_removed",
            ),
        )
        return (
            journal._read(current.authorization_id)[0]
            if owner is None
            else owner._confirm_disconnect_inventory(current.authorization_id)
        )


def _disconnect_inputs(journal, expected, *, complete_inventory):
    from branespace.data_layer.common.transactions.observations import detached

    # Eligibility precedes acquisition. Custom stores retain both their original
    # callback object and full repair behavior; no failure selects a fallback.
    ordinary = getattr(journal, "_ordinary_reader", None)
    owner = (
        journal._projection
        if complete_inventory and ordinary is not None and ordinary(_history=True)
        else None
    )
    if owner is None:
        current = journal._read(expected.authorization_id)[0]
        return None, current, current
    current = owner._disconnect_inventory(expected.authorization_id)
    # A callback never receives a reference into the private reducer or the
    # command's own inputs, including mutable backing under frozen DTOs.
    return owner, current, detached(current)
