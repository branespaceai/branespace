"""Validate the current storage identity, revision and canonical receipt evidence."""

from dataclasses import dataclass, field
from uuid import UUID, uuid5

from branespace.kernel.domain.extensions.preparation_changes import ProfilePreparationChangeCursor
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.storage import (
    CORE_ANCHOR_BRANE_TYPE,
    CORE_ANCHOR_ENROLLED_EVENT,
    CORE_ANCHOR_RELATION,
    CORE_HISTORY_BRANE_TYPE,
    CORE_HISTORY_RELATION,
    CORE_HISTORY_TRANSITION_EVENT,
    CORE_PROVIDER_ADMITTED_EVENT,
    CORE_STORE_BRANE_TYPE,
    CORE_STORE_EVENT_SOURCE,
    CORE_STORE_INITIALIZED_EVENT,
    CoreAnchorEnrollment,
    CoreHistoryAdmission,
    CoreHistoryTransition,
    CoreStorageRevision,
    CoreStorageUnavailable,
    CoreStoreIdentity,
    storage_payload_digest,
)
from branespace.kernel.services.branes.identity_facts import require_brane_fact


@dataclass(frozen=True, slots=True)
class StorageReceiptEvidence:
    receipt: object
    brane: object
    creation: object
    relation: object
    relation_count: int


@dataclass(frozen=True, slots=True)
class CurrentAdmissionEvidence:
    identity: CoreStoreIdentity
    initialization: object
    store_brane: object
    store_creation: object
    anchors: tuple
    transitions: tuple
    anchor_receipt: StorageReceiptEvidence | None
    history_receipt: StorageReceiptEvidence | None
    backup: object
    provider: object
    head: tuple
    cursor_event: object
    runtime_changed: bool


@dataclass(frozen=True, slots=True)
class CurrentStorageObservation:
    history: CoreHistoryAdmission
    revision: CoreStorageRevision | None
    cursor: ProfilePreparationChangeCursor
    schema_revision: int | None = None
    # Ancillary rows from the same physical SELECT. A confirmation compares
    # the governing admission and cursor independently of these optional facts.
    visit_heads: tuple[int | None, bool] | None = field(default=None, compare=False)
    visit_clock: tuple | None = field(default=None, compare=False)
    visit_runtime: ProfilePreparationChangeCursor | None = field(default=None, compare=False)
    visit_profile: ProfilePreparationChangeCursor | None = field(default=None, compare=False)
    work_signal: object | None = field(default=None, compare=False)
    receipt_expiry: tuple[str, bool] | None = field(default=None, compare=False)
    private_session: tuple | None = field(default=None, compare=False, repr=False)
    model_preset: tuple | None = field(default=None, compare=False, repr=False)
    route_rows: tuple | None = field(default=None, compare=False, repr=False)
    input_rows: tuple | None = field(default=None, compare=False, repr=False)
    worker_candidates: tuple | None = field(default=None, compare=False, repr=False)
    selection_history: tuple | None = field(default=None, compare=False, repr=False)
    tool_readback: object | None = field(default=None, compare=False, repr=False)
    grant_heads: tuple = field(default=(), compare=False, repr=False)


def _canonical(event, kind):
    if (
        event is None
        or event.event_type != kind
        or event.source != CORE_STORE_EVENT_SOURCE
        or event.actor_id != "local.node.operator"
    ):
        raise CoreStorageUnavailable("Current storage evidence has invalid provenance.")


def _history_value(event):
    _canonical(event, CORE_HISTORY_TRANSITION_EVENT)
    return CoreHistoryTransition.from_payload(event.payload)


