"""Explicit choices from immutable registration history, with exact predecessor CAS."""

from typing import Protocol

from branespace.kernel.domain.external_authorizations.registrations import ExternalRegistrationSlot
from branespace.kernel.ports.substrate.transactions import TransactionScope


class RegistrationSelectionUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("registration_selection_persistence_unavailable")


class RegistrationSelectionConflict(RuntimeError):
    def __init__(self):
        super().__init__("registration_selection_conflict")


class ExternalRegistrationSelectionStore(Protocol):
    """The standalone reads remain the required provider interface.

    A provider may additionally expose ``get_current_with_registration`` with
    keyword selectors ``registration_slot_digest`` and ``selection_slot_digest``.
    It returns the same two current records, in that order, within the caller's
    coherent read. Consumers preserve the ordinary two-read path when absent.
    """

    def get_slot(self, slot_digest: str) -> ExternalRegistrationSlot: ...

    def get_current(self, slot_digest: str) -> object | None: ...

    def get_selection(self, selection_id: str) -> object | None: ...

    def publish(
        self, *, scope: TransactionScope, expected: ExternalRegistrationSlot, selection: object
    ) -> object: ...

    def clear(
        self, *, scope: TransactionScope, expected: ExternalRegistrationSlot
    ) -> ExternalRegistrationSlot: ...

    def rebuild(self, *, scope: TransactionScope, slot_digest: str) -> ExternalRegistrationSlot: ...
