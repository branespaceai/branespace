from __future__ import annotations

from contextlib import AbstractContextManager
from typing import Protocol


class TransactionError(RuntimeError):
    """Base error for transaction-boundary failures."""


class TransactionScopeError(TransactionError):
    """Raised when an operation lacks its manager's active transaction scope."""


class TransactionAdmissionBusy(TransactionError):
    """Adapter proved contention before the caller body, with no changes or unknown outcome."""


class TransactionOutcomeUnknownError(TransactionError):
    """Raised when a transaction's durable outcome cannot be classified safely."""


class TransactionCommitOutcomeUnknownError(TransactionOutcomeUnknownError):
    """Raised when COMMIT was dispatched but its outcome was not acknowledged."""


class TransactionRollbackOutcomeUnknownError(TransactionOutcomeUnknownError):
    """Raised when rollback after a body failure could not be confirmed."""


class TransactionScope:
    """Opaque evidence issued for the active body of one transaction."""

    __slots__ = ()


class TransactionManager(Protocol):
    def transaction(self) -> AbstractContextManager[TransactionScope | None]: ...


class ScopedTransactionManager(Protocol):
    """Transaction manager that issues and validates an opaque active scope."""

    def transaction(self) -> AbstractContextManager[TransactionScope]: ...

    def require_active(self, scope: TransactionScope | None) -> None: ...


class RollbackVerifyingTransactionManager(ScopedTransactionManager, Protocol):
    """Scoped manager that can prove a completed transaction rolled back."""

    def require_rolled_back(self, scope: TransactionScope | None) -> None: ...
