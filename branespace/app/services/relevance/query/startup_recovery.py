"""Reconcile abandoned query custody before this runtime can report readiness."""

import logging
from contextlib import suppress

from branespace.app.services.operational_failures.commands import service_for_connection
from branespace.app.services.operational_failures.query import publish_query_settlement
from branespace.app.services.relevance.maintenance.diagnostics import failure_evidence
from branespace.data_layer.sqlite.operational_failures.reporting_health import (
    mark_reporting_unavailable,
)
from branespace.data_layer.sqlite.relevance.queries.store import SQLiteRelevanceQueryOperationStore
from branespace.kernel.domain.relevance.query_operations import (
    RelevanceQueryOperationKind,
    RelevanceQueryOperationState,
)
from branespace.kernel.domain.substrate.operational_failures import OperationalStatusUnavailable

from .preparation_values import _timestamp
from .settlement_recovery import QuerySettlementRecoveryUnavailable

_LOGGER = logging.getLogger(__name__)


def reconcile_before_queries(owner) -> bool:
    """Keep unrelated Core work available while this owner repairs local reporting."""
    try:
        owner._recover_prior_runtime_once()
        return True
    except Exception as error:
        with suppress(Exception):
            families, sites, database_errors = failure_evidence(error)
            _LOGGER.warning(
                "relevance_query_reconciliation_failure stage=startup "
                "exception_families=%s host_sites=%s database_errors=%s",
                families,
                sites,
                database_errors,
            )
        return False


def recover_prior_runtime(owner) -> None:
    """Publish each exact abandoned attempt with its conservative terminal receipt."""
    with owner._recovery_lock:
        if owner._recovered:
            return
        while True:
            with owner._database_sessions.existing() as connection:
                service, transactions, _ = service_for_connection(connection)
                with transactions.transaction() as scope:
                    store = SQLiteRelevanceQueryOperationStore(connection)
                    records = store.list_prior_runtime_pending(
                        runtime_generation=owner._runtime_generation, limit=100
                    )
                    for record in records:
                        prepared = record.state is RelevanceQueryOperationState.PREPARED
                        if (
                            not prepared
                            and record.operation_kind is RelevanceQueryOperationKind.QUERY
                            and record.provider_plugin_id is None
                        ):
                            # Legacy custody cannot identify the observing provider.
                            # Persist the existing negative fallback before losing
                            # its active-row fence; marker failure aborts this batch.
                            mark_reporting_unavailable(owner._app_home)
                        terminal = store.terminalize(
                            operation_id=record.operation_id,
                            expected_state=record.state,
                            terminal_state=(
                                RelevanceQueryOperationState.FAILED
                                if prepared
                                else RelevanceQueryOperationState.OUTCOME_UNKNOWN
                            ),
                            failure_code="relevance.runtime_restarted",
                            now=_timestamp(owner._clock()),
                        )
                        if terminal.provider_plugin_id is not None:
                            publish_query_settlement(
                                service, terminal, terminal.provider_plugin_id, scope=scope
                            )
            if len(records) < 100:
                owner._recovered = True
                return


def require_reporting_complete(owner) -> int:
    """Read only: no receipt retry, startup reconciliation, or provider call."""
    if not owner._recovered:
        raise OperationalStatusUnavailable("Query reporting reconciliation is incomplete.")
    try:
        return owner._settlement_recovery.require_reporting_complete()
    except QuerySettlementRecoveryUnavailable:
        raise OperationalStatusUnavailable("Query receipt reporting is incomplete.") from None
