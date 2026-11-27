"""Fixed managed authority acquisition inside the ordinary callback writer."""

from contextlib import contextmanager

from branespace.kernel.ports.governance.managed_identity import ManagedConversationInspection
from branespace.kernel.ports.substrate.transactions import (
    TransactionOutcomeUnknownError,
    TransactionScopeError,
)

from .components import ManagedComponents
from .inspection import _require_time, pin_managed_request
from .membership import read_membership
from .metadata import inspect_metadata
from .namespace import ManagedNamespaceAcquisition


@contextmanager
def managed_conversation_entry(provider, request, *, namespace, dialect):
    """Yield only under the original namespace barrier and generic transaction.

    This is not a closed-command exemption. The application retains its normal
    repository calls, savepoints and callback rules. Only its complete initial
    authority facts are acquired by the fixed metadata/membership programs.
    """
    request = pin_managed_request(provider, request)
    if request.kind != "get":
        raise ValueError("Managed conversation entry requires one exact conversation.")
    components = ManagedComponents(dialect)
    committed, transaction_error = False, None
    try:
        with provider.session() as session:
            acquisition = ManagedNamespaceAcquisition(components, namespace, session, request)
            try:
                with namespace._fixed_admission(session, acquisition):
                    try:
                        with session.transactions.transaction() as scope:
                            original = session.transactions.phase_checkpoint(scope)
                            namespace._fixed_validate_transaction(session, scope, acquisition)
                            _require_time(request)
                            membership = read_membership(
                                components,
                                session._connection,
                                request.human.key,
                                request.expected_history,
                            )
                            records = inspect_metadata(components, session, request, membership)
                            facts = ManagedConversationInspection(membership, records)
                            session.transactions.require_phase_unchanged(scope, original)
                            acquisition.require_live()
                            # Ordinary participant admission remains active across the
                            # app body. No closed phase or accepted-write seal is set.
                            session.require_participants(scope)
                            yield session, scope, facts
                            acquisition.require_live()
                            session._require_read_participants()
                            session.transactions.require_active_for_connection(
                                scope,
                                connection=session._connection,
                            )
                    except BaseException as error:
                        transaction_error = error
                        raise
                    # Namespace and physical-lease cleanup follow an acknowledged
                    # commit. Their failure cannot turn it into an aborted call.
                    committed = True
            finally:
                acquisition.close()
        cleanup = getattr(session, "_fact_cleanup_receipt", None)
        if cleanup is not None and cleanup.confirmed is not True:
            raise TransactionScopeError("Managed entry cleanup is unconfirmed.")
    except BaseException as error:
        if transaction_error is not None and error is not transaction_error:
            raise transaction_error from error
        if isinstance(error, TransactionOutcomeUnknownError):
            raise
        if committed and isinstance(error, Exception):
            raise TransactionOutcomeUnknownError(
                "Managed entry completion is uncertain."
            ) from error
        raise
