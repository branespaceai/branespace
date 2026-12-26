"""Shared registration selection operations inside each native store's snapshots and savepoints."""

from contextlib import contextmanager

from branespace.kernel.domain.external_authorizations.registrations import (
    ExternalRegistrationConflict,
)
from branespace.kernel.ports.external_authorizations.selections import (
    RegistrationSelectionConflict,
    RegistrationSelectionUnavailable,
)
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.kernel.services.connections.oauth._journals.selection_events import (
    SELECTION_EVENT_SOURCE,
    replay_selection_event,
    selection_event,
    selection_head,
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
