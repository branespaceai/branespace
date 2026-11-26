"""Exact bearer custody for one acknowledged remote tool dispatch."""

from __future__ import annotations

from inspect import getattr_static
from threading import Lock, RLock
from time import time_ns

from branespace.app.services.governance.authorizations.custody.credentials import (
    OAuthCredentialVault,
)
from branespace.app.services.governance.local_access.web_shell_presenter.registry import (
    InMemoryWebShellPresenterRegistry,
)
from branespace.app.services.governance.local_access.web_shell_presenter.tool_operation_sessions import (
    _ToolOperationPresenterSessions,
)
from branespace.app.services.governance.remote_channels.presenter import _RemoteRunPresenter
from branespace.app.services.governance.secrets.mcp_bearer_response import McpBearerResponseCustody
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.kernel.domain.substrate.connections import connection_binding_digest
from branespace.kernel.domain.substrate.secrets import SecretRef
from branespace.kernel.domain.tools.agent.values.primitives import MAX_RESULT_BYTES

MCP_NORMALIZED_TOOL_RESPONSE_LIMIT = 6 * MAX_RESULT_BYTES + 4096


def create_tool_bearer_custody(context):
    require_tool_bearer_current(context)
    observation = context._prepared._binding_observation(
        admitted_run=True, _prompt_observations=context._observations
    )
    return _make_custody(
        context,
        observation,
        require_current=lambda: require_tool_bearer_current(context),
        read_bearer=lambda: _read_bearer(context, observation.selection),
    )


def _make_custody(context, observation, *, require_current, read_bearer, scan_lifetime=None):
    binding = context._prepared.binding.payload
    candidate = observation.recipient
    if binding["authentication_class"] == "static_bearer" and (
        candidate is None
        or candidate.record.digest != binding["recipient_confidentiality_acceptance_digest"]
        or candidate.record.payload["bearer_response_guard_digest"]
        != binding["bearer_response_guard_digest"]
    ):
        raise ValueError("tool_bearer_unavailable")
    current = context._owner._journal.inspect(context._seal)
    return McpBearerResponseCustody(
        operation_id=current.reservation.payload["invocation_id"],
        source_binding_digest=binding["remote_source_binding_digest"],
        recipient_acceptance_digest=binding["recipient_confidentiality_acceptance_digest"],
        dispatch_fence_digest=current.dispatch["dispatch_fence_digest"],
        normalized_limit=MCP_NORMALIZED_TOOL_RESPONSE_LIMIT,
        require_current=require_current,
        require_scan_lifetime=scan_lifetime,
        read_bearer=read_bearer,
        invalidate_recipient=lambda: _invalidate(
            context, None if candidate is None else candidate.record
        ),
        **current.reservation.payload["oauth_fences"],
    )


def release_prepared_bearer(context, *, requirement_name=None):
    """One fixed private acquisition, then independent admission after the vault.

    The public custody methods and all response edges retain their ordinary
    checks. Only their immediate first check consumes the acquisition performed
    here; no observation survives this call or supplies later authority.
    """
    if not _original_bearer_path(context):
        return NotImplemented
    context._require_live(provider=True)
    if not context._acknowledged or context._bearer is not None:
        raise ValueError("tool_bearer_unavailable")
    owner, prepared, seal = context._owner, context._prepared, context._seal
    binding, catalog = prepared.binding, prepared._catalog
    owner._require_network_current(context)
    observation, authorization, connection = owner._journal._acquire_bearer_inputs(context)
    if (
        not _original_bearer_path(context)
        or context._bearer is not None
        or context._owner is not owner
        or context._prepared is not prepared
        or context._seal is not seal
    ):
        raise ValueError("tool_bearer_unavailable")
    first, releasing = True, True

    def local():
        if not _original_bearer_path(context):
            raise ValueError("tool_bearer_unavailable")
        context._require_local(provider=True)
        if (
            context._owner is not owner
            or context._prepared is not prepared
            or context._seal is not seal
            or not context._acknowledged
            or prepared.binding is not binding
            or prepared._catalog is not catalog
        ):
            raise ValueError("tool_bearer_unavailable")

    def current():
        nonlocal first
        if first:
            # No callback or effect separates this exact acquisition from
            # custody construction and entry. The next call is always fresh.
            first = False
            local()
        else:
            if releasing and not _original_bearer_path(context):
                raise ValueError("tool_bearer_unavailable")
            require_tool_bearer_current(context)

    def read():
        if first:
            raise ValueError("tool_bearer_unavailable")
        local()
        if authorization is not None:
            material = OAuthCredentialVault(prepared._catalog._vault).read_candidate(
                connection_id=observation.selection.connection_id,
                metadata=authorization.metadata,
                require_current=local,
                require_before_read=local,
            )
            try:
                return material.take_access_token()
            finally:
                material.close()
        reference = SecretRef.parse(connection.secret_refs["bearer_token"])
        vault = prepared._catalog._vault
        value = (default_secret_vault_registry() if vault is None else vault).read_secret(reference)
        local()
        return value

    custody = _make_custody(
        context,
        observation,
        require_current=current,
        read_bearer=read,
        scan_lifetime=context._require_live,
    )
    context._bearer = custody
    try:
        return (
            custody.release_oauth_access_token()
            if requirement_name is None
            else custody.release_static_bearer(requirement_name)
        )
    finally:
        # The later raw/normalized guards retain only the ordinary live owner.
        releasing = False
        observation = authorization = connection = None


