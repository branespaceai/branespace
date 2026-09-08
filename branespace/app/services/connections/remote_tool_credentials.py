"""Exact static credential custody for one acknowledged remote tool dispatch."""

from __future__ import annotations

from branespace.app.services.secrets.mcp_bearer_response import McpBearerResponseCustody
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.data_layer.sqlite.connections.recipient_acceptance import (
    SQLiteRecipientAcceptanceStore,
)
from branespace.data_layer.sqlite.connections.store import SQLiteConnectionStore
from branespace.kernel.domain.agent_tools.primitives import MAX_RESULT_BYTES
from branespace.kernel.domain.substrate.connections import connection_binding_digest
from branespace.kernel.domain.substrate.secrets import SecretRef

MCP_NORMALIZED_TOOL_RESPONSE_LIMIT = 6 * MAX_RESULT_BYTES + 4096


def create_tool_bearer_custody(context):
    require_tool_bearer_current(context)
    binding = context._prepared.binding.payload
    observation = context._prepared._catalog._binding_observation_at(
        binding["observed_catalog_revision"]
    )
    candidate = observation.requirement.recipient
    if (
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
        recipient_acceptance_digest=candidate.record.digest,
        dispatch_fence_digest=current.dispatch["dispatch_fence_digest"],
        normalized_limit=MCP_NORMALIZED_TOOL_RESPONSE_LIMIT,
        require_current=lambda: require_tool_bearer_current(context),
        read_bearer=lambda: _read_bearer(context, observation.requirement.selection),
        invalidate_recipient=lambda: _invalidate(context, candidate.record),
    )


def require_tool_bearer_current(context):
    context._require_live()
    if (
        not context._acknowledged
        or context._prepared.binding.payload["authentication_class"] != "static_bearer"
    ):
        raise ValueError("tool_bearer_unavailable")
    context._owner._require_current(context, settlement=not context._provider_open)
    current = context._owner._journal.inspect(context._seal)
    if current.dispatch is None or current.settlement is not None:
        raise ValueError("tool_bearer_unavailable")
    context._require_live()


def _read_bearer(context, selected):
    require_tool_bearer_current(context)
    connection, revision = SQLiteConnectionStore(
        context._owner._admission._connection
    ).get_active_with_event_revision(selected.connection_id)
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
    recipients = SQLiteRecipientAcceptanceStore(
        journal._store._connection, transactions=journal._transactions
    )
    try:
        with journal._transactions.transaction() as scope:
            expected_operation = journal.inspect(context._seal)
            current = journal._store.get(expected_operation.reservation.payload["invocation_id"])
            if (
                current != expected_operation
                or current.dispatch is None
                or current.settlement is not None
            ):
                raise ValueError("tool_bearer_unavailable")
            invalidated = recipients.invalidate(scope=scope, expected=expected)
        if recipients.get(expected.payload["acceptance_id"]) != invalidated:
            raise ValueError("tool_bearer_invalidation_unknown")
    except Exception:
        # No response or later credential release may depend on an unconfirmed fence.
        context._owner._closed.set()
        context._prepared._catalog._closed.set()
        raise