def _receipt(evidence, event, value, receipt_id, kind, brane_type, relation_type):
    if type(evidence) is not StorageReceiptEvidence:
        raise ValueError
    if dict(evidence.receipt) != {
        "receipt_id": receipt_id,
        "kind": kind,
        "source_event_id": event.id,
        "payload_digest": storage_payload_digest(value.to_payload()),
    }:
        raise ValueError
    require_brane_fact(evidence.brane, evidence.creation, brane_type=brane_type)
    if (
        evidence.brane.id != receipt_id
        or evidence.creation.actor_id != "local.node.operator"
        or evidence.creation.sequence >= event.sequence
        or evidence.relation_count != 1
        or evidence.relation is None
    ):
        raise ValueError
    relation = evidence.relation
    if (
        relation.id != str(uuid5(UUID(receipt_id), "branespace.core-storage-receipt-owner.v1"))
        or relation.relation_type != relation_type
        or relation.source_event_id != event.id
        or relation.weight != 1.0
        or relation.schema_version != 1
        or relation.participants
        != (
            RelationParticipant("store", RelationTargetType.BRANE, value.identity.store_id, 1),
            RelationParticipant("receipt", RelationTargetType.BRANE, receipt_id, 2),
        )
    ):
        raise ValueError
    return evidence.creation.sequence


def _current_history(facts):
    identity = facts.identity
    if len(facts.anchors) > 1 or len(facts.transitions) > 2:
        raise ValueError
    if not facts.anchors:
        if (
            facts.transitions
            or facts.anchor_receipt is not None
            or facts.history_receipt is not None
        ):
            raise ValueError
        return CoreHistoryAdmission(identity, identity.history_id)
    event = facts.anchors[0]
    _canonical(event, CORE_ANCHOR_ENROLLED_EVENT)
    anchor = CoreAnchorEnrollment(
        CoreStoreIdentity(**event.payload["identity"]),
        event.payload["anchor_id"],
        event.payload["anchor_digest"],
    )
    if (
        anchor.identity != identity
        or anchor.to_payload() != event.payload
        or event.sequence <= facts.initialization.sequence
    ):
        raise ValueError
    _receipt(
        facts.anchor_receipt,
        event,
        anchor,
        anchor.anchor_id,
        "anchor",
        CORE_ANCHOR_BRANE_TYPE,
        CORE_ANCHOR_RELATION,
    )
    if not facts.transitions:
        if facts.history_receipt is not None:
            raise ValueError
        return CoreHistoryAdmission(
            identity,
            identity.history_id,
            anchor_id=anchor.anchor_id,
            anchor_digest=anchor.anchor_digest,
        )
    current = facts.transitions[0]
    value = _history_value(current)
    if value.identity != identity or (value.anchor_id, value.anchor_digest) != (
        anchor.anchor_id,
        anchor.anchor_digest,
    ):
        raise ValueError
    created = _receipt(
        facts.history_receipt,
        current,
        value,
        value.history_id,
        "history",
        CORE_HISTORY_BRANE_TYPE,
        CORE_HISTORY_RELATION,
    )
    previous = identity.history_id
    if len(facts.transitions) == 2:
        predecessor_event = facts.transitions[1]
        predecessor = _history_value(predecessor_event)
        if (
            predecessor.identity != identity
            or (predecessor.anchor_id, predecessor.anchor_digest)
            != (anchor.anchor_id, anchor.anchor_digest)
            or not event.sequence < predecessor_event.sequence < current.sequence
        ):
            raise ValueError
        previous = predecessor.history_id
    if (
        value.backup_history_id != previous
        or facts.backup is None
        or facts.backup.id != value.backup_event_id
        or facts.backup.sequence != value.backup_event_sequence
        or not event.sequence <= facts.backup.sequence < created
        or len(facts.transitions) == 2
        and facts.transitions[1].sequence > facts.backup.sequence
    ):
        raise ValueError
    return value.admission(current.id, current.sequence)


