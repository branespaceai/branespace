"""Durable query completion and its atomic operational-status observation."""

from collections.abc import Callable
from contextlib import suppress

from branespace.app.services.operational_failures.commands import (
    mark_reporting_unavailable,
    service_for_connection,
)
from branespace.app.services.operational_failures.query import publish_query_settlement
from branespace.data_layer.sqlite.relevance.queries.store import SQLiteRelevanceQueryOperationStore
from branespace.kernel.domain.relevance.query_operations import RelevanceQueryOperationState

from .preparation_values import _timestamp


def settle_query_operation(
    owner,
    operation,
    *,
    succeeded: bool,
    failure_code: str,
    provider_plugin_id: str | None = None,
    completion_proven: bool = False,
    completion_required: bool = False,
    response=None,
    captured=None,
    availability_is_current: Callable[[], bool] | None = None,
) -> None:
    try:
        with owner._database_sessions.existing() as connection:
            service, transactions, _ = service_for_connection(connection)
            with transactions.transaction() as scope:
                store = SQLiteRelevanceQueryOperationStore(connection)
                current = store.get(operation.operation_id)
                if current is None or current.is_terminal:
                    return
                available = False
                if (
                    succeeded
                    and completion_proven
                    and response is not None
                    and response.payload["state"] == "ready"
                    and response.payload["coverage"] == "complete"
                    and response.payload["freshness"] == "current"
                    and availability_is_current is not None
                ):
                    # This callback reads local owner fences only. No model or
                    # provider invocation may run inside the settlement transaction.
                    with suppress(Exception):
                        available = availability_is_current() is True
                if current.state is RelevanceQueryOperationState.PREPARED:
                    terminal = RelevanceQueryOperationState.FAILED
                    available = False
                elif succeeded and (completion_proven or not completion_required):
                    terminal = RelevanceQueryOperationState.SUCCEEDED
                elif completion_proven:
                    terminal = RelevanceQueryOperationState.RESPONSE_REJECTED
                else:
                    terminal = RelevanceQueryOperationState.OUTCOME_UNKNOWN
                    if succeeded:
                        failure_code = "relevance.invocation.child_outcome_unconfirmed"
                current = store.terminalize(
                    operation_id=current.operation_id,
                    expected_state=current.state,
                    terminal_state=terminal,
                    failure_code=None
                    if terminal is RelevanceQueryOperationState.SUCCEEDED
                    else failure_code,
                    availability_proven=available,
                    now=_timestamp(owner._clock()),
                )
                if provider_plugin_id is not None:
                    publish_query_settlement(
                        service, current, provider_plugin_id, captured=captured, scope=scope
                    )
    except Exception:
        # Never invent terminal certainty after a failed commit. Startup keeps
        # an unfinished invocation unknown, without replaying it.
        mark_reporting_unavailable(owner._app_home)
