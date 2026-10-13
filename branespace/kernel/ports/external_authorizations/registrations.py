"""Immutable validated records, exact slot transitions and historical readback.

The protocol owner validates record contents and current origin. Persistence
keeps events, graph and current-slot projections in the caller's transaction;
neither reading nor rebuilding repeats publication admission.
"""

from typing import Protocol

from branespace.kernel.domain.external_authorizations.registrations import ExternalRegistrationSlot
from branespace.kernel.ports.substrate.transactions import TransactionScope


class RegistrationPersistenceUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("registration_persistence_unavailable")


class RegistrationPublicationConflict(RuntimeError):
    def __init__(self):
        super().__init__("registration_publication_conflict")


class ExternalRegistrationStore(Protocol):
    def get_slot(self, slot_digest: str) -> ExternalRegistrationSlot: ...

    def get_current(self, slot_digest: str) -> object | None: ...

    def get_registration(self, registration_id: str) -> object | None: ...

    def publish(
        self,
        *,
        scope: TransactionScope,
        expected: ExternalRegistrationSlot,
        registration: object,
        actor_id: str | None,
    ) -> object: ...

    def retire(
        self, *, scope: TransactionScope, expected: ExternalRegistrationSlot, actor_id: str
    ) -> ExternalRegistrationSlot: ...

    def rebuild(self, *, scope: TransactionScope, slot_digest: str) -> ExternalRegistrationSlot: ...


class ExternalClientSetupStore(Protocol):
    """Protocol-owned setup facts in the caller's coherent snapshot or exact writer.

    Publication can join immutable registration and its slot CAS atomically.
    Reading history supplies no renewed approval or permission to repeat an effect.
    """

    def current(self, connection_id: str) -> object | None: ...

    def get(self, operation_id: str) -> object | None: ...

    def publish(
        self, scope: TransactionScope, expected: object | None, value: object
    ) -> object: ...