def _read_bearer_inputs(context, phase):
    """Called only inside the journal's existing native currentness read."""
    prepared, journal = context._prepared, context._owner._journal
    if not _original_bearer_path(context):
        raise ValueError("tool_bearer_unavailable")
    journal._require_storage(phase)
    checkpoint = phase.session.transactions.phase_checkpoint(phase.scope)
    authorization, connection = None, None
    oauth = prepared.binding.payload["authentication_class"] == "oauth_bearer"
    from branespace.app.services.governance.connections.catalog.saved_observations import (
        _READ_OAUTH,
    )

    carry = (
        oauth
        and phase.supports_stable_reads()
        and getattr(prepared._catalog._authority._oauth, "__func__", None) is _READ_OAUTH
    )
    checked = prepared._binding_observation(
        admitted_run=True,
        _storage_session=phase.session,
        _transaction_scope=phase.scope,
        _prompt_observations=context._observations,
        **({"_with_authorization": True} if carry else {}),
    )
    observation, authorization = checked if carry else (checked, None)
    if oauth:
        if authorization is None:
            authorization = prepared._catalog._authority._oauth(
                observation.selection,
                admission=False,
                storage_session=phase.session,
                transaction_scope=phase.scope,
            )
        else:
            from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization import (
                direct_environment,
            )

            # The binding owner just checked these exact source, pointer and recipient
            # rows in this snapshot. Wall time still advances during local validation.
            direct_environment.require_resource_credential(
                metadata=authorization.metadata,
                now_epoch_ms=time_ns() // 1_000_000,
                admission=False,
            )
    else:
        connection, revision = phase.session.connections.get_active_with_event_revision(
            observation.selection.connection_id
        )
        if (
            revision != observation.selection.connection_revision
            or connection_binding_digest(connection)
            != observation.selection.connection_binding_digest
        ):
            raise ValueError("tool_bearer_unavailable")
    phase.session.transactions.require_phase_unchanged(phase.scope, checkpoint)
    return observation, authorization, connection


def _original_bearer_path(context):
    from branespace.app.services.agents.tools.authority.binding_observation import (
        _original_methods,
        _plain_fields,
        original_profile_configuration,
    )
    from branespace.app.services.agents.tools.execution.operations import (
        _BEARER_READ_IMPLEMENTATIONS,
        FunctionToolInvocationJournal,
    )
    from branespace.app.services.governance.connections.catalog.bindings import (
        _TRANSFER_IMPLEMENTATIONS,
        PreparedRemoteFunctionTool,
    )
    from branespace.app.services.governance.connections.catalog.saved_observations import (
        _original_source_pipeline,
        public_materializers_original,
    )

    from .tools import _BEARER_IMPLEMENTATIONS, RemoteFunctionToolExecutor, _InvokeContext

    if (
        type(context) is not _InvokeContext
        or not _plain_fields(context, ("_owner", "_prepared", "_seal", "_bearer", "_acknowledged"))
        or type(context._owner) is not RemoteFunctionToolExecutor
        or not _plain_fields(context._owner, ("_journal", "_admission"))
        or type(context._owner._journal) is not FunctionToolInvocationJournal
        or not _plain_fields(context._owner._journal, ("_operation_approvals", "_history"))
    ):
        return False
    owner, journal = context._owner, context._owner._journal
    for target, methods in (
        (context, _BEARER_IMPLEMENTATIONS[0]),
        (owner, _BEARER_IMPLEMENTATIONS[1]),
        (journal, _BEARER_READ_IMPLEMENTATIONS),
    ):
        for name, original in methods:
            if getattr_static(type(target), name, None) is not original:
                return False
            method = getattr(target, name)
            if (
                getattr(method, "__func__", None) is not original
                or getattr(method, "__self__", None) is not target
            ):
                return False
    if (
        any(
            getattr_static(kind, name) is not original
            for kind, name, original in _CUSTODY_IMPLEMENTATIONS
        )
        or any(globals().get(name) is not original for name, original in _LOCAL_IMPLEMENTATIONS)
        or not journal._uses_selected_revalidation(settlement=False)
        or not _original_presenter_guard(journal)
    ):
        return False
    prepared = context._prepared
    if (
        type(prepared) is not PreparedRemoteFunctionTool
        or not _plain_fields(prepared, ("binding", "_catalog", "_route"))
        or any(
            getattr_static(type(prepared), name, None) is not original
            for name, original in _TRANSFER_IMPLEMENTATIONS
        )
        or not _original_methods(prepared, _TRANSFER_IMPLEMENTATIONS)
        or owner._admission._remote_tools.get(prepared.binding.digest) is not prepared
        or not _original_source_pipeline(prepared._catalog)
        or not public_materializers_original()
    ):
        return False
    publication = prepared._route._runtime_snapshot._publication_metadata
    live = owner._admission._read_current_boundary.__self__
    profile = live._profile
    # This owner freshly acquires all inputs in its own phase. It does not
    # borrow another catalog's phase or require identical provider instances.
    return (
        publication is not None
        and publication.history == journal._history
        and prepared._route._runtime_snapshot is profile.agent.generation
        and prepared._catalog._mounted is profile.mounted_runtime
        and original_profile_configuration(profile)
    )


