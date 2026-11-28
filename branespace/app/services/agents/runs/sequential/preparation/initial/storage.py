"""Selected storage ownership shared by the two initial-consent contracts."""

from contextlib import ExitStack, contextmanager

from branespace.app.runtime.plugins.snapshot_imports import plugin_runtime_callback_gate
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionOutcomeUnknownError,
)


class ChallengePreparationAdmissionExhausted(RuntimeError):
    """Both attempts to enter a preparation writer were refused and cleaned up."""


def challenge_writer(provider, expected_history):
    return _writer(provider, expected_history, retry_prepare_admission=False)


def preparation_writer(provider, expected_history):
    """Allow one fresh entry for an unwritten initial challenge."""
    return _writer(provider, expected_history, retry_prepare_admission=True)


@contextmanager
def _writer(provider, expected_history, *, retry_prepare_admission):
    """Own admission, canonical writes, acknowledgement and scope cleanup."""
    for _ in range(2 if retry_prepare_admission else 1):
        committed = False
        refusal = None
        try:
            with (
                plugin_runtime_callback_gate(),
                provider.phase_session(expected_history=expected_history) as owner,
            ):
                with ExitStack() as writer:
                    try:
                        admitted = writer.enter_context(owner.admitted_transaction())
                    except TransactionAdmissionBusy as error:
                        if (
                            not retry_prepare_admission
                            or type(error) is not TransactionAdmissionBusy
                        ):
                            raise
                        refusal = error
                    else:
                        session, scope, _history = admitted
                        yield session, scope
                committed = refusal is None
            if committed:
                require_challenge_cleanup(session)
                return
            if refusal is None:
                raise TransactionOutcomeUnknownError("Challenge transaction was unacknowledged.")
            # No participants were admitted. Check only the finished phase's cleanup
            # receipt before rejoining the queue with a freshly opened phase.
            if getattr(owner, "closed_cleanup_confirmed", False) is not True:
                raise TransactionOutcomeUnknownError("Challenge cleanup is unconfirmed.")
        except TransactionOutcomeUnknownError:
            raise
        except Exception as error:
            if committed:
                raise TransactionOutcomeUnknownError("Challenge cleanup is unconfirmed.") from error
            raise
    raise ChallengePreparationAdmissionExhausted from refusal


def require_challenge_cleanup(session):
    cleanup = getattr(session, "_fact_cleanup_receipt", None)
    if cleanup is None or cleanup.confirmed is not True:
        raise TransactionOutcomeUnknownError("Challenge cleanup is unconfirmed.")
