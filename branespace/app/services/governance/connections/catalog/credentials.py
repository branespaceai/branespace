"""Credential preparation and custody for one explicit catalog operation."""

from __future__ import annotations

from contextlib import closing

from branespace.app.services.extensions.runtime.loading.queries import (
    _revalidate_exact_provider_runtime_route,
)
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _borrow_published_runtime_sources,
)
from branespace.app.services.governance.connections.catalog.authority import (
    RemoteCatalogAuthorityUnavailable,
    RemoteCatalogOAuthReauthorizationRequired,
)
from branespace.app.services.governance.secrets.mcp_bearer_response import (
    MCP_NORMALIZED_RESPONSE_LIMIT,
    McpBearerResponseCustody,
)
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    connect_readonly_database,
)
from branespace.data_layer.sqlite.governance.connections.recipient_acceptance import (
    SQLiteRecipientAcceptanceStore,
)
from branespace.data_layer.sqlite.governance.connections.remote_catalog import (
    SQLiteCatalogOperationStore,
)
from branespace.data_layer.sqlite.governance.connections.remote_client_selections import (
    SQLiteRemoteClientSelectionStore,
)
from branespace.data_layer.sqlite.governance.connections.store import SQLiteConnectionStore
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.connections import connection_binding_digest
from branespace.kernel.domain.substrate.secrets import SecretRef
from branespace.kernel.domain.tools.remote.client_selections import remote_client_selection_id


def prepare_catalog_credentials(owner, requirement, deadline, command):
    """Return whether this attempt confirmed renewal; never infer success from return alone."""
    if requirement.authority.payload["authorization_binding_digest"] is None:
        return False
    from branespace.app.services.governance.authorizations.lifecycle.refresh import (
        OAuthRefreshUnavailable,
        refresh_oauth_authorization,
    )
    from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.credentials import (
        POINTER_SCHEMA_ID,
    )
    from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
        value_digest,
    )

    authority = owner._authority
    oauth = authority._oauth(requirement.selection, maintenance=True)
    if oauth.snapshot.lifecycle.state != "refreshing" and not (
        oauth.metadata.payload["refresh_available"]
        and oauth.metadata.payload["expires_at_epoch_ms"] <= deadline + 60_000
    ):
        return False
    owner._require_command_current(command)
    result = refresh_oauth_authorization(
        home=authority._home,
        plugin_source_roots=authority._roots,
        mounted_runtime=authority._mounted,
        connection_id=requirement.selection.connection_id,
        expected_pointer_digest=value_digest(POINTER_SCHEMA_ID, oauth.snapshot.pointer),
        operation_deadline_epoch_ms=deadline,
    )
    if result.lifecycle.state == "action_required":
        raise RemoteCatalogOAuthReauthorizationRequired("remote_oauth_reauthorization_required")
    if (
        result.lifecycle.state != "ready"
        or result.pointer is None
        or result.lease.operation_id is not None
        or result.lease.unresolved
    ):
        raise OAuthRefreshUnavailable
    return (
        result.operations[-1].state.outcome == "succeeded"
        and result.binding == oauth.snapshot.binding
        and all(
            requirement.authority.payload[key] == value for key, value in oauth.commitments.items()
        )
    )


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
    if context._record.payload["credential_fences"]["credential_revision"] is not None:
        return _require_oauth_bearer_current(context)
    context._owner._require_current(context)
    with closing(connect_readonly_database(context._owner._path)) as database:
        store = SQLiteCatalogOperationStore(database, transactions=SQLiteUnitOfWork(database))
        current = store.get(context._record.payload["operation_id"])
        if current is None or current.record != context._record:
            raise ValueError("catalog_bearer_unavailable")
        store.require_dispatch_current(current)
    context._require_live()
    return current


def _require_oauth_bearer_current(context):
    from branespace.app.services.governance.authorizations.lifecycle.readiness import (
        _resolve_catalog_dispatch_snapshot,
    )

    owner, requirement = context._owner, context._requirement
    authority, selection = owner._authority, requirement.selection
    with authority._lock:
        # Finish materialization before opening the final canonical read. A later
        # callback repeats this whole sequence; nothing is retained on custody.
        authority._options._revalidate_selection(selection, requirement.generation)
        if authority._options._require_saved_selection(selection) != requirement.saved_selection:
            raise RemoteCatalogAuthorityUnavailable("remote_catalog_requirement_stale")
        participants = authority._prepare_catalog_participants(selection, requirement.generation)

        def read():
            with (
                _borrow_published_runtime_sources(
                    home=authority._home,
                    plugin_source_roots=authority._roots,
                    mounted_runtime=authority._mounted,
                    runtime=requirement.generation,
                ) as source_inputs,
                closing(connect_readonly_database(owner._path)) as database,
            ):
                transactions = SQLiteUnitOfWork(database)
                with sqlite_read_snapshot(database):
                    store = SQLiteCatalogOperationStore(database, transactions=transactions)
                    current = store.get(context._record.payload["operation_id"])
                    if current is None or current.record != context._record:
                        raise ValueError("catalog_bearer_unavailable")
                    current, oauth = _resolve_catalog_dispatch_snapshot(
                        database=database,
                        transactions=transactions,
                        home=authority._home,
                        roots=authority._roots,
                        mounted=authority._mounted,
                        selection=selection,
                        expected=current,
                        source_inputs=source_inputs,
                    )
                    scope, grant, _ = authority._catalog_scope_from_participants(
                        selection, requirement.generation, participants, oauth=oauth, recipient=None
                    )
                    saved = SQLiteRemoteClientSelectionStore(
                        database, transactions=transactions
                    ).get(
                        remote_client_selection_id(
                            source_id=selection.source_binding.payload["source_id"],
                            connection_id=selection.connection_id,
                        )
                    )
                    if (
                        scope != requirement.authority
                        or grant != requirement.grant
                        or saved != requirement.saved_selection
                    ):
                        raise RemoteCatalogAuthorityUnavailable("remote_catalog_requirement_stale")
                    return current

        with authority._mounted.open_operation_scope() as runtime_scope:
            current = runtime_scope._run_while_active(read)
    # The reader is closed before another vault or provider boundary is crossed.
    _revalidate_exact_provider_runtime_route(
        runtime_snapshot=requirement.generation, seal=context._route
    )
    context._require_live()
    return current


def _read_bearer(context):
    require_catalog_bearer_current(context)
    selected = context._requirement.selection
    if context._record.payload["credential_fences"]["credential_revision"] is not None:
        from branespace.app.services.governance.authorizations.custody.credentials import (
            OAuthCredentialVault,
        )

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