def _original_presenter_guard(journal):
    from branespace.app.services.agents.tools.authority.binding_observation import _plain_fields
    from branespace.app.services.agents.tools.authority.operation_approval import (
        _PENDING_FACTS_DISPATCH,
        FunctionToolOperationApprovals,
    )
    from branespace.app.services.agents.tools.execution.operations import _BEARER_CALLBACK_GATE

    guard = journal._operation_approvals
    if (
        journal._with_presenter.__func__.__globals__.get("plugin_runtime_callback_gate")
        is not _BEARER_CALLBACK_GATE
        or type(_BEARER_CALLBACK_GATE.__wrapped__.__globals__.get("_PLUGIN_RUNTIME_IMPORT_LOCK"))
        is not _LOCK_TYPE
    ):
        return False
    if guard is None:
        return True
    if (
        type(guard) is not FunctionToolOperationApprovals
        or not _plain_fields(
            guard, ("_journal", "_remote", "_cli_lock", "_presenters", "_presenter_origin")
        )
        or guard._journal is not journal
        or getattr_static(type(guard), "_guard_admission", None)
        is not dict(_PENDING_FACTS_DISPATCH)["_guard_admission"]
        or getattr(guard._guard_admission, "__self__", None) is not guard
        or getattr(guard._guard_admission, "__func__", None)
        is not dict(_PENDING_FACTS_DISPATCH)["_guard_admission"]
    ):
        return False
    if guard._remote is not None:
        return (
            type(guard._remote) is _RemoteRunPresenter
            and _plain_fields(guard._remote, ("_lock",))
            and type(guard._remote._lock) is _LOCK_TYPE
            and _original_guard_method(guard._remote, "run_while_current")
        )
    if guard._presenter_origin == "local.cli":
        return type(guard._cli_lock) is _LOCK_TYPE
    registry = guard._presenters
    if (
        type(registry) is not InMemoryWebShellPresenterRegistry
        or not _plain_fields(registry, ("_lock", "_tool_presenters"))
        or type(registry._lock) is not _WEB_LOCK_TYPE
        or not _original_guard_method(registry, "run_while_tool_operation_session_active")
    ):
        return False
    sessions = registry._tool_presenters
    return (
        type(sessions) is _ToolOperationPresenterSessions
        and _plain_fields(sessions, ("_owner",))
        and sessions._owner is registry
        and _original_guard_method(sessions, "run_while_active")
    )


def _original_guard_method(owner, name):
    if getattr_static(type(owner), name, None) is not _GUARD_IMPLEMENTATIONS[type(owner), name]:
        return False
    method = getattr(owner, name)
    return (
        getattr(method, "__self__", None) is owner
        and getattr(method, "__func__", None) is _GUARD_IMPLEMENTATIONS[type(owner), name]
    )


def require_tool_bearer_current(context):
    context._require_live()
    if not context._acknowledged or context._prepared.binding.payload[
        "authentication_class"
    ] not in {"static_bearer", "oauth_bearer"}:
        raise ValueError("tool_bearer_unavailable")
    context._owner._require_current(context, settlement=not context._provider_open, bearer=True)
    current = context._owner._journal.inspect(context._seal)
    if current.dispatch is None or current.settlement is not None:
        raise ValueError("tool_bearer_unavailable")
    context._require_live()


