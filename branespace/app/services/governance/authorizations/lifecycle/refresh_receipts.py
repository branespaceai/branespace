"""Fixed refresh commands and exact independent committed acknowledgements."""

from contextlib import nullcontext

from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_AUTHORIZATION_PROFILE_ID,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.refresh_commands import (
    DispatchRefresh,
    PublishRefreshCandidate,
    ReadRefreshCurrent,
    ReadRefreshReceipt,
    RecordRefreshCustody,
    ReserveRefresh,
    TraceRefresh,
)


def _adopt(attempt, request, result):
    # Commit truth is recorded before any postcommit host-currentness check.
    # Later denial may withhold an effect but cannot restore the previous stage.
    if type(request) is ReserveRefresh:
        attempt._before = result.before
        if result.reservation is not None:
            value = result.reservation
            attempt._operation, attempt._invocation = value.operation, value.invocation
            attempt._metadata, attempt._approval = value.metadata, value.approval
            attempt._ceremony_operation, attempt._ceremony_effect = (
                value.ceremony_operation,
                value.ceremony_effect,
            )
            attempt._effect = next(
                e for e in result.value.effects if e.record == attempt._invocation
            )
    elif type(request) in (DispatchRefresh, TraceRefresh):
        attempt._effect = result.value
    elif type(request) is PublishRefreshCandidate:
        attempt._committed_publication = result.value


def _acknowledge(attempt, request, result):
    from .refresh import OAuthRefreshOutcomeUnknown

    try:
        if result.receipt is None:
            # A concurrent successful refresh can make reservation unnecessary.
            # This exact branch performs no mutation and issues no new permit.
            if type(request) is not ReserveRefresh or result.reservation is not None:
                raise ValueError("Refresh command has no expected committed receipt.")
            return
        current = ReadRefreshCurrent(
            connection_id=attempt._connection_id,
            profile_id=OAUTH_AUTHORIZATION_PROFILE_ID,
            operation_id=result.receipt.payload["operation_id"],
        )
        acknowledged = attempt._closed_owner(readonly=True).read_oauth_refresh_current(
            ReadRefreshReceipt(current, result.receipt),
        )
        if acknowledged.facts.receipt != result.receipt:
            raise ValueError("Refresh command receipt differs from its actual event.")
    except BaseException as error:
        attempt._uncertain = True
        if not isinstance(error, Exception):
            raise
        raise OAuthRefreshOutcomeUnknown from None


def execute_transition(attempt, request):
    """No callback is lent to the private writer or its independent readback."""
    from .refresh import OAuthRefreshOutcomeUnknown

    live = type(request) is not RecordRefreshCustody

    def execute():
        with attempt._closed_sources() if live else nullcontext():
            attempt._owner.require_current()
            result = attempt._closed_owner(readonly=False).execute_oauth_refresh_transition(
                request,
                environment=attempt._environment,
            )
            _acknowledge(attempt, request, result)
            _adopt(attempt, request, result)
            return result

    try:
        return attempt._runtime_scope._run_while_active(execute) if live else execute()
    except TransactionOutcomeUnknownError:
        attempt._uncertain = True
        raise OAuthRefreshOutcomeUnknown from None
