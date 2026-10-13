from __future__ import annotations

from enum import StrEnum
from pathlib import Path

from branespace.app.services.governance.permissions.storage import permission_read_session
from branespace.kernel.domain.agents.memory_aware.memory_aware_authority import (
    AgentRunMemoryAwareAuthorityScope,
    validate_agent_run_memory_aware_authority_scope_matches_binding,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_bindings import (
    AgentRunMemoryAwareBinding,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_CAPABILITY_NAME,
    AGENT_RUN_PLUGIN_INITIATOR_KIND,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    ScopedPermissionGrantRecord,
    ScopedPermissionGrantStatus,
)
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.models.model_inference_authority import (
    ModelInferenceAuthorityScope,
)
from branespace.kernel.ports.governance.permissions import ScopedPermissionGrantReadError

__all__: tuple[str, ...] = ()


class _AgentRunMemoryAwareAuthorityState(StrEnum):
    READY = "ready"
    DENIED = "denied"
    UNAVAILABLE = "unavailable"


def _inspect_agent_run_memory_aware_outer_authority(
    *,
    app_home: Path,
    binding: AgentRunMemoryAwareBinding,
    authority_scope: AgentRunMemoryAwareAuthorityScope,
    initiator: AgentRunInitiator,
    storage_provider,
) -> _AgentRunMemoryAwareAuthorityState:
    """Inspect the exact outer agent/model grants in one content-free snapshot."""
    try:
        if (
            not isinstance(app_home, Path)
            or type(binding) is not AgentRunMemoryAwareBinding
            or type(authority_scope) is not AgentRunMemoryAwareAuthorityScope
            or type(initiator) is not AgentRunInitiator
        ):
            raise ValueError
        validate_agent_run_memory_aware_authority_scope_matches_binding(
            authority_scope,
            binding,
        )
        agent_provider = binding.payload["agent_provider"]
        model_scope = ModelInferenceAuthorityScope.from_payload(
            authority_scope.payload["model_authority_scope"]
        )
        expectations: list[tuple[ScopedPermissionGrant, object]] = []
        if initiator.kind == AGENT_RUN_PLUGIN_INITIATOR_KIND:
            caller_plugin_id = initiator.caller_plugin_id
            if caller_plugin_id is None:
                raise ValueError
            expectations.append(
                (
                    ScopedPermissionGrant(
                        caller_plugin_id=caller_plugin_id,
                        capability_name=AGENT_RUN_CAPABILITY_NAME,
                        risk_class=RiskClass.HIGH,
                        authority_scope_schema_id=authority_scope.schema_id,
                        authority_scope_digest=authority_scope.digest,
                    ),
                    authority_scope.payload,
                )
            )
        expectations.append(
            (
                ScopedPermissionGrant(
                    caller_plugin_id=agent_provider["provider_plugin_id"],
                    capability_name=MODEL_INFER_CAPABILITY_NAME,
                    risk_class=RiskClass.HIGH,
                    authority_scope_schema_id=model_scope.schema_id,
                    authority_scope_digest=model_scope.digest,
                ),
                model_scope.payload,
            )
        )
        if storage_provider is None:
            raise ScopedPermissionGrantReadError("Memory-aware storage is unavailable.")
        with permission_read_session(app_home, storage_provider) as session:
            records = tuple(
                session.scoped_permissions.get(
                    caller_plugin_id=grant.caller_plugin_id,
                    capability_name=grant.capability_name,
                    risk_class=grant.risk_class,
                    authority_scope_schema_id=grant.authority_scope_schema_id,
                    authority_scope_digest=grant.authority_scope_digest,
                )
                for grant, _ in expectations
            )
        if type(records) is not tuple or len(records) != len(expectations):
            raise ValueError
    except ScopedPermissionGrantReadError:
        return _AgentRunMemoryAwareAuthorityState.UNAVAILABLE
    except Exception:
        return _AgentRunMemoryAwareAuthorityState.UNAVAILABLE

    denied = False
    for record, (expected, expected_scope) in zip(records, expectations, strict=True):
        if record is None:
            denied = True
            continue
        if (
            type(record) is not ScopedPermissionGrantRecord
            or record.caller_plugin_id != expected.caller_plugin_id
            or record.capability_name != expected.capability_name
            or record.risk_class is not RiskClass.HIGH
            or record.authority_scope_schema_id != expected.authority_scope_schema_id
            or record.authority_scope_digest != expected.authority_scope_digest
            or record.authority_scope != expected_scope
        ):
            return _AgentRunMemoryAwareAuthorityState.UNAVAILABLE
        if record.status is ScopedPermissionGrantStatus.REVOKED:
            denied = True
        elif record.status is not ScopedPermissionGrantStatus.ACTIVE:
            return _AgentRunMemoryAwareAuthorityState.UNAVAILABLE
    return (
        _AgentRunMemoryAwareAuthorityState.DENIED
        if denied
        else _AgentRunMemoryAwareAuthorityState.READY
    )