def _read_bearer(context, selected):
    # McpBearerResponseCustody admits this fixed callback immediately before
    # entry. The OAuth vault still checks freshly before and after its read.
    if context._prepared.binding.payload["authentication_class"] == "oauth_bearer":
        catalog = context._prepared._catalog
        with context._owner._admission._storage.read("remote_tool_bearer_authorization") as phase:
            authorization = catalog._authority._oauth(
                selected, admission=False, storage_session=phase.session
            )
        material = OAuthCredentialVault(catalog._vault).read_candidate(
            connection_id=selected.connection_id,
            metadata=authorization.metadata,
            require_current=lambda: require_tool_bearer_current(context),
        )
        try:
            return material.take_access_token()
        finally:
            material.close()
    journal = context._owner._journal
    storage = journal._storage
    with storage.read("remote_tool_bearer_binding") as phase:
        journal._require_storage(phase)
        connections = phase.session.connections
        connection, revision = connections.get_active_with_event_revision(selected.connection_id)
    if (
        revision != selected.connection_revision
        or connection_binding_digest(connection) != selected.connection_binding_digest
    ):
        raise ValueError("tool_bearer_unavailable")
    reference = SecretRef.parse(connection.secret_refs["bearer_token"])
    vault = context._prepared._catalog._vault
    value = (default_secret_vault_registry() if vault is None else vault).read_secret(reference)
    require_tool_bearer_current(context)
    return value


def _invalidate(context, expected):
    """Fence the exact recipient without manufacturing a known tool settlement."""
    journal = context._owner._journal
    storage = journal._storage
    try:
        with journal._transaction("remote_tool_recipient_rejection") as phase:
            scope = phase.scope
            expected_operation = journal.inspect(context._seal)
            current = journal._read_record(
                expected_operation.reservation.payload["invocation_id"], phase=phase
            )
            if (
                current != expected_operation
                or current.dispatch is None
                or current.settlement is not None
            ):
                raise ValueError("tool_bearer_unavailable")
            if expected is None:

                def proved(observed):
                    if (
                        observed != current
                        or context._bearer is None
                        or not context._bearer.reflection_blocked
                    ):
                        raise ValueError("tool_bearer_unavailable")

                invalidated = phase.session.tool_invocations.invalidate_oauth_recipient(
                    scope=scope,
                    expected=current,
                    require_evidence=proved,
                )
            else:
                invalidated = phase.session.recipient_acceptance.invalidate(
                    scope=scope, expected=expected
                )
        with storage.read("remote_tool_recipient_rejection_readback") as phase:
            journal._require_storage(phase)
            if (
                expected is None
                and phase.session.tool_invocations.inspect_oauth_recipient_rejection(
                    current.reservation.payload["invocation_id"]
                )
                != invalidated
            ):
                raise ValueError("tool_bearer_invalidation_unknown")
            if (
                expected is not None
                and phase.session.recipient_acceptance.get(expected.payload["acceptance_id"])
                != invalidated
            ):
                raise ValueError("tool_bearer_invalidation_unknown")
    except Exception:
        # No response or later credential release may depend on an unconfirmed fence.
        context._owner._closed.set()
        context._prepared._catalog._closed.set()
        raise


_CUSTODY_IMPLEMENTATIONS = tuple(
    (kind, name, getattr_static(kind, name))
    for kind, names in (
        (OAuthCredentialVault, ("__init__", "read_candidate", "_reference")),
        (
            McpBearerResponseCustody,
            (
                "__init__",
                "release_static_bearer",
                "release_oauth_access_token",
                "_release_bearer",
                "_require_live",
                "close",
            ),
        ),
    )
    for name in names
)
_LOCK_TYPE = type(RLock())
_WEB_LOCK_TYPE = type(Lock())
_GUARD_IMPLEMENTATIONS = {
    (kind, name): getattr(kind, name)
    for kind, name in (
        (_RemoteRunPresenter, "run_while_current"),
        (InMemoryWebShellPresenterRegistry, "run_while_tool_operation_session_active"),
        (_ToolOperationPresenterSessions, "run_while_active"),
    )
}
_LOCAL_IMPLEMENTATIONS = tuple(
    (name, globals()[name])
    for name in (
        "_make_custody",
        "_read_bearer_inputs",
        "require_tool_bearer_current",
        "OAuthCredentialVault",
        "McpBearerResponseCustody",
        "SecretRef",
        "default_secret_vault_registry",
        "_original_presenter_guard",
        "_original_guard_method",
        "getattr_static",
    )
)
