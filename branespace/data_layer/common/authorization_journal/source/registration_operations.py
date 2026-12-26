"""OAuth registration operations under the calling store's native snapshot or mutation."""

from contextlib import contextmanager

from branespace.data_layer.common.transactions.observations import read_graph_observation
from branespace.kernel.domain.external_authorizations.registrations import (
    ExternalRegistrationConflict,
    ExternalRegistrationSlot,
)
from branespace.kernel.domain.tools.remote.sources import CUSTOM_REMOTE_SOURCE_SCHEMA_ID
from branespace.kernel.ports.external_authorizations.registrations import (
    RegistrationPersistenceUnavailable,
    RegistrationPublicationConflict,
)
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.kernel.services.connections.oauth import (
    OAUTH_CLIENT_REGISTRATION_SCHEMA_ID,
    OAUTH_CLIENT_REGISTRATION_SOURCE_RELATION,
)
from branespace.kernel.services.connections.oauth._journals.registration_events import (
    REGISTRATION_EVENT_SOURCE,
    REGISTRATION_PUBLISHED_EVENT,
    REGISTRATION_RETIRED_EVENT,
    publication_event,
    registration_head,
    registration_publication,
    replay_registration_event,
    retirement_event,
)
from branespace.kernel.services.connections.oauth._protocol.values import parse_protocol_json

from .provenance import provenance_readers_match, read_provenance
from .selection_history import historical_registration_records, publication_relation_mismatch


def get_slot(self, slot_digest):
    with self._snapshot():
        return self._checked_slot(slot_digest)[0]


def get_current(self, slot_digest):
    """Current in the canonical slot. Eligibility still requires live origin/profile checks."""
    with self._snapshot():
        slot, records, _ = self._checked_slot(slot_digest)
        return None if slot.current is None else records[slot.current.registration_id][0]


def get_registration(self, registration_id):
    verified = self._validated_record(registration_id)
    return None if verified is None else verified[0]


def audit(self, slot_digest):
    """Explicit complete historical and projection audit, never a current-read prerequisite."""
    with self._snapshot():
        return self._audit_slot(slot_digest)[0]


def historical_records(self, identities):
    """Audit each distinct parent slot once. Publication identity is a set read."""
    published = self._publications(identities)
    return historical_registration_records(self, published)


@contextmanager
def boundary(self):
    try:
        yield
    except (
        TransactionOutcomeUnknownError,
        RegistrationPersistenceUnavailable,
        RegistrationPublicationConflict,
    ):
        raise
    except ExternalRegistrationConflict:
        raise RegistrationPublicationConflict from None
    except Exception:
        raise RegistrationPersistenceUnavailable from None


def require_actor(registration, actor_id):
    allowed = (
        ("local.node.operator",)
        if registration.payload["origin"]["origin_class"] == "local_operator"
        else (None, "local.node.operator")
    )
    if actor_id not in allowed:
        raise RegistrationPublicationConflict


def publish(self, *, scope, expected, registration, actor_id):
    """Idempotency returns historical metadata. It never makes a retired record current."""
    with self._mutation(scope):
        payload = publication_event(expected, registration)
        self._require_actor(registration, actor_id)
        original = self._publication(registration.payload["registration_id"])
        if original is not None:
            if original.payload != payload or original.actor_id != actor_id:
                raise RegistrationPublicationConflict
            if self.get_registration(registration.payload["registration_id"]) != registration:
                raise RegistrationPersistenceUnavailable
            return registration
        if self.get_slot(expected.slot_digest) != expected:
            raise RegistrationPublicationConflict
        if self._require_origin_current(registration, scope) is not None:
            raise RegistrationPublicationConflict
        event = self._events.append(
            event_type=REGISTRATION_PUBLISHED_EVENT,
            source=REGISTRATION_EVENT_SOURCE,
            actor_id=actor_id,
            payload=payload,
        )
        self._ensure_graph(registration, event, rebuild=False)
        replacement, _ = replay_registration_event(expected, event.event_type, payload)
        self._write_pointer(replacement, event.id)
        if self.get_registration(registration.payload["registration_id"]) != registration:
            raise RegistrationPersistenceUnavailable
        return registration


def retire(self, *, scope, expected, actor_id):
    with self._mutation(scope):
        if actor_id != "local.node.operator":
            raise RegistrationPublicationConflict
        payload = retirement_event(expected)
        if self.get_slot(expected.slot_digest) != expected:
            raise RegistrationPublicationConflict
        event = self._events.append(
            event_type=REGISTRATION_RETIRED_EVENT,
            source=REGISTRATION_EVENT_SOURCE,
            actor_id=actor_id,
            payload=payload,
        )
        retired, _ = replay_registration_event(expected, event.event_type, payload)
        self._write_pointer(retired, event.id)
        if self.get_slot(retired.slot_digest) != retired:
            raise RegistrationPersistenceUnavailable
        return retired


