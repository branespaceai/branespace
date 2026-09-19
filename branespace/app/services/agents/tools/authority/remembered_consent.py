"""Host-only composition of explicit consent with the current conversation and Profile."""

from uuid import uuid4

from branespace.app.services.agents.tools.authority.admission import FunctionToolAdmissionError
from branespace.kernel.domain.tools.agent.authority.remembered_approvals import (
    REMEMBERED_TOOL_APPROVAL_SCHEMA,
    RememberedToolApproval,
    remembered_tool_identity,
)


def find_remembered_consent(owner, binding):
    if owner._remember_context is None or binding.payload["source_class"] != "remote_mcp":
        return None
    return owner._store._remembered.find_active(
        **owner._remember_context, identity=_identity(owner, binding)
    )


def publish_remembered_consent(owner, pending, approval, *, choice, scope, timestamp):
    if choice == "once":
        return None
    binding, _, _, _ = owner._require_history(pending)
    if (
        choice not in {"conversation", "profile"}
        or owner._remember_context is None
        or binding.payload["source_class"] != "remote_mcp"
        or approval.payload["state"] != "approved"
    ):
        raise FunctionToolAdmissionError("remembered_consent_unavailable")
    context = owner._remember_context
    record = RememberedToolApproval(
        {
            "schema_id": REMEMBERED_TOOL_APPROVAL_SCHEMA,
            "schema_version": 1,
            "consent_id": str(uuid4()),
            "state": "active",
            "revision": 1,
            "scope": choice,
            "profile_id": context["profile_id"],
            "conversation_id": context["conversation_id"] if choice == "conversation" else None,
            "tool_identity_digest": _identity(owner, binding),
            "tool_name": binding.payload["remote_tool_id"],
            "source_id": binding.payload["source_id"],
            "source_approval": approval.payload,
            "issued_at": timestamp,
            "updated_at": timestamp,
        }
    )
    return owner._store._remembered.publish(scope=scope, record=record)


def require_remembered_consent(owner, binding, approval):
    if not approval.remembered:
        return
    context = owner._remember_context
    record = owner._store._remembered.get(approval.payload["remembered_approval_id"])
    if (
        context is None
        or record is None
        or record.payload["state"] != "active"
        or record.digest != approval.payload["remembered_approval_digest"]
        or record.payload["profile_id"] != context["profile_id"]
        or record.payload["scope"] == "conversation"
        and record.payload["conversation_id"] != context["conversation_id"]
        or record.payload["tool_identity_digest"] != _identity(owner, binding)
    ):
        raise FunctionToolAdmissionError("remembered_consent_revoked_or_changed")


def _identity(owner, binding):
    return remembered_tool_identity(
        binding, owner._admission.model_scope, owner._admission._binding.payload
    )
