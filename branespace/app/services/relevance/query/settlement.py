"""Durable query completion and its atomic operational-status observation."""

import logging
from collections.abc import Callable
from contextlib import contextmanager, suppress
from uuid import UUID

from branespace.app.services.operational_failures.commands import (
    mark_reporting_unavailable,
)
from branespace.app.services.operational_failures.query import publish_query_settlement
from branespace.app.services.relevance.maintenance.diagnostics import failure_evidence
from branespace.app.services.relevance.persistence.operations import (
    QueryStorage,
    ReceiptIdentityUnavailable,
    require_retained_query_selection,
)
from branespace.app.services.relevance.sources.storage import (
    RelevanceSourceStorage,
    require_relevance_storage_provider,
)
from branespace.kernel.domain.relevance.query_operations import (
    RelevanceQueryOperationRecord,
    RelevanceQueryOperationState,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

from .preparation_values import _timestamp

_LOGGER = logging.getLogger(__name__)


@contextmanager
def _settlement_owner(owner):
    with _deferred_settlement_owner(owner) as value:
        yield value


@contextmanager
def _deferred_settlement_owner(owner):
    """Keep the availability witness on its original lease across the callback."""
    require_retained_query_selection(owner)
    provider = require_relevance_storage_provider(owner._storage_provider)
    history, principal = owner._storage_history, owner._storage_principal
    with provider.session() as session:

        @contextmanager
        def writer():
            with session.transaction() as scope:
                session.require_participants(scope)
                source = RelevanceSourceStorage(
                    session=session, expected_history=history, existing_snapshot=True
                )
                storage = QueryStorage(source, principal=principal)
                yield storage, scope
                source._require_current(scope)

        yield session.relevance_queries, writer
    receipt = getattr(session, "_fact_cleanup_receipt", None)
    if receipt is not None and receipt.confirmed is not True:
        raise CoreStorageUnavailable("Query settlement cleanup was not confirmed.")


def _report_settlement_failure(operation, error: Exception) -> None:
    """Log host locations only; diagnostics cannot settle or replay a query."""
    with suppress(Exception):
        operation_id = "unavailable"
        candidate = getattr(operation, "operation_id", None)
        if type(candidate) is str and len(candidate) == 36:
            with suppress(ValueError):
                if str(UUID(candidate)) == candidate:
                    operation_id = candidate
        families, sites, database_errors = failure_evidence(error)
        _LOGGER.warning(
            "relevance_query_settlement_failure operation=%s stage=settle "
            "exception_families=%s host_sites=%s database_errors=%s",
            operation_id,
            families,
            sites,
            database_errors,
        )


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
    _retained_reporting_custody: bool = False,
) -> bool:
    try:
        with _settlement_owner(owner) as (store, writer):
            availability_revision = None
            if (
                succeeded
                and completion_proven
                and response is not None
                and response.payload["state"] == "ready"
                and response.payload["coverage"] == "complete"
                and response.payload["freshness"] == "current"
                and availability_is_current is not None
            ):
                # Discovery and owner checks may be slow. Never hold Core's
                # writer while they inspect local state on other connections.
                # A concurrent commit invalidates only incident-recovery proof,
                # not the already observed query result or its terminal receipt.
                with suppress(Exception):
                    candidate = store.capture_availability_revision()
                    if availability_is_current() is True:
                        availability_revision = candidate
            with writer() as (storage, scope):
                current = storage.retained_operation(operation)
                if current.provider_plugin_id is not None:
                    if provider_plugin_id not in (None, current.provider_plugin_id):
                        raise ReceiptIdentityUnavailable("Query receipt provider is unavailable.")
                    provider_plugin_id = current.provider_plugin_id
                if current.is_terminal:
                    return True
                available = (
                    availability_revision is not None
                    and store.availability_revision_matches(availability_revision)
                )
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
                        storage.service, current, provider_plugin_id, captured=captured, scope=scope
                    )
        return True
    except Exception as error:
        # Never invent terminal certainty after a failed commit. Startup keeps
        # an unfinished invocation unknown, without replaying it.
        _report_settlement_failure(operation, error)
        if not _retained_reporting_custody or isinstance(error, ReceiptIdentityUnavailable):
            mark_reporting_unavailable(owner._app_home)
        return False


def settle_query_operation_with_recovery(owner, operation, **values) -> None:
    """Retain only local terminal facts after a failed receipt write."""
    recovery = getattr(owner, "_settlement_recovery", None)
    if recovery is None:
        settle_query_operation(owner, operation, **values)
        return
    with recovery.claim(operation.operation_id) as claimed:
        if not claimed:
            if not recovery.has_custody(operation.operation_id):
                settle_query_operation(owner, operation, **values)
            return
        retained_custody = (
            type(operation) is RelevanceQueryOperationRecord
            and operation.provider_plugin_id is not None
        )
        if settle_query_operation(
            owner, operation, _retained_reporting_custody=retained_custody, **values
        ):
            recovery.settled(operation.operation_id)
            return
        # Do not retain provider responses, query/focus text, or callbacks that
        # captured disclosure/currentness context. A later receipt can release
        # this exact route, but cannot resolve an incident from stale availability.
        terminal_values = {
            key: values[key]
            for key in (
                "succeeded",
                "failure_code",
                "provider_plugin_id",
                "completion_proven",
                "completion_required",
            )
            if key in values
        }
        recovery.recover(
            operation.operation_id,
            lambda: settle_query_operation(
                owner,
                operation,
                _retained_reporting_custody=retained_custody,
                **terminal_values,
            ),
        )
