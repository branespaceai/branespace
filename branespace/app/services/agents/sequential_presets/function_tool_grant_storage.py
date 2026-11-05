"""Selected storage phases for Profile grant review and receipt acknowledgement."""

from contextlib import contextmanager

from branespace.app.runtime.plugins.snapshot_imports import plugin_runtime_callback_gate
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommittedCleanupError,
    TransactionOutcomeUnknownError,
)


def _require_cleanup(session):
    receipt = getattr(session, "_fact_cleanup_receipt", None)
    if receipt is None or receipt.confirmed is not True:
        raise TransactionOutcomeUnknownError("Profile grant storage cleanup is unconfirmed.")


@contextmanager
def grant_read(provider, history):
    with (
        provider.phase_session(readonly=True, expected_history=history) as owner,
        owner.admitted_read() as (session, observed),
    ):
        if observed != history:
            raise ValueError("Profile grant history changed.")
        yield session
    _require_cleanup(session)


@contextmanager
def grant_writer(provider, history):
    """The existing grant service owns ordinary repository writes in one transaction."""
    committed = False
    try:
        with (
            plugin_runtime_callback_gate(),
            provider.phase_session(expected_history=history) as owner,
        ):
            with owner.transaction() as (session, scope):
                session.require_participants(scope)
                session.history.require_current(history, scope=scope)
                yield session, scope
            committed = True
        _require_cleanup(session)
    except TransactionOutcomeUnknownError:
        raise
    except TransactionCommittedCleanupError as error:
        raise TransactionOutcomeUnknownError("Profile grant cleanup is unconfirmed.") from error
    except Exception as error:
        if committed:
            raise TransactionOutcomeUnknownError("Profile grant cleanup is unconfirmed.") from error
        raise


@contextmanager
def grant_validation(session, scope):
    """Pure host checks cannot add writes to the grant command, even via savepoints."""
    checkpoint = session.transactions.phase_checkpoint(scope)
    yield
    session.transactions.require_phase_unchanged(scope, checkpoint)


def require_receipt(record, *, scope, key, digest):
    from branespace.kernel.domain.governance.command_idempotency import (
        CommandIdempotencyRecord,
        CommandIdempotencyRecordState,
    )

    if (
        type(record) is not CommandIdempotencyRecord
        or record.scope != scope or record.idempotency_key != key
        or record.request_digest != digest
        or record.state is not CommandIdempotencyRecordState.COMPLETED
        or any(value is not None for value in (
            record.selected_provider_id, record.invocation_id,
            record.trace_event_id, record.trace_event_sequence,
            record.failure_category, record.failure_reason,
        ))
    ):
        raise ValueError("Profile grant receipt is invalid.")