def _current_revision(event, expected, identity):
    if expected is None:
        return
    if type(expected) is not CoreStorageRevision or expected.identity != identity:
        raise ValueError
    if event is None:
        if expected.revision != 1:
            raise ValueError
        return
    if event.event_type == CORE_HISTORY_TRANSITION_EVENT:
        transition = _history_value(event)
        if transition.identity != identity or transition.recovery is None:
            raise ValueError
        actual = transition.recovery.target
    else:
        _canonical(event, CORE_PROVIDER_ADMITTED_EVENT)
        value = event.payload
        if set(value) != {
            "identity",
            "revision",
            "artifact_digest",
            "binding_digest",
            "previous_binding_digest",
            "migration_digest",
        }:
            raise ValueError
        actual = CoreStorageRevision(
            CoreStoreIdentity(**value["identity"]),
            value["revision"],
            value["artifact_digest"],
            value["binding_digest"],
        )
        if actual.revision <= 1:
            raise ValueError
        # These remain protocol digests even though history audit owns the chain.
        CoreStoreIdentity(
            identity.store_id,
            identity.history_id,
            identity.initialization_id,
            value["migration_digest"],
        )
        CoreStoreIdentity(
            identity.store_id,
            identity.history_id,
            identity.initialization_id,
            value["previous_binding_digest"],
        )
    if actual != expected:
        raise ValueError


def validate_current_admission(
    facts,
    *,
    expected_identity=None,
    expected_revision=None,
    expected_history=None,
    cursor=None,
    schema_revision=None,
):
    """Check supplied current facts only; neither SQL nor mutable authority is retained."""
    try:
        if (
            type(facts) is not CurrentAdmissionEvidence
            or type(facts.identity) is not CoreStoreIdentity
            or schema_revision is not None
            and (type(schema_revision) is not int or not 1 <= schema_revision < 2**63)
        ):
            raise ValueError
        identity = facts.identity
        if expected_identity is not None and identity != expected_identity:
            raise ValueError
        _canonical(facts.initialization, CORE_STORE_INITIALIZED_EVENT)
        if facts.initialization.payload != identity.to_payload():
            raise ValueError
        require_brane_fact(
            facts.store_brane, facts.store_creation, brane_type=CORE_STORE_BRANE_TYPE
        )
        if (
            facts.store_brane.id != identity.store_id
            or facts.store_creation.actor_id != "local.node.operator"
            or facts.store_creation.sequence >= facts.initialization.sequence
        ):
            raise ValueError
        history = _current_history(facts)
        if expected_history is None:
            if history.anchor_id is not None:
                raise ValueError
        elif type(expected_history) is not CoreHistoryAdmission or history != expected_history:
            raise ValueError
        _current_revision(facts.provider, expected_revision, identity)
        if facts.provider is not None and facts.provider.sequence <= facts.initialization.sequence:
            raise ValueError
        head = facts.head
        if (
            type(head) is not tuple
            or len(head) != 4
            or type(head[0]) is not int
            or not 1 <= head[0] < 2**63
            or any(type(value) is not str or not value for value in head[1:])
            or type(facts.runtime_changed) is not bool
        ):
            raise ValueError
        if cursor is not None:
            if (
                type(cursor) is not ProfilePreparationChangeCursor
                or (cursor.store_id, cursor.history_id) != (identity.store_id, history.history_id)
                or type(cursor.sequence) is not int
                or not 0 <= cursor.sequence <= head[0]
            ):
                raise ValueError
            actual = facts.cursor_event
            if cursor.sequence == 0:
                if (cursor.event_id, cursor.event_type, cursor.event_source) != (None, None, None):
                    raise ValueError
            elif actual is None or (
                actual.sequence,
                actual.id,
                actual.event_type,
                actual.source,
            ) != (cursor.sequence, cursor.event_id, cursor.event_type, cursor.event_source):
                raise ValueError
            if facts.runtime_changed:
                raise ValueError
        return CurrentStorageObservation(
            history,
            expected_revision,
            ProfilePreparationChangeCursor(identity.store_id, history.history_id, *head),
            schema_revision,
        )
    except ValueError, TypeError, KeyError, AttributeError:
        raise CoreStorageUnavailable(
            "Current storage admission is unavailable or changed."
        ) from None
