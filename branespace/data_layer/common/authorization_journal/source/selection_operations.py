"""Shared registration selection operations inside each native store's snapshots and savepoints."""

from contextlib import contextmanager

from branespace.kernel.domain.external_authorizations.registrations import (
    ExternalRegistrationConflict,
    ExternalRegistrationSlot,
)
from branespace.kernel.domain.substrate.connections import connection_binding_digest
from branespace.kernel.ports.external_authorizations.selections import (
    RegistrationSelectionConflict,
    RegistrationSelectionUnavailable,
)
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.kernel.services.connections.oauth import (
    OAUTH_CLIENT_REGISTRATION_SELECTION_RELATION,
    OAUTH_CLIENT_REGISTRATION_SELECTION_SCHEMA_ID,
)
from branespace.kernel.services.connections.oauth._journals.selection_events import (
    SELECTION_EVENT_SOURCE,
    replay_selection_event,
    selection_event,
    selection_head,
)

from .selection_history import publication_relation_mismatch


def registration_owner_matches(store):
    return (
        store._registrations._connection is store._connection
        and store._registrations._transactions is store._transactions
        and set(vars(store._registrations))
        == {
            "_connection",
            "_transactions",
            "_require_origin_current",
            "_events",
            "_branes",
            "_relations",
        }
    )


def get_slot(self, slot_digest):
    with self._snapshot():
        return self._checked_slot(slot_digest)[0]


def get_current(self, slot_digest):
    with self._snapshot():
        slot, records = self._checked_slot(slot_digest)
        return None if slot.current is None else records[slot.current.registration_id][0]


def get_selection(self, selection_id):
    verified = self._validated_record(selection_id)
    return None if verified is None else verified[0]


def audit(self, slot_digest):
    """Inspect complete canonical ancestry and graphs independently of bounded current reads."""
    with self._snapshot():
        return self._audit_slot(slot_digest)[0]


@contextmanager
def boundary(self):
    try:
        yield
    except (
        TransactionOutcomeUnknownError,
        RegistrationSelectionUnavailable,
        RegistrationSelectionConflict,
    ):
        raise
    except ExternalRegistrationConflict:
        raise RegistrationSelectionConflict from None
    except Exception:
        raise RegistrationSelectionUnavailable from None


def require_selection_connection(value, connection, revision):
    if (
        revision,
        connection_binding_digest(connection),
        connection.connection_type_id,
        connection.connection_type_digest,
    ) != (
        value["connection_revision"],
        value["connection_binding_digest"],
        value["connection_type_id"],
        value["connection_type_declaration_digest"],
    ):
        raise RegistrationSelectionConflict


def publish_selection(store, scope, expected, selection, *, from_append):
    with store._mutation(scope):
        kind, payload = selection_event(expected, selection)
        original = store._publication(selection.payload["selection_id"])
        if original is not None:
            if original.payload != payload:
                raise RegistrationSelectionConflict
            if store.get_selection(selection.payload["selection_id"]) != selection:
                raise RegistrationSelectionUnavailable
            return selection
        if store.get_slot(expected.slot_digest) != expected:
            raise RegistrationSelectionConflict
        store._require_current_parents(selection)
        if store._require_choice_current(selection, scope) is not None:
            raise RegistrationSelectionConflict
        event = store._events.append(
            event_type=kind,
            source=SELECTION_EVENT_SOURCE,
            actor_id="local.node.operator",
            payload=payload,
        )
        store._ensure_graph(selection, event, rebuild=False)
        if from_append:
            replacement, _ = selection_head(event.event_type, event.payload)
        else:
            replacement, _ = replay_selection_event(expected, kind, payload)
        store._write_pointer(replacement, event.id)
        if store.get_selection(selection.payload["selection_id"]) != selection:
            raise RegistrationSelectionUnavailable
        return selection


def clear(self, *, scope, expected):
    with self._mutation(scope):
        kind, payload = selection_event(expected)
        if self.get_slot(expected.slot_digest) != expected:
            raise RegistrationSelectionConflict
        event = self._events.append(
            event_type=kind,
            source=SELECTION_EVENT_SOURCE,
            actor_id="local.node.operator",
            payload=payload,
        )
        cleared, _ = replay_selection_event(expected, kind, payload)
        self._write_pointer(cleared, event.id)
        if self.get_slot(expected.slot_digest) != cleared:
            raise RegistrationSelectionUnavailable
        return cleared


