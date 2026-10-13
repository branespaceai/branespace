"""Host initialization/admission port, separate from ordinary storage sessions."""

from typing import Protocol

from branespace.kernel.domain.substrate.storage import (
    CoreHistoryAdmission,
    CoreStorageUnavailable,
    CoreStoreIdentity,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionError,
    TransactionOutcomeUnknownError,
    TransactionScope,
    TransactionScopeError,
)


class CoreStorageBootstrap(Protocol):
    def initialize(self, identity: CoreStoreIdentity) -> int:
        """Settle the exact initialization intent; return newly applied migration count."""
        ...

    def require_ready(self, identity: CoreStoreIdentity) -> None:
        """Read-only admission of the exact canonical namespace and schema."""
        ...


class CoreHistoryReader(Protocol):
    """Read canonical history in the caller's coherent snapshot or exact writer scope."""

    def current(self, *, scope: TransactionScope | None = None) -> CoreHistoryAdmission: ...

    def require_current(
        self,
        expected_history: CoreHistoryAdmission | None,
        *,
        scope: TransactionScope | None = None,
    ) -> CoreHistoryAdmission:
        """An enrolled anchor requires an explicit exact pin; absence never adopts history."""
        ...

    def require_fact_history(
        self,
        history_id: str,
        event_sequence: int,
        *,
        scope: TransactionScope | None = None,
        last_sequence: int | None = None,
    ) -> None:
        """Validate the canonical history interval without renewing historical authority."""
        ...


def storage_error_identity(error: BaseException) -> tuple[str, int | None] | None:
    """Fixed port failure families for logs; never backend prose or retry authority."""
    for kind, label in (
        (TransactionOutcomeUnknownError, "transaction_outcome_unknown"),
        (TransactionAdmissionBusy, "storage_admission_busy"),
        (TransactionScopeError, "transaction_scope_invalid"),
        (TransactionError, "transaction_failed"),
        (CoreStorageUnavailable, "storage_unavailable"),
    ):
        if isinstance(error, kind):
            return label, None
    return None
