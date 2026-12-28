"""Canonical routing operations shared by the four native server stores.

Only the adapter's own placeholder enters predicates. Every value stays bound.
The adapters bind methods directly to preserve their native reader inventories.
"""

from branespace.data_layer.common.agent_custody.inputs.routing_reads import RoutingReadAdapter
from branespace.kernel.domain.agents.routing.attempts import (
    ROUTING_ACTIVE_STATES,
    ROUTING_ATTEMPT_BRANE,
    ROUTING_ATTEMPT_EVENT,
    ROUTING_ATTEMPT_SOURCE,
    RoutingAttemptConflict,
)

_ACTIVE = "state IN ('reserved', 'classifying', 'selected', 'dispatching')"


def inventory(store, rows):
    records = tuple(store.get(row["attempt_id"]) for row in rows)
    if any(record is None for record in records):
        raise RoutingAttemptConflict("routing_attempt_inventory_invalid")
    return records


def request_record(store, digest, bind):
    predicate = f"request_key_digest = {bind}"
    record = store._one(store._records(predicate, predicate, (digest,)))
    if record is not None and record.request_key_digest != digest:
        raise RoutingAttemptConflict("routing_attempt_inventory_invalid")
    return record


def turn_record(store, turn_id, bind):
    predicate = f"turn_id = {bind}"
    record = store._one(store._records(predicate, predicate, (turn_id,)))
    if record is not None and record.turn_id != turn_id:
        raise RoutingAttemptConflict("routing_attempt_inventory_invalid")
    return record


def active_record(store, session_id, bind):
    return store._one(
        store._records(
            f"conversation_id = {bind} AND {_ACTIVE}",
            f"session_id = {bind} AND {_ACTIVE}",
            (session_id,),
        )
    )


def pending(self):
    records = self._records(_ACTIVE, _ACTIVE, limit=64)
    if any(record.state not in ROUTING_ACTIVE_STATES for record in records):
        raise RoutingAttemptConflict("routing_attempt_inventory_invalid")
    return records


def submitted_record(store, session_id, bind):
    record = store._one(
        store._records(
            f"conversation_id = {bind} AND state = 'submitted'",
            f"session_id = {bind} AND state = 'submitted'",
            (session_id,),
            limit=1,
            descending=True,
        )
    )
    if record is not None and (record.session_id != session_id or record.state != "submitted"):
        raise RoutingAttemptConflict("routing_attempt_inventory_invalid")
    return record


def reserve_route(store, record, scope):
    previous = store.by_request(record.request_key_digest)
    if previous is not None:
        if previous.request_digest != record.request_digest:
            raise RoutingAttemptConflict("routing_attempt_request_changed")
        return previous, False
    if store.active_for_conversation(record.session_id) is not None:
        raise RoutingAttemptConflict("routing_conversation_busy")
    return store._publish(None, record, scope), True


def advance(self, expected, *, scope=None, **changes):
    self._writer(scope)
    # Check the expected revision in the original writer cut before the
    # projection CAS and canonical post-write receipt.
    if self.get(expected.attempt_id) != expected:
        raise RoutingAttemptConflict("routing_attempt_revision_changed")
    current = expected.advance(**changes)
    return self._publish(expected, current, scope)


def publish_scalar(store, previous, record, encode):
    """Preserve native fallback order inside the store's repository write."""
    event = store._append(record)
    if previous is None:
        store._branes.create_brane(
            brane_id=record.attempt_id,
            brane_type=ROUTING_ATTEMPT_BRANE,
            source_event_id=event.id,
        )
        store._insert(
            (
                record.attempt_id,
                record.session_id,
                record.request_key_digest,
                record.state,
                record.revision,
                record.turn_id,
                event.id,
                encode(record.payload()).decode(),
            )
        )
        store._create_relation(record, "conversation", record.session_id, event.id)
    else:
        store._update(
            (
                record.state,
                record.revision,
                record.turn_id,
                event.id,
                encode(record.payload()).decode(),
                record.attempt_id,
                previous.revision,
            )
        )
        if record.turn_id is not None:
            store._create_relation(record, "turn", record.turn_id, event.id)
    return store.get(record.attempt_id)


def _append(self, record):
    return self._events.append(
        event_type=ROUTING_ATTEMPT_EVENT,
        actor_id="local.node.operator",
        source=ROUTING_ATTEMPT_SOURCE,
        payload=record.payload(),
    )


def _create_relation(self, record, role, target_id, event_id):
    self._relations.create_relation(**self._relation_fields(record, role, target_id, event_id))


def _require_relation(self, record, role, target_id, event_id):
    fields = self._relation_fields(record, role, target_id, event_id)
    relation = self._relations.get_relation(fields.pop("relation_id"))
    if not RoutingReadAdapter.relation_matches(relation, fields):
        raise RoutingAttemptConflict("routing_attempt_relation_invalid")
