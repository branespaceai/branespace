"""Selected storage ownership shared by the two initial-consent contracts."""

from contextlib import contextmanager

from branespace.app.runtime.plugins.snapshot_imports import plugin_runtime_callback_gate
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError


@contextmanager
def challenge_writer(provider, expected_history):
    """Own admission, canonical writes, acknowledgement and scope cleanup."""
    committed = False
    try:
        with (
            plugin_runtime_callback_gate(),
            provider.phase_session(expected_history=expected_history) as owner,
        ):
            with owner.admitted_transaction() as (session, scope, _):
                yield session, scope
            committed = True
        require_challenge_cleanup(session)
    except TransactionOutcomeUnknownError:
        raise
    except Exception as error:
        if committed:
            raise TransactionOutcomeUnknownError("Challenge cleanup is unconfirmed.") from error
        raise


def require_challenge_cleanup(session):
    cleanup = getattr(session, "_fact_cleanup_receipt", None)
    if cleanup is None or cleanup.confirmed is not True:
        raise TransactionOutcomeUnknownError("Challenge cleanup is unconfirmed.")
