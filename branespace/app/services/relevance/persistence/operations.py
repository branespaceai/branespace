"""One selected history and transaction for query admission and reporting."""

from contextlib import contextmanager
from dataclasses import asdict

from branespace.app.services.operational_failures.commands import (
    service_for_session,
)
from branespace.app.services.relevance.sources.storage import (
    relevance_source_read,
    relevance_source_storage,
    require_relevance_storage_provider,
    runtime_relevance_storage_binding,
)
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrantStatus
from branespace.kernel.domain.relevance.query_history import query_identity_matches
from branespace.kernel.domain.relevance.query_operations import RelevanceQueryOperationKind
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission, CoreStorageUnavailable
from branespace.kernel.services.permissions.scoped_grants import effective_scoped_grant


class ReceiptIdentityUnavailable(ValueError):
    """Retained metadata cannot prove custody of the durable operation."""


def require_same_operation(operation, current) -> None:
    if not query_identity_matches(operation, current):
        raise ReceiptIdentityUnavailable("Query receipt identity is unavailable.")
    if (
        operation.authority_scope_digest is not None
        and operation.authority_scope_digest != current.authority_scope_digest
    ):
        raise ReceiptIdentityUnavailable("Query receipt authority is unavailable.")


class QueryStorage:
    def __init__(self, source, *, principal=None):
        self.source, self.session = source, source.session
        self.history, self.principal = source.history, source.principal
        if principal is not None and self.principal != principal:
            raise CoreStorageUnavailable("Query owner private scope changed.")
        self.service, _, _ = service_for_session(self.session, expected_history=self.history)
        self.queries = self.session.relevance_queries

    def snapshot(self):
        return self.source.snapshot()

    def transaction(self):
        return self.source.transaction()

    def retained_operation(self, operation):
        current = self.queries.get(operation.operation_id)
        require_same_operation(operation, current)
        self.require_operation(current)
        return current

    def require_operation(self, operation):
        if operation.focus_session_id is None:
            if operation.operation_kind is not RelevanceQueryOperationKind.READINESS:
                raise CoreStorageUnavailable("Query private conversation is unavailable.")
        elif self.session.ownership.get_owned(operation.focus_session_id, self.principal) is None:
            # Settlement may outlive archive/deletion; retained canonical ownership
            # still identifies its private custodian without reopening the data.
            raise CoreStorageUnavailable("Query private conversation is unavailable.")


@contextmanager
def query_storage(owner, *, readonly=False):
    provider = require_relevance_storage_provider(owner._storage_provider)
    with relevance_source_storage(
        provider=provider,
        readonly=readonly,
        expected_history=owner._storage_history,
    ) as source:
        yield QueryStorage(source, principal=getattr(owner, "_storage_principal", None))


def bind_query_storage(owner, *, provider=None, expected_history=None):
    provider, expected_history = runtime_relevance_storage_binding(
        owner._mounted_runtime,
        owner._app_home,
        provider=provider,
        expected_history=expected_history,
    )
    owner._storage_provider = require_relevance_storage_provider(provider)
    owner._storage_history = expected_history
    with query_storage(owner, readonly=True) as storage:
        owner._storage_history, owner._storage_principal = storage.history, storage.principal


def require_retained_query_selection(owner):
    if owner._storage_provider is None or owner._storage_history is None:
        raise CoreStorageUnavailable("Query storage binding is unavailable.")


def matching_query_grants(owner, *, storage=None, **key):
    require_retained_query_selection(owner)
    if storage is not None:
        return _session_query_grants(storage, key)
    with query_storage(owner, readonly=True) as storage, storage.snapshot():
        return _session_query_grants(storage, key)


def _session_query_grants(storage, key):
    state = storage.session.scoped_permissions.get_current_with_event_revision(**key)
    record = effective_scoped_grant(storage.history, *state)
    return (
        ()
        if record is None or record.status is not ScopedPermissionGrantStatus.ACTIVE
        else (record,)
    )


def query_grant_revision(owner, grant, *, storage=None):
    """Current canonical occurrence, including equal-value revoke/regrant cycles."""
    if storage is None:
        if (
            type(getattr(owner, "_storage_history", None)) is CoreHistoryAdmission
            and type(getattr(owner, "_storage_principal", None)) is PrincipalScope
        ):
            from .query_reads import RelevanceQueryGrantReads

            reads = RelevanceQueryGrantReads(owner)
            with reads.scope():
                return reads.closed_revision(grant)
        with query_storage(owner, readonly=True) as storage, storage.snapshot():
            return query_grant_revision(owner, grant, storage=storage)
    if storage.session is None:
        raise CoreStorageUnavailable("Selected query grant revision is unavailable.")
    record, revision = storage.session.scoped_permissions.get_current_with_event_revision(
        **asdict(grant)
    )
    record = effective_scoped_grant(storage.history, record, revision)
    return (
        revision
        if record is not None
        and record.status is ScopedPermissionGrantStatus.ACTIVE
        and record.to_grant() == grant
        else None
    )


@contextmanager
def query_storage_read(owner):
    """Compose one read with the original selected history and private owner.

    The caller's complete snapshot lives inside this admission. No observation
    or permission answer survives the native owner's release.
    """
    require_retained_query_selection(owner)
    provider = require_relevance_storage_provider(owner._storage_provider)
    history, principal = owner._storage_history, owner._storage_principal
    with relevance_source_read(provider=provider, expected_history=history) as source:
        storage = QueryStorage(source, principal=principal)
        with storage.snapshot():
            yield storage
    if (
        owner._storage_provider is not provider
        or owner._storage_history != history
        or owner._storage_principal != principal
    ):
        raise CoreStorageUnavailable("Query read changed its selected owner.")
