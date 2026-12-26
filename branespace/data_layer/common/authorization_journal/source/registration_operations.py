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
