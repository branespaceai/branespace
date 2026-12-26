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
