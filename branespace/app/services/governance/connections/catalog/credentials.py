"""Credential preparation and custody for one explicit catalog operation."""

from __future__ import annotations

from contextlib import nullcontext
from inspect import getattr_static

from branespace.app.services.extensions.runtime.loading.queries import (
    _revalidate_exact_provider_runtime_route,
)
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _borrow_observed_runtime_sources,
    _borrow_published_runtime_sources,
)
from branespace.app.services.extensions.runtime.mounted.scopes import (
    PluginRuntimeOperationScope,
    PluginRuntimeOperationScopeRegistry,
)
from branespace.app.services.governance.authorizations.custody.credentials import (
    OAuthCredentialVault,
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
from branespace.kernel.domain.substrate.connections import connection_binding_digest
from branespace.kernel.domain.substrate.secrets import SecretRef
from branespace.kernel.domain.tools.remote.client_selections import remote_client_selection_id

from .runtime_observation import _catalog_read_session


class RemoteCatalogOAuthRecoveryRequired(RuntimeError):
    """Credential renewal is uncertain; this catalog request was not dispatched."""


def prepare_catalog_credentials(owner, requirement, deadline, command, current=None):
    """Return whether this attempt confirmed renewal; never infer success from return alone."""
    if requirement.authority.payload["authorization_binding_digest"] is None:
        return False
    # The preceding current-authority read already established the refresh
    # window. A due renewal still acquires its own live pointer and lease.
    if current is not None and (current.refresh_at_ms is None or current.refresh_at_ms > deadline):
        return False
    from branespace.app.services.governance.authorizations.lifecycle.refresh import (
        OAuthRefreshOutcomeUnknown,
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
    try:
        result = refresh_oauth_authorization(
            home=authority._home,
            plugin_source_roots=authority._roots,
            mounted_runtime=authority._mounted,
            connection_id=requirement.selection.connection_id,
            expected_pointer_digest=value_digest(POINTER_SCHEMA_ID, oauth.snapshot.pointer),
            operation_deadline_epoch_ms=deadline,
            storage_provider=authority._provider,
            vault=owner._vault,
        )
    except OAuthRefreshOutcomeUnknown:
        raise RemoteCatalogOAuthRecoveryRequired from None
    if result.lifecycle.state == "outcome_unknown":
        raise RemoteCatalogOAuthRecoveryRequired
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
    current, metadata = require_catalog_bearer_current(context)

    def require_current():
        require_catalog_bearer_current(context)

    return _make_catalog_custody(
        context, current, require_current, lambda: _read_bearer(context, metadata)
    )


def _make_catalog_custody(context, current, require_current, read_bearer, *, scan_lifetime=None):
    return McpBearerResponseCustody(
        operation_id=context._record.payload["operation_id"],
        source_binding_digest=context._requirement.selection.source_binding.digest,
        recipient_acceptance_digest=context._requirement.authority.payload[
            "recipient_confidentiality_acceptance_digest"
        ],
        dispatch_fence_digest=current.dispatch_fact["dispatch_fence_digest"],
        normalized_limit=MCP_NORMALIZED_RESPONSE_LIMIT,
        require_current=require_current,
        require_scan_lifetime=scan_lifetime,
        read_bearer=read_bearer,
        invalidate_recipient=lambda: _invalidate(context),
        **context._record.payload["credential_fences"],
    )


def _original_oauth_release(context):
    from . import context as context_module
    from .context import _RELEASE_METHODS, _CatalogContext
    from .saved_observations import _original_source_pipeline, public_materializers_original

    if (
        type(context) is not _CatalogContext
        or type(context._scope) is not PluginRuntimeOperationScope
        or context._require_parent_current is not None
    ):
        return False
    registry = getattr(context._scope._run, "__self__", None)
    return (
        type(registry) is PluginRuntimeOperationScopeRegistry
        and getattr(context._scope._run, "__func__", None) is _SCOPE_RUN
        and context_module.create_catalog_bearer_custody is create_catalog_bearer_custody
        and context._record.payload["credential_fences"]["credential_revision"] is not None
        and context._requirement.generation._publication_metadata is not None
        and all(
            getattr_static(type(context), name) is original for name, original in _RELEASE_METHODS
        )
        and all(
            getattr_static(kind, name) is original for kind, name, original in _RELEASE_PARTICIPANTS
        )
        and all(globals()[name] is original for name, original in _RELEASE_OWNERS)
        and _original_source_pipeline(context._owner)
        and public_materializers_original()
    )


def release_catalog_oauth(context):
    """One current authorization before the vault and another immediately before releasing its result."""
    if not _original_oauth_release(context):
        return NotImplemented
    current, metadata = require_catalog_bearer_current(context)
    record, requirement, owner, scope = (
        context._record,
        context._requirement,
        context._owner,
        context._scope,
    )
    first = True
    releasing = True

    def local():
        if (
            not _original_oauth_release(context)
            or context._record is not record
            or context._requirement is not requirement
            or context._owner is not owner
            or context._scope is not scope
            or not context._acknowledged
        ):
            raise ValueError("catalog_bearer_unavailable")
        context._require_local()

    def require_current():
        nonlocal first
        if first:
            local()
            first = False
            return
        observed, selected = require_catalog_bearer_current(context)
        if releasing:
            local()
            expected_fence = current.dispatch_fact["dispatch_fence_digest"]
            if (
                selected != metadata
                or observed.record != record
                or observed.dispatch_fact["dispatch_fence_digest"] != expected_fence
            ):
                raise ValueError("catalog_bearer_unavailable")

    def read_bearer():
        if first:
            raise ValueError("catalog_bearer_unavailable")
        local()
        material = OAuthCredentialVault(owner._vault).read_candidate(
            connection_id=requirement.selection.connection_id,
            metadata=metadata,
            require_before_read=local,
            require_current=local,
        )
        try:
            return material.take_access_token()
        finally:
            material.close()

    local()
    if context._bearer is not None:
        raise ValueError("catalog_bearer_unavailable")
    custody = _make_catalog_custody(
        context, current, require_current, read_bearer, scan_lifetime=local
    )
    context._bearer = custody
    try:
        return custody.release_oauth_access_token()
    finally:
        releasing = False
        current = metadata = None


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
    with _catalog_read_session(context._owner) as storage:
        store = storage.catalog_operations
        current = context._prefix
        if current is None or current.record != context._record:
            raise ValueError("catalog_bearer_unavailable")
        store.require_dispatch_current(current)
    context._require_live()
    return current, None


def _require_oauth_bearer_current(context):
    current = _coherent_oauth_bearer_current(context)
    if current is not NotImplemented:
        return current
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
                _catalog_read_session(owner) as storage,
            ):
                current = context._prefix
                if current is None or current.record != context._record:
                    raise ValueError("catalog_bearer_unavailable")
                current, oauth = _resolve_catalog_dispatch_snapshot(
                    storage=storage,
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
                saved = storage.remote_client_selections.get(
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
                return current, oauth.metadata

        with authority._mounted.open_operation_scope() as runtime_scope:
            current = runtime_scope._run_while_active(read)
    # The reader is closed before another vault or provider boundary is crossed.
    _revalidate_exact_provider_runtime_route(
        runtime_snapshot=requirement.generation, seal=context._route
    )
    context._require_live()
    return current


def _coherent_oauth_bearer_current(context):
    """Join one callback's unchanged host validators in one fresh native cut.

    Every credential/response callback reads direct authority fresh. Canonical
    provenance may be borrowed under this operation's current change proof;
    native cleanup still precedes credential or response release.
    """
    from branespace.app.services.governance.authorizations.lifecycle.readiness import (
        _resolve_catalog_dispatch_snapshot,
    )

    from .saved_observations import _original_source_pipeline, public_materializers_original

    owner, requirement = context._owner, context._requirement
    authority, selection = owner._authority, requirement.selection
    if (
        requirement.generation._publication_metadata is None
        or not _original_source_pipeline(owner)
        or not public_materializers_original()
    ):
        return NotImplemented
    with (
        authority._lock,
        authority._options._lock,
        _borrow_observed_runtime_sources(
            home=authority._home,
            plugin_source_roots=authority._roots,
            mounted_runtime=authority._mounted,
            runtime=requirement.generation,
        ) as observed,
    ):
        if observed.source_inputs is None:
            return NotImplemented
        with (
            nullcontext()
            if context._observations is None
            else context._observations.decode_events(),
            _catalog_read_session(owner, runtime_cursor=observed.cursor) as storage,
            nullcontext()
            if context._observations is None
            else context._observations.bind_session(storage),
        ):
            storage.require_observed_history(observed.history)
            changes = storage.preparation_changes.read(cursor=observed.cursor, runtime_only=True)
            authority._options._revalidate_selection(
                selection,
                requirement.generation,
                _storage_session=storage,
                _source_inputs=observed.source_inputs,
                _prompt_observations=context._observations,
                _catalog_grant=context._record.grant,
            )
            current = context._prefix
            if current is None or current.record != context._record:
                raise ValueError("catalog_bearer_unavailable")
            current, oauth = _resolve_catalog_dispatch_snapshot(
                storage=storage,
                home=authority._home,
                roots=authority._roots,
                mounted=authority._mounted,
                selection=selection,
                expected=current,
                source_inputs=observed.source_inputs,
            )
            saved = authority._options._require_saved_selection(selection, _storage_session=storage)
        with observed.namespace_observation(changes) as namespace:
            participants = authority._prepare_catalog_participants(
                selection,
                requirement.generation,
                _source_inputs=observed.source_inputs,
                _namespace_observation=namespace,
            )
        scope, grant, _ = authority._catalog_scope_from_participants(
            selection, requirement.generation, participants, oauth=oauth, recipient=None
        )
        if (
            scope != requirement.authority
            or grant != requirement.grant
            or saved != requirement.saved_selection
        ):
            raise RemoteCatalogAuthorityUnavailable("remote_catalog_requirement_stale")
        observed.require_current()
    _revalidate_exact_provider_runtime_route(
        runtime_snapshot=requirement.generation, seal=context._route
    )
    context._require_live()
    return current, oauth.metadata


def _read_bearer(context, metadata):
    # McpBearerResponseCustody admits this fixed callback immediately before
    # entry. The OAuth vault still checks freshly before and after its read.
    selected = context._requirement.selection
    if context._record.payload["credential_fences"]["credential_revision"] is not None:
        from branespace.app.services.governance.authorizations.custody.credentials import (
            OAuthCredentialVault,
        )

        def require_current():
            _, observed = require_catalog_bearer_current(context)
            if metadata is None or observed != metadata:
                raise ValueError("catalog_bearer_unavailable")

        material = OAuthCredentialVault(context._owner._vault).read_candidate(
            connection_id=selected.connection_id,
            metadata=metadata,
            require_current=require_current,
        )
        try:
            return material.take_access_token()
        finally:
            material.close()
    with _catalog_read_session(context._owner) as storage:
        connection, revision = storage.connections.get_active_with_event_revision(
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
    with context._owner._provider.session() as storage:
        recipients, operations = storage.recipient_acceptance, storage.catalog_operations
        with storage.transaction() as scope:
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
    with _catalog_read_session(context._owner) as storage:
        if (
            expected is not None
            and storage.recipient_acceptance.get(expected.payload["acceptance_id"]) != invalidated
            or storage.catalog_operations.get(context._record.payload["operation_id"]) != rejected
        ):
            raise ValueError("catalog_bearer_invalidation_unknown")


_SCOPE_RUN = PluginRuntimeOperationScopeRegistry._run_while_accepting
_RELEASE_PARTICIPANTS = tuple(
    (kind, name, getattr_static(kind, name))
    for kind, names in (
        (PluginRuntimeOperationScope, ("_run_while_active",)),
        (OAuthCredentialVault, ("__init__", "read_candidate", "_reference")),
        (
            McpBearerResponseCustody,
            ("__init__", "release_oauth_access_token", "_release_bearer", "_require_live"),
        ),
    )
    for name in names
)
_RELEASE_OWNERS = tuple(
    (name, globals()[name])
    for name in (
        "require_catalog_bearer_current",
        "_coherent_oauth_bearer_current",
        "_require_oauth_bearer_current",
        "create_catalog_bearer_custody",
        "_make_catalog_custody",
        "McpBearerResponseCustody",
        "OAuthCredentialVault",
    )
)
