"""Static credential custody for one durably dispatched catalog operation."""

from __future__ import annotations

from contextlib import closing

from branespace.app.services.secrets.mcp_bearer_response import (
    MCP_NORMALIZED_RESPONSE_LIMIT,
    McpBearerResponseCustody,
)
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.data_layer.sqlite.connections.recipient_acceptance import (
    SQLiteRecipientAcceptanceStore,
)
from branespace.data_layer.sqlite.connections.remote_catalog import SQLiteCatalogOperationStore
from branespace.data_layer.sqlite.connections.store import SQLiteConnectionStore
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    connect_readonly_database,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.connections import connection_binding_digest
from branespace.kernel.domain.substrate.secrets import SecretRef


def create_catalog_bearer_custody(context):
    current = require_catalog_bearer_current(context)

    def require_current():
        require_catalog_bearer_current(context)

    return McpBearerResponseCustody(
        operation_id=context._record.payload["operation_id"],
        source_binding_digest=context._requirement.selection.source_binding.digest,
        recipient_acceptance_digest=context._requirement.authority.payload[
            "recipient_confidentiality_acceptance_digest"
        ],
        dispatch_fence_digest=current.dispatch_fact["dispatch_fence_digest"],
        normalized_limit=MCP_NORMALIZED_RESPONSE_LIMIT,
        require_current=require_current,
        read_bearer=lambda: _read_bearer(context),
        invalidate_recipient=lambda: _invalidate(context),
        **context._record.payload["credential_fences"],
    )


def require_catalog_bearer_current(context):
    context._require_live()
    if (
        not context._acknowledged
        or context._requirement.authority.payload["bearer_response_guard_digest"] is None
    ):
        raise ValueError("catalog_bearer_unavailable")
    context._owner._require_current(context)
    with closing(connect_readonly_database(context._owner._path)) as database:
        store = SQLiteCatalogOperationStore(database, transactions=SQLiteUnitOfWork(database))
        current = store.get(context._record.payload["operation_id"])
        if current is None or current.record != context._record:
            raise ValueError("catalog_bearer_unavailable")
        store.require_dispatch_current(current)
    context._require_live()
    return current


def _read_bearer(context):
    require_catalog_bearer_current(context)
    selected = context._requirement.selection
    if context._record.payload["credential_fences"]["credential_revision"] is not None:
        from branespace.app.services.authorizations.credential_custody import OAuthCredentialVault

        authorization = context._owner._authority._oauth(selected, admission=False)
        material = OAuthCredentialVault(context._owner._vault).read_candidate(
            connection_id=selected.connection_id,
            metadata=authorization.metadata,
            require_current=lambda: require_catalog_bearer_current(context),
        )
        try:
            return material.take_access_token()
        finally:
            material.close()
    with closing(connect_readonly_database(context._owner._path)) as database:
        connection, revision = SQLiteConnectionStore(database).get_active_with_event_revision(
            selected.connection_id
        )
        if (
            revision != selected.connection_revision
            or connection_binding_digest(connection) != selected.connection_binding_digest
        ):
            raise ValueError("catalog_bearer_unavailable")
        reference = SecretRef.parse(connection.secret_refs["bearer_token"])
    vault = context._owner._vault
    value = (default_secret_vault_registry() if vault is None else vault).read_secret(reference)
    require_catalog_bearer_current(context)
    return value


def _invalidate(context):
    try:
        _persist_invalidation(context)
    except Exception:
        # Do not publish a catalog rejection separately after a failed pair.
        # The owner cannot release or reuse any live custody after this loss.
        context._reflection_fence_unconfirmed = True
        context._owner._closed.set()
        raise


def _persist_invalidation(context):
    """A reflection fence and catalog rejection commit together, even after expiry."""
    expected = (
        None if context._requirement.recipient is None else context._requirement.recipient.record
    )
    with closing(connect_existing_database(context._owner._path)) as database:
        transactions = SQLiteUnitOfWork(database)
        recipients = SQLiteRecipientAcceptanceStore(database, transactions=transactions)
        operations = SQLiteCatalogOperationStore(database, transactions=transactions)
        with transactions.transaction() as scope:
            current = operations.get(context._record.payload["operation_id"])
            if (
                current is None
                or current.record != context._record
                or current.state != "dispatch_started"
            ):
                raise ValueError("catalog_bearer_unavailable")
            invalidated = (
                None if expected is None else recipients.invalidate(scope=scope, expected=expected)
            )
            # For OAuth the consumed generation's acceptance is a projection:
            # this exact rejection invalidates it in the same committed fact.
            rejected = operations.reject(
                scope=scope, expected=current, diagnostic_code="credential_reflection_blocked"
            )
    with closing(connect_readonly_database(context._owner._path)) as database:
        transactions = SQLiteUnitOfWork(database)
        if (
            expected is not None
            and SQLiteRecipientAcceptanceStore(database, transactions=transactions).get(
                expected.payload["acceptance_id"]
            )
            != invalidated
            or SQLiteCatalogOperationStore(database, transactions=transactions).get(
                context._record.payload["operation_id"]
            )
            != rejected
        ):
            raise ValueError("catalog_bearer_invalidation_unknown")
