"""Host-only composition of explicit consent with the current conversation and Profile."""

from uuid import uuid4

from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
    require_personal_scope,
)
from branespace.app.services.agents.tools.authority.admission import FunctionToolAdmissionError
from branespace.app.services.agents.tools.authority.consent_management import (
    require_private_consent,
)
from branespace.kernel.domain.tools.agent.authority.execution_authority import (
    TypedToolExecutionAuthorityScope,
)
from branespace.kernel.domain.tools.agent.authority.remembered_approvals import (
    REMEMBERED_TOOL_APPROVAL_SCHEMA,
    REQUEST_CONNECTION_APPROVAL_SCHEMA,
    REQUEST_REMEMBERED_TOOL_APPROVAL_SCHEMA,
    TYPED_REMEMBERED_TOOL_APPROVAL_SCHEMA,
    RememberedToolApproval,
    connection_member_authority,
    remembered_tool_identity,
    typed_remembered_tool_identity,
)
from branespace.kernel.domain.tools.agent.declarations.bindings import CONNECTION_COMMITMENT_FIELDS
from branespace.kernel.domain.tools.agent.values.primitives import AgentToolContractValidationError


def selected_connection_tools(owner, binding):
    fields = CONNECTION_COMMITMENT_FIELDS | {
        "source_class",
        "source_id",
        "provider_id",
        "provider_plugin_id",
        "activated_manifest_digest",
        "runtime_artifact_revision",
        "authentication_class",
        "remote_source_binding_digest",
        "remote_client_binding_digest",
        "remote_endpoint_projection_digest",
        "endpoint_digest",
    }
    return tuple(
        candidate
        for candidate in owner._admission._bindings.bindings
        if candidate.payload["source_class"] == "remote_mcp"
        and all(candidate.payload[field] == binding.payload[field] for field in fields)
    )


def _connection_members(owner, binding):
    members = {}
    for tool in selected_connection_tools(owner, binding):
        requirement, agent_use, (schema, leaf) = owner._journal._authority[tool.digest]
        policy = tool.payload["effective_policy"]
        members[tool.digest] = {
            "identity": _identity(owner, tool),
            "authority": connection_member_authority(
                agent_use.digest,
                schema,
                leaf,
                requirement.digest,
                policy["effect_floor"],
                policy["data_egress_floor"],
            ),
        }
    return members


def remembered_consent_scopes(owner, binding):
    if owner._remember_context is None or owner._remote is not None:
        return ()
    request = ("request",) if getattr(owner, "_presenter_origin", None) == "local.http" else ()
    if binding.payload["source_class"] == "remote_mcp":
        return (*request, *(("request_connection",) if request else ()), "conversation", "profile")
    try:
        leaf = TypedToolExecutionAuthorityScope(binding)
    except AgentToolContractValidationError:
        return ()
    if owner._journal._authority[binding.digest][2] != (leaf.schema_id, leaf.digest):
        return ()
    return (
        *request,
        "conversation",
    )


def find_remembered_consent(owner, binding, *, phase=None):
    if not remembered_consent_scopes(owner, binding):
        return None
    with owner._snapshot() if phase is None else owner._snapshot(phase=phase) as phase:
        store = phase.session.tool_approvals.remembered
        receipt_id = owner._request_consents.get(binding.digest)
        if receipt_id is not None:
            receipt = store.get(receipt_id)
            if receipt is None:
                raise FunctionToolAdmissionError("remembered_consent_unavailable")
            if receipt.payload["state"] == "active":
                if receipt.payload["scope"] != "request" or not receipt.admits_identity(
                    binding.digest, _identity(owner, binding)
                ):
                    raise FunctionToolAdmissionError("remembered_consent_revoked_or_changed")
                _require_private(owner, receipt, phase=phase)
                return receipt
        record = store.find_active(**owner._remember_context, identity=_identity(owner, binding))
        if record is not None and record.payload["scope"] == "request":
            raise FunctionToolAdmissionError("remembered_consent_revoked_or_changed")
        if record is not None:
            _require_private(owner, record, phase=phase)
        return record


def publish_remembered_consent(owner, pending, approval, *, choice, phase, scope, timestamp):
    if choice == "once":
        return None
    binding, _, _, _ = owner._require_history(pending, phase=phase, scope=scope)
    if (
        choice not in remembered_consent_scopes(owner, binding)
        or approval.payload["state"] != "approved"
    ):
        raise FunctionToolAdmissionError("remembered_consent_unavailable")
    context = owner._remember_context
    remote = binding.payload["source_class"] == "remote_mcp"
    request = choice in ("request", "request_connection")
    record = RememberedToolApproval(
        {
            "schema_id": REQUEST_CONNECTION_APPROVAL_SCHEMA
            if choice == "request_connection"
            else REQUEST_REMEMBERED_TOOL_APPROVAL_SCHEMA
            if choice == "request"
            else REMEMBERED_TOOL_APPROVAL_SCHEMA
            if remote
            else TYPED_REMEMBERED_TOOL_APPROVAL_SCHEMA,
            "schema_version": 1,
            "consent_id": str(uuid4()),
            "state": "active",
            "revision": 1,
            "scope": "request" if request else choice,
            ("source_profile_id" if request else "profile_id"): context["profile_id"],
            **(
                {"members": _connection_members(owner, binding)}
                if choice == "request_connection"
                else {}
            ),
            "conversation_id": context["conversation_id"] if choice != "profile" else None,
            "tool_identity_digest": _identity(owner, binding),
            "tool_name": binding.payload["remote_tool_id"]
            if remote
            else binding.payload["public_name"],
            "source_id": binding.payload["source_id"],
            "source_approval": approval.payload,
            "issued_at": timestamp,
            "updated_at": timestamp,
        }
    )
    _require_private(owner, record, phase=phase)
    return phase.session.tool_approvals.remembered.publish(scope=scope, record=record)


def require_remembered_consent(owner, binding, approval, *, phase):
    if not approval.remembered:
        return
    context = owner._remember_context
    record = phase.session.tool_approvals.remembered.get(approval.payload["remembered_approval_id"])
    if (
        context is None
        or record is None
        or record.payload["state"] != "active"
        or record.digest != approval.payload["remembered_approval_digest"]
        or record.source_profile_id != context["profile_id"]
        or record.payload["scope"] not in remembered_consent_scopes(owner, binding)
        or record.payload["scope"] == "request"
        and owner._request_consents.get(binding.digest) != record.payload["consent_id"]
        or record.payload["scope"] != "profile"
        and record.payload["conversation_id"] != context["conversation_id"]
        or not record.admits_identity(binding.digest, _identity(owner, binding))
    ):
        raise FunctionToolAdmissionError("remembered_consent_revoked_or_changed")
    record.require_operation(approval)
    _require_private(owner, record, phase=phase)


def _require_private(owner, record, *, phase):
    storage = owner._journal._require_storage(phase)
    principal = require_personal_scope(storage)
    if principal != owner._remember_context.get("principal_scope"):
        raise FunctionToolAdmissionError("remembered_consent_owner_changed")
    require_private_consent(storage, record, principal)


def _identity(owner, binding):
    identify = (
        remembered_tool_identity
        if binding.payload["source_class"] == "remote_mcp"
        else typed_remembered_tool_identity
    )
    return identify(binding, owner._admission.model_scope, owner._admission._binding.payload)
