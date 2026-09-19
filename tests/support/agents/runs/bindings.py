from __future__ import annotations

import hashlib
import json
from typing import Any

from branespace.app.services.agents.runs.core.bindings import (
    PreparedAgentRunBinding,
    prepare_agent_run_binding,
)
from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    ModelInferenceProviderAuthorityDescriptor,
    PluginRuntimeLoadingResult,
    ProviderHandlerReference,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_authority import (
    AgentRunMemoryAwareAuthorityScope,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_bindings import (
    AgentRunMemoryAwareBinding,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunModelRequirementDescriptor,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_CAPABILITY_NAME,
)
from branespace.kernel.domain.memory.memory_operation_authority import (
    MemoryObserveAuthorityScope,
    MemoryObserveBinding,
    MemoryRecallAuthorityScope,
    MemoryRecallBinding,
)
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.models.model_inference_authority import (
    DATA_EGRESS_CLASS_EXTERNAL_PROVIDER,
    DATA_EGRESS_CLASS_NONE,
    PROVIDER_CLASS_CLOUD_API,
    PROVIDER_CLASS_DETERMINISTIC_TEST,
    ModelInferenceAuthorityScope,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
)

CALLER_PLUGIN_ID = "ai.example.caller"
AGENT_PLUGIN_ID = "ai.example.agent"
AGENT_PROVIDER_ID = "ai.example.agent.default"
MODEL_PLUGIN_ID = "ai.example.model"
MODEL_PROVIDER_ID = "ai.example.model.default"
MODEL_ID = "example-model-1"

SECOND_AGENT_PLUGIN_ID = "ai.example.agent.second"
SECOND_AGENT_PROVIDER_ID = "ai.example.agent.second.default"
SECOND_MODEL_PLUGIN_ID = "ai.example.model.second"
SECOND_MODEL_PROVIDER_ID = "ai.example.model.second.default"

AGENT_MANIFEST_DIGEST = "sha256:" + ("1" * 64)
MODEL_MANIFEST_DIGEST = "sha256:" + ("2" * 64)
SECOND_AGENT_MANIFEST_DIGEST = "sha256:" + ("3" * 64)
SECOND_MODEL_MANIFEST_DIGEST = "sha256:" + ("4" * 64)

MODEL_AUTHORITY_SCOPE_DIGEST = (
    "sha256:b6b298a99b1e363db14b292bc8743f73af145aeb48fd823fa7aa9cb61ff30940"
)
BINDING_DIGEST = "sha256:6590ac83deaa5a46349a15b686c1910e2ff1c87de6cdf297561bd77d580fc15b"
AGENT_AUTHORITY_SCOPE_DIGEST = (
    "sha256:55ffdfe59e73aed0d97e2d49a37ee0fb6fb8147050df6f2c04df3100b9d1db70"
)

_AGENT_PROVIDER_ID = "ai.example.agent.memory_aware"
_AGENT_PLUGIN_ID = "ai.example.agent"
_MODEL_PROVIDER_ID = "ai.example.model.terminal"
_MODEL_PLUGIN_ID = "ai.example.model"
_MODEL_ID = "fixture:model-v1"
_AGENT_MANIFEST_DIGEST = "sha256:" + ("1" * 64)
_AGENT_ARTIFACT_REVISION = "sha256:" + ("2" * 64)
_MODEL_MANIFEST_DIGEST = "sha256:" + ("3" * 64)
_MODEL_ARTIFACT_REVISION = "sha256:" + ("4" * 64)
_RUNTIME_REQUIREMENT_DIGEST = "sha256:" + ("5" * 64)


def _profile(
    *,
    recall_required: tuple[bool, ...] = (),
    observe_count: int = 0,
) -> tuple[AgentRunMemoryAwareBinding, AgentRunMemoryAwareAuthorityScope]:
    model_scope = ModelInferenceAuthorityScope.from_parts(
        provider_id=_MODEL_PROVIDER_ID,
        provider_plugin_id=_MODEL_PLUGIN_ID,
        provider_class=PROVIDER_CLASS_DETERMINISTIC_TEST,
        model_id=_MODEL_ID,
        data_egress_class=DATA_EGRESS_CLASS_NONE,
        connection_type_id=None,
    )
    recall_bindings = tuple(
        MemoryRecallBinding.from_parts(**_memory_binding_parts("recall", ordinal, required))
        for ordinal, required in enumerate(recall_required)
    )
    observe_bindings = tuple(
        MemoryObserveBinding.from_parts(**_memory_binding_parts("observe", ordinal, True))
        for ordinal in range(observe_count)
    )
    binding = AgentRunMemoryAwareBinding.from_parts(
        agent_provider_id=_AGENT_PROVIDER_ID,
        agent_provider_plugin_id=_AGENT_PLUGIN_ID,
        agent_activated_manifest_digest=_AGENT_MANIFEST_DIGEST,
        agent_runtime_artifact_revision=_AGENT_ARTIFACT_REVISION,
        model_provider_id=_MODEL_PROVIDER_ID,
        model_provider_plugin_id=_MODEL_PLUGIN_ID,
        model_activated_manifest_digest=_MODEL_MANIFEST_DIGEST,
        model_runtime_artifact_revision=_MODEL_ARTIFACT_REVISION,
        model_provider_class=PROVIDER_CLASS_DETERMINISTIC_TEST,
        model_data_egress_class=DATA_EGRESS_CLASS_NONE,
        model_connection_type_id=None,
        selected_model_id=_MODEL_ID,
        model_authority_scope_digest=model_scope.digest,
        memory_recall_bindings=recall_bindings,
        memory_observe_bindings=observe_bindings,
        runtime_requirement_digest=_RUNTIME_REQUIREMENT_DIGEST,
    )
    authority = AgentRunMemoryAwareAuthorityScope.from_parts(
        agent_provider_id=_AGENT_PROVIDER_ID,
        agent_provider_plugin_id=_AGENT_PLUGIN_ID,
        model_authority_scope=model_scope,
        binding=binding,
    )
    return binding, authority


def _memory_binding_parts(
    operation: str,
    ordinal: int,
    required: bool,
) -> dict[str, Any]:
    plugin_id = f"ai.example.memory.plugin_{ordinal}"
    label = f"{operation}-{ordinal}"
    return {
        "caller_plugin_id": _AGENT_PLUGIN_ID,
        "caller_activated_manifest_digest": _AGENT_MANIFEST_DIGEST,
        "provider_id": f"ai.example.memory.{operation}_{ordinal}",
        "provider_plugin_id": plugin_id,
        "provider_activated_manifest_digest": _digest(f"{plugin_id}-manifest"),
        "provider_runtime_artifact_revision": _digest(f"{plugin_id}-artifact"),
        "participant_ordinal": ordinal,
        "participant_required": required,
        "memory_scope_digest": _digest(f"{label}-scope"),
        "recipient_digest": _digest(f"{label}-recipient"),
        "downstream_flow_digest": _digest(f"{label}-flow"),
        "policy_digest": _digest(f"{label}-policy"),
        "limits_digest": _digest(f"{label}-limits"),
        "dependency_digest": _digest(f"{label}-dependency"),
    }


def _digest(value: str) -> str:
    return "sha256:" + hashlib.sha256(value.encode("utf-8")).hexdigest()


def agent_handler(request, context):
    raise AssertionError("agent handler must not be invoked while binding")


def model_handler(request):
    raise AssertionError("model handler must not be invoked while binding")


def prepared_binding() -> PreparedAgentRunBinding:
    return prepare_from_snapshot(runtime_snapshot())


def prepare_from_snapshot(
    snapshot: PluginRuntimeLoadingResult,
    *,
    agent_provider_id: str = AGENT_PROVIDER_ID,
    model_provider_id: str = MODEL_PROVIDER_ID,
) -> PreparedAgentRunBinding:
    return prepare_agent_run_binding(
        runtime_snapshot=snapshot,
        caller_plugin_id=CALLER_PLUGIN_ID,
        agent_provider_id=agent_provider_id,
        model_provider_id=model_provider_id,
        model_id=MODEL_ID,
    )


def runtime_snapshot(
    *,
    caller_active: bool = True,
    caller_requires_agent: bool = True,
    agent_plugin_id: str = AGENT_PLUGIN_ID,
    model_plugin_id: str = MODEL_PLUGIN_ID,
    agent_risk: str = "high",
    model_risk: str = "high",
    agent_requires_model: bool = True,
    model_provider_class: str = PROVIDER_CLASS_CLOUD_API,
    model_data_egress_class: str = DATA_EGRESS_CLASS_EXTERNAL_PROVIDER,
    agent_manifest_digest: str = AGENT_MANIFEST_DIGEST,
    additional_routes: bool = False,
) -> PluginRuntimeLoadingResult:
    requirements_by_plugin: dict[str, set[str]] = {}
    if caller_active:
        requirements_by_plugin[CALLER_PLUGIN_ID] = (
            {AGENT_RUN_CAPABILITY_NAME} if caller_requires_agent else set()
        )
    requirements_by_plugin.setdefault(agent_plugin_id, set())
    if agent_requires_model:
        requirements_by_plugin[agent_plugin_id].add(MODEL_INFER_CAPABILITY_NAME)
    requirements_by_plugin.setdefault(model_plugin_id, set())

    providers = [
        ActiveCapabilityProviderDescriptor(
            provider_id=AGENT_PROVIDER_ID,
            provider_plugin_id=agent_plugin_id,
            capability_name=AGENT_RUN_CAPABILITY_NAME,
            risk_class=agent_risk,
        ),
        ActiveCapabilityProviderDescriptor(
            provider_id=MODEL_PROVIDER_ID,
            provider_plugin_id=model_plugin_id,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
            risk_class=model_risk,
        ),
    ]
    handlers = [
        provider_handler_reference(AGENT_PROVIDER_ID, agent_plugin_id, agent_handler),
        provider_handler_reference(MODEL_PROVIDER_ID, model_plugin_id, model_handler),
    ]
    agent_requirements = [
        AgentRunModelRequirementDescriptor(
            provider_id=AGENT_PROVIDER_ID,
            provider_plugin_id=agent_plugin_id,
        )
    ]
    model_authorities = [
        model_authority_descriptor(
            plugin_id=model_plugin_id,
            provider_class=model_provider_class,
            data_egress_class=model_data_egress_class,
        )
    ]
    manifest_digests = {
        agent_plugin_id: agent_manifest_digest,
        model_plugin_id: MODEL_MANIFEST_DIGEST,
    }

    if additional_routes:
        requirements_by_plugin[SECOND_AGENT_PLUGIN_ID] = {MODEL_INFER_CAPABILITY_NAME}
        requirements_by_plugin[SECOND_MODEL_PLUGIN_ID] = set()
        providers.extend(
            (
                ActiveCapabilityProviderDescriptor(
                    provider_id=SECOND_AGENT_PROVIDER_ID,
                    provider_plugin_id=SECOND_AGENT_PLUGIN_ID,
                    capability_name=AGENT_RUN_CAPABILITY_NAME,
                    risk_class="high",
                ),
                ActiveCapabilityProviderDescriptor(
                    provider_id=SECOND_MODEL_PROVIDER_ID,
                    provider_plugin_id=SECOND_MODEL_PLUGIN_ID,
                    capability_name=MODEL_INFER_CAPABILITY_NAME,
                    risk_class="high",
                ),
            )
        )
        handlers.extend(
            (
                provider_handler_reference(
                    SECOND_AGENT_PROVIDER_ID,
                    SECOND_AGENT_PLUGIN_ID,
                    agent_handler,
                ),
                provider_handler_reference(
                    SECOND_MODEL_PROVIDER_ID,
                    SECOND_MODEL_PLUGIN_ID,
                    model_handler,
                ),
            )
        )
        agent_requirements.append(
            AgentRunModelRequirementDescriptor(
                provider_id=SECOND_AGENT_PROVIDER_ID,
                provider_plugin_id=SECOND_AGENT_PLUGIN_ID,
            )
        )
        model_authorities.append(
            model_authority_descriptor(
                provider_id=SECOND_MODEL_PROVIDER_ID,
                plugin_id=SECOND_MODEL_PLUGIN_ID,
            )
        )
        manifest_digests[SECOND_AGENT_PLUGIN_ID] = SECOND_AGENT_MANIFEST_DIGEST
        manifest_digests[SECOND_MODEL_PLUGIN_ID] = SECOND_MODEL_MANIFEST_DIGEST

    registry = ActiveCapabilityRegistry.from_descriptors(
        active_plugins=tuple(
            ActivePluginDescriptor(
                plugin_id=plugin_id,
                required_capabilities=tuple(sorted(requirements)),
            )
            for plugin_id, requirements in sorted(requirements_by_plugin.items())
        ),
        providers=providers,
    )
    return PluginRuntimeLoadingResult(
        plugin_results=(),
        active_capabilities=registry,
        activated_manifest_digests=tuple(
            ActivatedPluginManifestDigest(plugin_id=plugin_id, manifest_digest=digest)
            for plugin_id, digest in manifest_digests.items()
        ),
        provider_handlers=tuple(handlers),
        model_inference_authorities=tuple(model_authorities),
        agent_run_model_requirements=tuple(agent_requirements),
    )


def provider_handler_reference(
    provider_id: str,
    plugin_id: str,
    handler,
) -> ProviderHandlerReference:
    capability_name = (
        AGENT_RUN_CAPABILITY_NAME
        if provider_id in (AGENT_PROVIDER_ID, SECOND_AGENT_PROVIDER_ID)
        else MODEL_INFER_CAPABILITY_NAME
    )
    return ProviderHandlerReference(
        provider_id=provider_id,
        provider_plugin_id=plugin_id,
        capability_name=capability_name,
        handler=handler,
    )


def model_authority_descriptor(
    *,
    provider_id: str = MODEL_PROVIDER_ID,
    plugin_id: str = MODEL_PLUGIN_ID,
    provider_class: str = PROVIDER_CLASS_CLOUD_API,
    data_egress_class: str = DATA_EGRESS_CLASS_EXTERNAL_PROVIDER,
) -> ModelInferenceProviderAuthorityDescriptor:
    return ModelInferenceProviderAuthorityDescriptor(
        provider_id=provider_id,
        provider_plugin_id=plugin_id,
        provider_class=provider_class,
        data_egress_class=data_egress_class,
        connection_type_id=None,
    )


def _binding(
    *,
    recall_count: int = 0,
    observe_count: int = 0,
    recall_bindings: tuple[MemoryRecallBinding, ...] | None = None,
    observe_bindings: tuple[MemoryObserveBinding, ...] | None = None,
    model_authority_scope: ModelInferenceAuthorityScope | None = None,
) -> AgentRunMemoryAwareBinding:
    recalls = (
        tuple(_recall_binding(ordinal=index) for index in range(recall_count))
        if recall_bindings is None
        else recall_bindings
    )
    observes = (
        tuple(_observe_binding(ordinal=index) for index in range(observe_count))
        if observe_bindings is None
        else observe_bindings
    )
    model_scope = model_authority_scope or _model_scope()
    provider = model_scope.payload["provider"]
    return AgentRunMemoryAwareBinding.from_parts(
        agent_provider_id=_AGENT_PROVIDER_ID,
        agent_provider_plugin_id=_AGENT_PLUGIN_ID,
        agent_activated_manifest_digest=_AGENT_MANIFEST_DIGEST,
        agent_runtime_artifact_revision=_AGENT_ARTIFACT_REVISION,
        model_provider_id=provider["provider_id"],
        model_provider_plugin_id=provider["provider_plugin_id"],
        model_activated_manifest_digest=_MODEL_MANIFEST_DIGEST,
        model_runtime_artifact_revision=_MODEL_ARTIFACT_REVISION,
        model_provider_class=provider["provider_class"],
        model_data_egress_class=model_scope.payload["data_egress"]["class"],
        model_connection_type_id=model_scope.payload["connection"]["connection_type_id"],
        selected_model_id=model_scope.payload["model"]["model_id"],
        model_authority_scope_digest=model_scope.digest,
        memory_recall_bindings=recalls,
        memory_observe_bindings=observes,
        runtime_requirement_digest=_RUNTIME_REQUIREMENT_DIGEST,
    )


def _authority(binding: AgentRunMemoryAwareBinding) -> AgentRunMemoryAwareAuthorityScope:
    return AgentRunMemoryAwareAuthorityScope.from_parts(
        agent_provider_id=_AGENT_PROVIDER_ID,
        agent_provider_plugin_id=_AGENT_PLUGIN_ID,
        model_authority_scope=_model_scope_for_binding(binding),
        binding=binding,
    )


def _model_scope(
    *,
    provider_id: str = _MODEL_PROVIDER_ID,
    provider_plugin_id: str = _MODEL_PLUGIN_ID,
    provider_class: str = PROVIDER_CLASS_DETERMINISTIC_TEST,
    model_id: str = _MODEL_ID,
    data_egress_class: str = DATA_EGRESS_CLASS_NONE,
    connection_type_id: str | None = None,
) -> ModelInferenceAuthorityScope:
    return ModelInferenceAuthorityScope.from_parts(
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        provider_class=provider_class,
        model_id=model_id,
        data_egress_class=data_egress_class,
        connection_type_id=connection_type_id,
    )


def _model_scope_for_binding(
    binding: AgentRunMemoryAwareBinding,
) -> ModelInferenceAuthorityScope:
    provider = binding.payload["model_provider"]
    return ModelInferenceAuthorityScope.from_parts(
        provider_id=provider["provider_id"],
        provider_plugin_id=provider["provider_plugin_id"],
        provider_class=provider["provider_class"],
        model_id=binding.payload["selected_model_id"],
        data_egress_class=provider["data_egress_class"],
        connection_type_id=provider["connection_type_id"],
    )


def _recall_binding(
    *,
    ordinal: int,
    required: bool | None = None,
    caller_plugin_id: str = _AGENT_PLUGIN_ID,
    caller_activated_manifest_digest: str = _AGENT_MANIFEST_DIGEST,
    provider_id: str | None = None,
    provider_plugin_id: str | None = None,
    provider_activated_manifest_digest: str | None = None,
    provider_runtime_artifact_revision: str | None = None,
) -> MemoryRecallBinding:
    return MemoryRecallBinding.from_parts(
        **_contract_memory_binding_parts(
            operation="recall",
            ordinal=ordinal,
            required=required,
            caller_plugin_id=caller_plugin_id,
            caller_activated_manifest_digest=caller_activated_manifest_digest,
            provider_id=provider_id,
            provider_plugin_id=provider_plugin_id,
            provider_activated_manifest_digest=provider_activated_manifest_digest,
            provider_runtime_artifact_revision=provider_runtime_artifact_revision,
        )
    )


def _observe_binding(
    *,
    ordinal: int,
    required: bool | None = None,
    caller_plugin_id: str = _AGENT_PLUGIN_ID,
    caller_activated_manifest_digest: str = _AGENT_MANIFEST_DIGEST,
    provider_id: str | None = None,
    provider_plugin_id: str | None = None,
    provider_activated_manifest_digest: str | None = None,
    provider_runtime_artifact_revision: str | None = None,
) -> MemoryObserveBinding:
    return MemoryObserveBinding.from_parts(
        **_contract_memory_binding_parts(
            operation="observe",
            ordinal=ordinal,
            required=required,
            caller_plugin_id=caller_plugin_id,
            caller_activated_manifest_digest=caller_activated_manifest_digest,
            provider_id=provider_id,
            provider_plugin_id=provider_plugin_id,
            provider_activated_manifest_digest=provider_activated_manifest_digest,
            provider_runtime_artifact_revision=provider_runtime_artifact_revision,
        )
    )


def _contract_memory_binding_parts(
    *,
    operation: str,
    ordinal: int,
    required: bool | None,
    caller_plugin_id: str,
    caller_activated_manifest_digest: str,
    provider_id: str | None,
    provider_plugin_id: str | None,
    provider_activated_manifest_digest: str | None,
    provider_runtime_artifact_revision: str | None,
) -> dict[str, Any]:
    label = f"{operation}-{ordinal}"
    resolved_provider_plugin_id = provider_plugin_id or f"ai.example.memory.plugin_{ordinal}"
    return {
        "caller_plugin_id": caller_plugin_id,
        "caller_activated_manifest_digest": caller_activated_manifest_digest,
        "provider_id": provider_id or f"ai.example.memory.{operation}_{ordinal}",
        "provider_plugin_id": resolved_provider_plugin_id,
        "provider_activated_manifest_digest": (
            provider_activated_manifest_digest or _digest(f"{resolved_provider_plugin_id}-manifest")
        ),
        "provider_runtime_artifact_revision": (
            provider_runtime_artifact_revision or _digest(f"{resolved_provider_plugin_id}-artifact")
        ),
        "participant_ordinal": ordinal,
        "participant_required": ordinal % 2 == 0 if required is None else required,
        "memory_scope_digest": _digest(f"{label}-scope"),
        "recipient_digest": _digest(f"{label}-recipient"),
        "downstream_flow_digest": _digest(f"{label}-flow"),
        "policy_digest": _digest(f"{label}-policy"),
        "limits_digest": _digest(f"{label}-limits"),
        "dependency_digest": _digest(f"{label}-dependency"),
    }


def _install_memory_binding(
    outer_payload: dict[str, Any],
    field_name: str,
    index: int,
    nested_payload: dict[str, Any],
) -> None:
    if field_name == "memory_recall_providers":
        binding = MemoryRecallBinding.from_payload(nested_payload)
        authority_scope = MemoryRecallAuthorityScope.from_binding(binding)
    else:
        binding = MemoryObserveBinding.from_payload(nested_payload)
        authority_scope = MemoryObserveAuthorityScope.from_binding(binding)
    entry = outer_payload[field_name][index]
    entry["binding"] = _payload(binding)
    entry["binding_digest"] = binding.digest
    entry["authority_scope_schema_id"] = authority_scope.schema_id
    entry["authority_scope_digest"] = authority_scope.digest


def _mutate_memory_entry(
    payload: dict[str, Any],
    field_name: str,
    index: int,
    **changes: Any,
) -> dict[str, Any]:
    changed = _payload_dict(payload)
    changed[field_name][index].update(changes)
    return changed


def _payload(value: Any) -> dict[str, Any]:
    compatible = to_json_compatible(value.payload)
    if not isinstance(compatible, dict):
        raise AssertionError("test payload must be an object")
    return compatible


def _payload_dict(value: dict[str, Any]) -> dict[str, Any]:
    return json.loads(json.dumps(value, allow_nan=False))


def _participant_counts(binding: AgentRunMemoryAwareBinding) -> tuple[int, int]:
    return (
        len(binding.payload["memory_recall_providers"]),
        len(binding.payload["memory_observe_providers"]),
    )


def _all_keys(value: Any) -> set[str]:
    if isinstance(value, dict):
        return set(value) | set().union(*(_all_keys(item) for item in value.values()), set())
    if isinstance(value, list):
        return set().union(*(_all_keys(item) for item in value), set())
    return set()


def independent_digest(payload: Any) -> str:
    encoded = json.dumps(
        to_json_compatible(payload),
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return f"sha256:{hashlib.sha256(encoded).hexdigest()}"
