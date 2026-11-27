"""Ordered receipts for event groups owned entirely by one Context writer."""

from itertools import batched

from branespace.data_layer.common.agent_custody.graph_sets import events as ordered_events
from branespace.data_layer.common.agent_custody.graph_sets import write
from branespace.data_layer.common.agent_custody.graph_sets.events import (
    _append_ordered,
    original_event_store,
)
from branespace.data_layer.common.agent_custody.graph_sets.write import RelationProjectionWriter
from branespace.data_layer.common.transactions.canonical_commands import (
    capture_command_implementations,
)
from branespace.kernel.domain.model_context.persistence import (
    CONTEXT_EVENT_SOURCE,
    CONTEXT_GENERATION_PUBLISHED,
    CONTEXT_OPERATION_STARTED,
    CONTEXT_OPERATION_STATUS,
)
from branespace.kernel.domain.substrate.branes import (
    BRANE_CREATED_EVENT_TYPE,
    BRANE_EVENT_SOURCE,
    RELATION_CREATED_EVENT_TYPE,
    RELATION_EVENT_SOURCE,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

_ALLOWED = frozenset(
    (
        (BRANE_CREATED_EVENT_TYPE, BRANE_EVENT_SOURCE),
        (RELATION_CREATED_EVENT_TYPE, RELATION_EVENT_SOURCE),
        (CONTEXT_OPERATION_STARTED, CONTEXT_EVENT_SOURCE),
        (CONTEXT_OPERATION_STATUS, CONTEXT_EVENT_SOURCE),
        (CONTEXT_GENERATION_PUBLISHED, CONTEXT_EVENT_SOURCE),
        ("kernel.context.source.omitted", CONTEXT_EVENT_SOURCE),
    )
)


def append_context_events(phase, dialect, actor, facts):
    session = phase.session
    writer = RelationProjectionWriter(session._connection, session.transactions, dialect)
    store = session.events
    receipts = []
    for group in batched(facts, 100, strict=False):
        events = tuple(
            dict(event_type=kind, source=source, actor_id=actor, payload=payload)
            for kind, source, payload in group
        )
        for expected, value in _write_receipts(writer, store, phase.scope, events):
            if (
                value is None
                or receipts
                and value.sequence <= receipts[-1].sequence
                or value.event_type != expected["event_type"]
                or value.source != expected["source"]
                or value.actor_id != actor
                or value.payload != expected["payload"]
            ):
                raise TransactionScopeError(
                    "Context event receipts differ from their ordered command."
                )
            receipts.append(value)
    return tuple(receipts)


def _write_receipts(writer, store, scope, events):
    if len(events) > 1 and original_event_store(writer, store):
        ids = _append_ordered(writer, store, events, allowed=_ALLOWED)
        if ids is not None:
            for identity, expected, value in zip(ids, events, store.get_events(ids), strict=True):
                if value is None or value.id != identity:
                    raise TransactionScopeError("Context event receipt has a different identity.")
                yield expected, value
            return
        # The byte bound is tested before any insert. Keep both halves ordered;
        # an individually oversized event goes through the driver's large-value path.
        if all((item["event_type"], item["source"]) in _ALLOWED for item in events):
            middle = len(events) // 2
            yield from _write_receipts(writer, store, scope, events[:middle])
            yield from _write_receipts(writer, store, scope, events[middle:])
            return
    for event in events:
        yield event, store.append_in_current_transaction(scope=scope, **event)


_EVENT_IMPLEMENTATIONS = tuple(
    capture_command_implementations(namespace)
    for namespace in (
        globals(),
        vars(ordered_events),
        vars(write),
    )
)
