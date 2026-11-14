"""Exact bearer custody for one acknowledged remote tool dispatch."""

from __future__ import annotations

from branespace.app.services.governance.secrets.mcp_bearer_response import McpBearerResponseCustody
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.kernel.domain.substrate.connections import connection_binding_digest
from branespace.kernel.domain.substrate.secrets import SecretRef
from branespace.kernel.domain.tools.agent.values.primitives import MAX_RESULT_BYTES

MCP_NORMALIZED_TOOL_RESPONSE_LIMIT = 6 * MAX_RESULT_BYTES + 4096


def create_tool_bearer_custody(context):
    require_tool_bearer_current(context)
    binding = context._prepared.binding.payload
    observation = context._prepared._binding_observation(admitted_run=True)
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
        require_current=lambda: require_tool_bearer_current(context),
        read_bearer=lambda: _read_bearer(context, observation.selection),
        invalidate_recipient=lambda: _invalidate(
            context, None if candidate is None else candidate.record
        ),
        **current.reservation.payload["oauth_fences"],
    )


def require_tool_bearer_current(context):
    context._require_live()
    if not context._acknowledged or context._prepared.binding.payload[
        "authentication_class"
    ] not in {"static_bearer", "oauth_bearer"}:
        raise ValueError("tool_bearer_unavailable")
    context._owner._require_current(context, settlement=not context._provider_open)
    current = context._owner._journal.inspect(context._seal)
    if current.dispatch is None or current.settlement is not None:
        raise ValueError("tool_bearer_unavailable")
    if current.reservation.approval.payload["authentication_class"] == "oauth_bearer":
        journal = context._owner._journal
        storage = journal._storage
        with storage.read("remote_tool_oauth_fence") as phase:
            journal._require_storage(phase)
            phase.session.tool_invocations.require_oauth_fence(current.reservation)
    context._require_live()


def _read_bearer(context, selected):
    # McpBearerResponseCustody admits this fixed callback immediately before
    # entry. The OAuth vault still checks freshly before and after its read.
    if context._prepared.binding.payload["authentication_class"] == "oauth_bearer":
        from branespace.app.services.governance.authorizations.custody.credentials import (
            OAuthCredentialVault,
        )

        catalog = context._prepared._catalog
        authorization = catalog._authority._oauth(selected, admission=False)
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