def rebuild(self, *, scope, slot_digest):
    with self._mutation(scope):
        slot, records, last = self._lineage(slot_digest)
        if last is None:
            raise RegistrationPublicationConflict
        for registration, event in records.values():
            self._ensure_graph(registration, event, rebuild=True)
        self._write_pointer(slot, last.id)
        if self.get_slot(slot_digest) != slot:
            raise RegistrationPersistenceUnavailable
        return slot


def replay_registration_row(store, current, records, row, event):
    if event.source != REGISTRATION_EVENT_SOURCE:
        raise RegistrationPersistenceUnavailable
    payload = parse_protocol_json(row["payload_json"].encode("utf-8"), maximum_bytes=65536)
    current, registration = replay_registration_event(current, event.event_type, payload)
    if registration is not None:
        store._require_actor(registration, event.actor_id)
        identity = registration.payload["registration_id"]
        if identity in records:
            raise RegistrationPersistenceUnavailable
        records[identity] = (registration, event)
    elif event.actor_id != "local.node.operator":
        raise RegistrationPersistenceUnavailable
    return current


def validated_registration(store, registration_id, implementations, dependencies):
    return read_provenance(
        store,
        ("registration", registration_id),
        lambda: store._read_registration(registration_id),
        implementations=implementations,
        dependencies=dependencies,
    )


def checked_registration_slot(store, slot_digest, implementations, dependencies):
    if not provenance_readers_match(dependencies):
        return store._read_checked_slot(slot_digest)
    return read_graph_observation(
        store,
        ("slot", slot_digest),
        lambda: store._read_phase_slot(slot_digest),
        participant=None,
        implementations=implementations,
    )


def _require_prior_actor(store, prior, record, before_prior):
    if record is not None:
        store._require_actor(record, prior.actor_id)
        return
    if prior.actor_id != "local.node.operator" or before_prior is None:
        raise RegistrationPersistenceUnavailable
    if before_prior.source != REGISTRATION_EVENT_SOURCE:
        raise RegistrationPersistenceUnavailable
    store._require_actor(registration_publication(before_prior.payload)[1], before_prior.actor_id)


def _require_replay(predecessor, head, slot, record):
    try:
        observed = replay_registration_event(predecessor, head.event_type, head.payload)
    except ExternalRegistrationConflict:
        raise RegistrationPersistenceUnavailable from None
    if observed != (slot, record):
        raise RegistrationPersistenceUnavailable


def check_pointer_before_publication(store, slot_digest, heads, row):
    if not heads:
        if row is not None:
            raise RegistrationPersistenceUnavailable
        return ExternalRegistrationSlot(slot_digest), {}, None
    head = heads[0]
    if head.source != REGISTRATION_EVENT_SOURCE:
        raise RegistrationPersistenceUnavailable
    slot, record = registration_head(
        head.event_type,
        head.payload,
        None if len(heads) < 2 else (heads[1].event_type, heads[1].payload),
    )
    previous = ExternalRegistrationSlot(slot_digest)
    if len(heads) > 1:
        prior = heads[1]
        if prior.source != REGISTRATION_EVENT_SOURCE:
            raise RegistrationPersistenceUnavailable
        previous, prior_record = registration_head(
            prior.event_type,
            prior.payload,
            None if len(heads) < 3 else (heads[2].event_type, heads[2].payload),
        )
        _require_prior_actor(store, prior, prior_record, None if len(heads) < 3 else heads[2])
    _require_replay(previous, head, slot, record)
    if row is None or tuple(row.values()) != store._pointer(slot, head.id):
        raise RegistrationPersistenceUnavailable
    publication = head
    if record is None:
        if head.actor_id != "local.node.operator" or len(heads) < 2:
            raise RegistrationPersistenceUnavailable
        publication = heads[1]
        _, record = registration_publication(publication.payload)
    if publication.source != REGISTRATION_EVENT_SOURCE:
        raise RegistrationPersistenceUnavailable
    store._require_actor(record, publication.actor_id)
    if store._validated_record(record.payload["registration_id"]) != (record, publication):
        raise RegistrationPersistenceUnavailable
    records = {record.payload["registration_id"]: (record, publication)}
    return slot, records, head


