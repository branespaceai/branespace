from __future__ import annotations

from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from typing import Protocol

from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission, CoreStorageRevision


@dataclass(frozen=True, slots=True, repr=False)
class CoreWriterReadObservation:
    """Complete fixed-Core equality evidence inside one original writer.

    Native custody and isolation remain independently enforced by the issuer.
    A repeatable-read observation retains that snapshot's visibility; equality
    is not a promise that another connection has not committed. This grants no
    permission, authorizes no reuse by itself and attests no non-DB authority.
    Consumers preserve their callback boundaries and independently prove exact
    dependencies, currentness and lifetime before using any prior raw facts.
    """

    history: CoreHistoryAdmission
    revision: CoreStorageRevision
    committed_facts_digest: str

    def __post_init__(self):
        if (
            type(self.history) is not CoreHistoryAdmission
            or type(self.revision) is not CoreStorageRevision
            or self.revision.identity != self.history.identity
            or type(self.committed_facts_digest) is not str
            or len(self.committed_facts_digest) != 64
            or any(value not in "0123456789abcdef" for value in self.committed_facts_digest)
        ):
            raise ValueError("Core writer read observation is invalid.")


@dataclass(frozen=True, slots=True, repr=False)
class CorePromptReadObservation:
    """Change equality for explicitly prompt-owned facts, never exit authority.

    The adapter freshly checks native ownership and its protected database clock.
    The local generation also changes on rollback. No native handle, permission
    verdict or content is carried here. Different or missing evidence requires
    reading again; consumers still check direct authorization at every exit.
    """

    history: CoreHistoryAdmission
    revision: CoreStorageRevision
    changes_digest: str
    local_owner: object
    local_generation: int

    def __post_init__(self):
        if (
            type(self.history) is not CoreHistoryAdmission
            or type(self.revision) is not CoreStorageRevision
            or self.revision.identity != self.history.identity
            or type(self.changes_digest) is not str
            or len(self.changes_digest) != 64
            or any(value not in "0123456789abcdef" for value in self.changes_digest)
            or self.local_owner is None
            or type(self.local_generation) is not int
            or self.local_generation < 0
        ):
            raise ValueError("Core prompt read observation is invalid.")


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


class TransactionCommittedCleanupError(TransactionError):
    """Commit was acknowledged, but scope cleanup could not be confirmed.

    The mutation remains committed. Withhold continuation, retire the transport,
    and never replay the command to compensate for failed cleanup.
    """


class TransactionScope:
    """Opaque evidence issued for the active body of one transaction."""

    __slots__ = ()


def atomic_write_command(manager, scope):
    """Join an indivisible application command on supporting storage managers."""
    operation = getattr(type(manager), "atomic_write_command", None)
    return nullcontext() if operation is None else operation(manager, scope)


class TransactionManager(Protocol):
    def transaction(self) -> AbstractContextManager[TransactionScope | None]: ...


class ScopedTransactionManager(Protocol):
    """Transaction manager that issues and validates an opaque active scope."""

    def transaction(self) -> AbstractContextManager[TransactionScope]: ...

    def require_active(self, scope: TransactionScope | None) -> None: ...


class RollbackVerifyingTransactionManager(ScopedTransactionManager, Protocol):
    """Scoped manager that can prove a completed transaction rolled back."""

    def require_rolled_back(self, scope: TransactionScope | None) -> None: ...
