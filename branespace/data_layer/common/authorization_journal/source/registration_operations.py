"""OAuth registration operations under the calling store's native snapshot or mutation."""

from contextlib import contextmanager

from branespace.kernel.domain.external_authorizations.registrations import (
    ExternalRegistrationConflict,
)
from branespace.kernel.ports.external_authorizations.registrations import (
    RegistrationPersistenceUnavailable,
    RegistrationPublicationConflict,
)
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.kernel.services.connections.oauth._journals.registration_events import (
    REGISTRATION_EVENT_SOURCE,
    REGISTRATION_PUBLISHED_EVENT,
    publication_event,
    replay_registration_event,
)

from .selection_history import historical_registration_records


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