def _replayed_head(slot_digest, head, heads):
    slot, record = selection_head(head.event_type, head.payload)
    previous = ExternalRegistrationSlot(slot_digest)
    if len(heads) > 1:
        prior = heads[1]
        if (prior.source, prior.actor_id) != (SELECTION_EVENT_SOURCE, "local.node.operator"):
            raise RegistrationSelectionUnavailable
        previous, _ = selection_head(prior.event_type, prior.payload)
    try:
        observed = replay_selection_event(previous, head.event_type, head.payload)
    except ExternalRegistrationConflict:
        raise RegistrationSelectionUnavailable from None
    if observed != (slot, record):
        raise RegistrationSelectionUnavailable
    return slot, record


def check_pointer_before_record(store, slot_digest, heads, row, parent):
    if not heads:
        if row is not None:
            raise RegistrationSelectionUnavailable
        return ExternalRegistrationSlot(slot_digest), {}
    head = heads[0]
    if head.source != SELECTION_EVENT_SOURCE:
        raise RegistrationSelectionUnavailable
    slot, record = _replayed_head(slot_digest, head, heads)
    if row is None or tuple(row.values()) != store._pointer(slot, head.id):
        raise RegistrationSelectionUnavailable
    records = {}
    if record is not None:
        if store._validated_record(record.payload["selection_id"], **parent) != (record, head):
            raise RegistrationSelectionUnavailable
        if head.actor_id != "local.node.operator":
            raise RegistrationSelectionUnavailable
        records[record.payload["selection_id"]] = (record, head)
    elif head.actor_id != "local.node.operator":
        raise RegistrationSelectionUnavailable
    return slot, records


def check_record_before_pointer(store, slot_digest, heads, row, parent):
    last = heads[0] if heads else None
    records = {}
    slot = ExternalRegistrationSlot(slot_digest)
    if last is not None:
        if (last.source, last.actor_id) != (SELECTION_EVENT_SOURCE, "local.node.operator"):
            raise RegistrationSelectionUnavailable
        slot, selection = _replayed_head(slot_digest, last, heads)
        if selection is not None:
            selected_id = selection.payload["selection_id"]
            if store._validated_record(selected_id, **parent) != (selection, last):
                raise RegistrationSelectionUnavailable
            records[selected_id] = (selection, last)
    if (last is None and row is not None) or (
        last is not None and (row is None or tuple(row.values()) != store._pointer(slot, last.id))
    ):
        raise RegistrationSelectionUnavailable
    return slot, records


def checked_selection_graph(store, selection, event, graph):
    branes, relations = (store._branes, store._relations) if graph is None else (graph, graph)
    selected_id = selection.payload["selection_id"]
    brane = branes.get_brane(selected_id)
    if brane is None or (brane.brane_type, brane.source_event_id) != (
        OAUTH_CLIENT_REGISTRATION_SELECTION_SCHEMA_ID,
        event.id,
    ):
        raise RegistrationSelectionUnavailable
    relation_id, participants = store._relation(selection)
    relation = relations.get_relation(relation_id)
    related = tuple(
        item
        for item in relations.list_relations_for_brane(selected_id)
        if item.relation_type == OAUTH_CLIENT_REGISTRATION_SELECTION_RELATION
    )
    if publication_relation_mismatch(
        relation, related, OAUTH_CLIENT_REGISTRATION_SELECTION_RELATION, participants, event
    ):
        raise RegistrationSelectionUnavailable
    return relation_id, participants, relation


def ensure_selection_graph(store, selection, event, *, rebuild, delete_relation):
    selected_id = selection.payload["selection_id"]
    brane = store._branes.get_brane(selected_id)
    if brane is None:
        store._branes.create_brane(
            brane_id=selected_id,
            brane_type=OAUTH_CLIENT_REGISTRATION_SELECTION_SCHEMA_ID,
            source_event_id=event.id,
        )
    elif not rebuild or (brane.brane_type, brane.source_event_id) != (
        OAUTH_CLIENT_REGISTRATION_SELECTION_SCHEMA_ID,
        event.id,
    ):
        raise RegistrationSelectionConflict
    relation_id, participants = store._relation(selection)
    old = store._relations.get_relation(relation_id)
    if old is not None:
        if not rebuild or (old.relation_type, old.source_event_id) != (
            OAUTH_CLIENT_REGISTRATION_SELECTION_RELATION,
            event.id,
        ):
            raise RegistrationSelectionConflict
        delete_relation(relation_id)
    store._relations.create_relation(
        relation_id=relation_id,
        relation_type=OAUTH_CLIENT_REGISTRATION_SELECTION_RELATION,
        participants=participants,
        source_event_id=event.id,
    )
    store._require_graph(selection, event)