def check_publication_before_pointer(store, slot_digest, heads, row):
    last = heads[0] if heads else None
    records = {}
    if last is None:
        slot = ExternalRegistrationSlot(slot_digest)
    else:
        if last.source != REGISTRATION_EVENT_SOURCE:
            raise RegistrationPersistenceUnavailable
        previous = heads[1] if len(heads) > 1 else None
        slot, registration = registration_head(
            last.event_type,
            last.payload,
            None if previous is None else (previous.event_type, previous.payload),
        )
        predecessor = ExternalRegistrationSlot(slot_digest)
        if previous is not None:
            if previous.source != REGISTRATION_EVENT_SOURCE:
                raise RegistrationPersistenceUnavailable
            before_previous = heads[2] if len(heads) > 2 else None
            predecessor, previous_record = registration_head(
                previous.event_type,
                previous.payload,
                None
                if before_previous is None
                else (before_previous.event_type, before_previous.payload),
            )
            _require_prior_actor(store, previous, previous_record, before_previous)
        _require_replay(predecessor, last, slot, registration)
        publication = last if registration is not None else previous
        if registration is None:
            if last.actor_id != "local.node.operator" or publication is None:
                raise RegistrationPersistenceUnavailable
            _, registration = registration_publication(publication.payload)
        if publication.source != REGISTRATION_EVENT_SOURCE:
            raise RegistrationPersistenceUnavailable
        store._require_actor(registration, publication.actor_id)
        registration_id = registration.payload["registration_id"]
        if store._validated_record(registration_id) != (registration, publication):
            raise RegistrationPersistenceUnavailable
        records[registration_id] = (registration, publication)
    if (last is None and row is not None) or (
        last is not None and (row is None or tuple(row.values()) != store._pointer(slot, last.id))
    ):
        raise RegistrationPersistenceUnavailable
    return slot, records, last


def checked_registration_graph(store, registration, event, graph):
    branes, relations = (store._branes, store._relations) if graph is None else (graph, graph)
    identity = registration.payload["registration_id"]
    brane = branes.get_brane(identity)
    if brane is None or (brane.brane_type, brane.source_event_id) != (
        OAUTH_CLIENT_REGISTRATION_SCHEMA_ID,
        event.id,
    ):
        raise RegistrationPersistenceUnavailable
    relation_id, participants = store._relation(registration)
    related = tuple(
        item
        for item in relations.list_relations_for_brane(identity)
        if item.relation_type == OAUTH_CLIENT_REGISTRATION_SOURCE_RELATION
    )
    if participants is None:
        if related:
            raise RegistrationPersistenceUnavailable
        return
    source = branes.get_brane(participants[1].target_id)
    if source is None or source.brane_type != CUSTOM_REMOTE_SOURCE_SCHEMA_ID:
        raise RegistrationPersistenceUnavailable
    relation = relations.get_relation(relation_id)
    if publication_relation_mismatch(
        relation, related, OAUTH_CLIENT_REGISTRATION_SOURCE_RELATION, participants, event
    ):
        raise RegistrationPersistenceUnavailable
    return relation_id, participants, relation


def ensure_registration_graph(store, registration, event, *, rebuild, delete_relation):
    identity = registration.payload["registration_id"]
    brane = store._branes.get_brane(identity)
    if brane is None:
        store._branes.create_brane(
            brane_id=identity,
            brane_type=OAUTH_CLIENT_REGISTRATION_SCHEMA_ID,
            source_event_id=event.id,
        )
    elif not rebuild or (brane.brane_type, brane.source_event_id) != (
        OAUTH_CLIENT_REGISTRATION_SCHEMA_ID,
        event.id,
    ):
        raise RegistrationPublicationConflict
    relation_id, participants = store._relation(registration)
    if participants is None:
        store._require_graph(registration, event)
        return
    source = store._branes.get_brane(participants[1].target_id)
    if source is None or source.brane_type != CUSTOM_REMOTE_SOURCE_SCHEMA_ID:
        raise RegistrationPublicationConflict
    old = store._relations.get_relation(relation_id)
    if old is not None:
        if not rebuild or (old.relation_type, old.source_event_id) != (
            OAUTH_CLIENT_REGISTRATION_SOURCE_RELATION,
            event.id,
        ):
            raise RegistrationPublicationConflict
        delete_relation(relation_id)
    store._relations.create_relation(
        relation_id=relation_id,
        relation_type=OAUTH_CLIENT_REGISTRATION_SOURCE_RELATION,
        participants=participants,
        source_event_id=event.id,
    )
    store._require_graph(registration, event)
