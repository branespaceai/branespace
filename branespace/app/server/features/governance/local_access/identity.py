from branespace.kernel.domain.governance.identity import LocalIdentity, LocalIdentityUnavailable
from branespace.kernel.domain.substrate.branes import BraneValidationError
from branespace.kernel.domain.substrate.events import EventValidationError
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationStorageError,
    ConversationStorageProvider,
)
from branespace.kernel.ports.substrate.transactions import TransactionError


class LocalIdentityReader:
    def __init__(self, *, storage_provider: ConversationStorageProvider) -> None:
        if storage_provider is None:
            raise TypeError("Identity inspection requires selected storage.")
        self._provider = storage_provider

    def read(self) -> LocalIdentity | None:
        try:
            with self._provider.session(readonly=True) as session, session.read_snapshot():
                return session.local_identity.read()
        except (
            BraneValidationError,
            EventValidationError,
            CoreStorageUnavailable,
            ConversationStorageError,
            TransactionError,
        ) as exc:
            raise LocalIdentityUnavailable("Local identity is unavailable.") from exc
