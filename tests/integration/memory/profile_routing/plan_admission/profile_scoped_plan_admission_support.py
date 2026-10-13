from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from threading import Barrier, Thread
from typing import Any
from unittest.mock import patch
from uuid import UUID, uuid4

from branespace.app.services.agents.runs.memory_aware.bindings import (
    _prepare_agent_run_memory_aware_outer_prebinding,
)
from branespace.app.services.extensions.management.settings import replace_plugin_settings
from branespace.app.services.extensions.runtime import (
    MemoryActiveGenerationPinResolverReference,
    handler_ready_active_capabilities,
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.memory.operation_authority.caller_evidence import (
    _MemoryProfileScopedCallerUnavailable,
)
from branespace.app.services.memory.operation_authority.caller_operations import (
    _begin_memory_observe_profile_caller_construction,
    _begin_memory_recall_profile_caller_construction,
)
from branespace.app.services.memory.operation_authority.caller_owners import (
    _MemoryRecallProfilePlanAdmissionLease,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _CertifiedUnpinnedMemoryObserveParticipant,
    _MemoryActiveGenerationPinState,
    _MemoryActiveGenerationPinUnavailable,
    _MemoryObservePrebindingPlan,
    _MemoryObservePrebindingSelection,
    _MemoryRecallPrebindingPlan,
    _MemoryRecallPrebindingSelection,
)
from branespace.app.services.memory.operation_contracts.bindings import (
    MemoryRetentionInferenceDependency,
)
from branespace.app.services.memory.operation_contracts.dtos import (
    MemoryLimitsProfile,
    MemoryPolicyProfile,
)
from branespace.app.services.memory.operation_coordination.active_generation import (
    binding_resolution as active_generation_binding_resolution,
)
from branespace.app.services.memory.operation_coordination.active_generation import (
    participant_materialization as active_generation_participant_materialization,
)
from branespace.app.services.memory.operation_coordination.active_generation import (
    plan_admission as active_generation_plan_admission,
)
from branespace.app.services.memory.operation_coordination.active_generation import (
    profile_participant_admission as active_generation_profile_participant_admission,
)
from branespace.app.services.memory.operation_coordination.active_generation.binding_resolution import (
    _resolve_profile_scoped_model_embedding_operation_binding,
)
from branespace.app.services.memory.operation_coordination.active_generation.participant_materialization import (
    _read_prepared_memory_profile_active_generation_pin_database,
)
from branespace.app.services.memory.operation_coordination.active_generation.plan_admission import (
    _admit_memory_observe_profile_plan,
    _admit_memory_recall_profile_plan,
)
from branespace.app.services.memory.operation_coordination.active_generation.profile_participant_admission import (
    _admit_memory_observe_profile_participant,
    _admit_memory_recall_profile_participant,
)
from branespace.app.services.memory.operation_coordination.plans import (
    currentness as memory_plan_currentness,
)
from branespace.app.services.memory.operation_coordination.plans import (
    preparation as memory_plan_preparation,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    MemoryOperationPlanError,
)
from branespace.app.services.models.inference.bindings import (
    model_inference_provider_binding_context_from_plan,
    plan_model_inference_provider_bindings,
)
from branespace.data_layer.sqlite.extensions.plugins.provider_database import (
    MemoryProviderDatabaseUnavailable,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
    MEMORY_RECALL_CONTRACT_DIGEST,
)
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.models.model_inference_authority import (
    ModelInferenceAuthorityScope,
)
from branespace.kernel.domain.models.model_inference_composites import (
    MODEL_INFERENCE_COMPOSITE_SINGLE_HOP_EXECUTION_PROFILE,
    ModelInferenceDownstreamProviderRequirementDescriptor,
)
from tests.support.memory.operations import operation_plans as plan_fixtures
from tests.support.memory.operations.operation_plan_dependencies import (
    MODEL_INFER_PROVIDER_ID,
    MODEL_PROVIDER_PLUGIN_ID,
    RETENTION_MODEL_ID,
    _build_dependency_fixture,
    _dependent_selections,
)
from tests.support.memory.profiles import profile_scoped_callers as profile_fixtures
from tests.support.memory.profiles.profile_plan_admission import (
    _BOUNDED_LIMITS_ID,
    _NO_PERSISTENCE_POLICY_ID,
    _PERSISTENCE_ADMITTED_POLICY_ID,
    _admit_pin_observe,
    _admit_pin_recall,
    _begin_pin_observe,
    _build_profile_pin_fixture,
    _profile_recall_selections,
    _ProfilePinFixture,
)
from tests.support.memory.providers import plugin as pin_fixtures
from tests.support.plugins.lifecycle import install_enable_activate_plugin
from tests.support.substrate.home import sqlite_storage_provider

_GENERIC_SOURCE_HASHES = {
    "_admit_memory_recall_plan": (
        "38b5e13e36b9af551b01810f94cdc12c78ece7aec7b83357dc7c83645adfacf9"
    ),
    "_admit_memory_observe_plan": (
        "48d71028004181169fb9a0c31aaaf517758a62851c2df8bcfa22a6129fb48cff"
    ),
    "_admit_memory_recall_participant": (
        "65be7e8e4979ea5a175efce4c60d81d64b1f38a3baeb2199dc074da4ecf422e9"
    ),
    "_admit_memory_observe_participant": (
        "86491863c5ff6048b58f24329adabd0fcdb22daf003b7398604acdad2b2f8f0e"
    ),
    "_resolve_prebinding_runtime_evidence": (
        "4d9f7cf57382525cd3cb05527f9738b22948764d9d77022a412baf3c3c5d2c6d"
    ),
    "_materialize_memory_recall_participant": (
        "4bc1c23c8e79c883e73387e12da2adcf3d10d3f10e7eac71fb132ea098be4a52"
    ),
    "_materialize_memory_observe_participant": (
        "32d7e568022cba9e3c751cbfcc49d26fa15bd2c9f47352d81f053e1defb41d43"
    ),
    "_certify_unpinned_memory_recall_participant": (
        "d9e7321e34b97e2fb22c475163b0787c7146b5267cc480d73a86ffb3cf47f439"
    ),
    "_certify_unpinned_memory_observe_participant": (
        "5460a23f78b2aa89fe2ad2a8b8e028cd6de58b62506677205a5a77dc68826d7e"
    ),
    "_resolve_active_generation_pin": (
        "2a487e7b7cd558096447d4fc9a89bfd2e6a7131009e2148875b4eb0496235270"
    ),
}

_GENERIC_FUNCTION_OWNERS = {
    "_admit_memory_recall_plan": active_generation_plan_admission,
    "_admit_memory_observe_plan": active_generation_plan_admission,
    "_admit_memory_recall_participant": active_generation_plan_admission,
    "_admit_memory_observe_participant": active_generation_plan_admission,
    "_resolve_prebinding_runtime_evidence": active_generation_binding_resolution,
    "_materialize_memory_recall_participant": (active_generation_participant_materialization),
    "_materialize_memory_observe_participant": (active_generation_participant_materialization),
    "_certify_unpinned_memory_recall_participant": (active_generation_participant_materialization),
    "_certify_unpinned_memory_observe_participant": (active_generation_participant_materialization),
    "_resolve_active_generation_pin": active_generation_binding_resolution,
}


class _FatalProbe(BaseException):
    pass


class _HostileResolverNoise:
    def __getattribute__(self, _name: str) -> object:
        raise AssertionError("unrelated resolver identity must not be inspected")

    def __eq__(self, _other: object) -> bool:
        raise AssertionError("unrelated resolver equality must not be invoked")


class _LoggedResolverNoise:
    def __init__(self, calls: list[str]) -> None:
        object.__setattr__(self, "_calls", calls)

    def __getattribute__(self, field_name: str) -> object:
        calls = object.__getattribute__(self, "_calls")
        calls.append(field_name)
        return "ai.branespace.fixture.dynamic_resolver_noise"


class _LoggedRuntimePropertyNoise:
    def __init__(self, calls: list[str]) -> None:
        self._calls = calls

    def _read(self, field_name: str) -> str:
        self._calls.append(field_name)
        return "ai.branespace.fixture.dynamic_runtime_noise"

    @property
    def plugin_id(self) -> str:
        return self._read("plugin_id")

    @property
    def provider_id(self) -> str:
        return self._read("provider_id")

    @property
    def provider_plugin_id(self) -> str:
        return self._read("provider_plugin_id")

    @property
    def capability_name(self) -> str:
        return self._read("capability_name")

    @property
    def steward_plugin_id(self) -> str:
        return self._read("steward_plugin_id")

    @property
    def contract_id(self) -> str:
        return self._read("contract_id")

    @property
    def contract_digest(self) -> str:
        return self._read("contract_digest")


class _LoggedRuntimeGetattributeNoise:
    def __init__(self, calls: list[str]) -> None:
        object.__setattr__(self, "_calls", calls)

    def __getattribute__(self, field_name: str) -> object:
        calls = object.__getattribute__(self, "_calls")
        calls.append(field_name)
        return "ai.branespace.fixture.dynamic_runtime_noise"


@dataclass(frozen=True, slots=True)
class _DriftControl:
    mutate: Callable[[], None]
    restore: Callable[[], None]


__all__ = (
    "Any",
    "Barrier",
    "Callable",
    "MEMORY_OBSERVE_CAPABILITY_NAME",
    "MEMORY_RECALL_CAPABILITY_NAME",
    "MEMORY_RECALL_CONTRACT_DIGEST",
    "MODEL_INFERENCE_COMPOSITE_SINGLE_HOP_EXECUTION_PROFILE",
    "MODEL_INFER_CAPABILITY_NAME",
    "MODEL_INFER_PROVIDER_ID",
    "MODEL_PROVIDER_PLUGIN_ID",
    "MemoryActiveGenerationPinResolverReference",
    "MemoryLimitsProfile",
    "MemoryPolicyProfile",
    "MemoryProviderDatabaseUnavailable",
    "ModelInferenceDownstreamProviderRequirementDescriptor",
    "Path",
    "Thread",
    "UUID",
    "_BOUNDED_LIMITS_ID",
    "_CertifiedUnpinnedMemoryObserveParticipant",
    "_DriftControl",
    "_FatalProbe",
    "_GENERIC_FUNCTION_OWNERS",
    "_GENERIC_SOURCE_HASHES",
    "_HostileResolverNoise",
    "_LoggedResolverNoise",
    "_LoggedRuntimeGetattributeNoise",
    "_LoggedRuntimePropertyNoise",
    "_MemoryActiveGenerationPinState",
    "_MemoryActiveGenerationPinUnavailable",
    "_MemoryObservePrebindingPlan",
    "_MemoryObservePrebindingSelection",
    "_MemoryProfileScopedCallerUnavailable",
    "_MemoryRecallPrebindingPlan",
    "_MemoryRecallPrebindingSelection",
    "_MemoryRecallProfilePlanAdmissionLease",
    "_NO_PERSISTENCE_POLICY_ID",
    "_PERSISTENCE_ADMITTED_POLICY_ID",
    "_admit_memory_observe_profile_plan",
    "_admit_memory_observe_profile_participant",
    "_admit_memory_recall_profile_plan",
    "_admit_memory_recall_profile_participant",
    "_admit_pin_observe",
    "_admit_pin_recall",
    "_begin_memory_observe_profile_caller_construction",
    "_begin_memory_recall_profile_caller_construction",
    "_begin_pin_observe",
    "_begin_profile_recall",
    "_build_dependency_fixture",
    "_build_profile_pin_fixture",
    "_dependent_selections",
    "_empty_observe_callback_drift",
    "_equal_memory_route_reference_replacement",
    "_equal_retention_route_reference_replacement",
    "_exact_resolver",
    "_lane_zero_drift",
    "_pin_retention_dependency",
    "_prepare_agent_run_memory_aware_outer_prebinding",
    "_profile_recall_selections",
    "_read_prepared_memory_profile_active_generation_pin_database",
    "_resolve_profile_scoped_model_embedding_operation_binding",
    "_resolver_globals",
    "_second_provider_callback_drift",
    "_selected_embedding_options_resolver",
    "active_generation_binding_resolution",
    "active_generation_participant_materialization",
    "active_generation_plan_admission",
    "active_generation_profile_participant_admission",
    "asyncio",
    "hashlib",
    "inspect",
    "install_enable_activate_plugin",
    "load_plugin_runtime_providers",
    "MemoryOperationPlanError",
    "memory_plan_currentness",
    "memory_plan_preparation",
    "mount_plugin_runtime",
    "patch",
    "pin_fixtures",
    "plan_fixtures",
    "profile_fixtures",
    "replace",
    "tempfile",
    "uuid4",
)


def _begin_profile_recall(
    fixture: profile_fixtures._Fixture,
    selections: tuple[_MemoryRecallPrebindingSelection, ...],
) -> _MemoryRecallProfilePlanAdmissionLease:
    claim = _begin_memory_recall_profile_caller_construction(
        outer_prebinding=fixture.outer_prebinding,
        selections=selections,
    )
    return claim._begin_plan_admission(selections=selections)


def _exact_resolver(
    fixture: _ProfilePinFixture,
    provider_id: str,
) -> MemoryActiveGenerationPinResolverReference:
    return next(
        reference
        for reference in fixture.runtime.memory_active_generation_pin_resolvers
        if reference.provider_id == provider_id
    )


def _selected_embedding_options_resolver(fixture: _ProfilePinFixture) -> Any:
    return next(
        reference
        for reference in fixture.runtime.model_provider_option_resolvers
        if reference.provider_id == pin_fixtures.EMBEDDING_PROVIDER_ID
    )


def _pin_retention_dependency(
    fixture: _ProfilePinFixture,
) -> MemoryRetentionInferenceDependency:
    owner_activation = next(
        activation
        for activation in fixture.runtime.activated_manifest_digests
        if activation.plugin_id == pin_fixtures.MEMORY_PLUGIN_ID
    )
    provider = next(
        descriptor
        for descriptor in fixture.runtime.active_capabilities.descriptors_for(
            MODEL_INFER_CAPABILITY_NAME
        )
        if descriptor.provider_id == MODEL_INFER_PROVIDER_ID
    )
    provider_activation = next(
        activation
        for activation in fixture.runtime.activated_manifest_digests
        if activation.plugin_id == MODEL_PROVIDER_PLUGIN_ID
    )
    provider_contract = next(
        sidecar
        for sidecar in fixture.runtime.provider_contract_sidecars
        if sidecar.provider_id == MODEL_INFER_PROVIDER_ID
    )
    authority = next(
        descriptor
        for descriptor in fixture.runtime.model_inference_authorities
        if descriptor.provider_id == MODEL_INFER_PROVIDER_ID
    )
    binding_plan = plan_model_inference_provider_bindings(
        active_capabilities=handler_ready_active_capabilities(
            fixture.runtime,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
        ),
        primary_provider_id=MODEL_INFER_PROVIDER_ID,
        downstream_provider_id=None,
        downstream_requirements=fixture.runtime.model_inference_downstream_requirements,
    )
    binding_context = model_inference_provider_binding_context_from_plan(binding_plan)
    if binding_context is None:
        raise AssertionError("retention binding context did not resolve")
    authority_scope = ModelInferenceAuthorityScope.from_parts(
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        provider_class=authority.provider_class,
        model_id=RETENTION_MODEL_ID,
        data_egress_class=authority.data_egress_class,
        connection_type_id=authority.connection_type_id,
    )
    return MemoryRetentionInferenceDependency(
        caller_activation=owner_activation,
        provider=provider,
        provider_activation=provider_activation,
        provider_contract=provider_contract,
        authority_scope=authority_scope,
        binding_context=binding_context,
    )


def _resolver_globals(resolver: Any) -> dict[str, Any]:
    while hasattr(resolver, "__wrapped__"):
        resolver = object.__getattribute__(resolver, "__wrapped__")
    return object.__getattribute__(resolver, "__globals__")


def _lane_zero_drift(
    fixture: profile_fixtures._Fixture,
    *,
    provider_id: str,
    drift_kind: str,
) -> _DriftControl:
    if drift_kind == "provider":
        provider = next(
            descriptor
            for descriptor in fixture.runtime.active_capabilities.descriptors_for(
                MEMORY_RECALL_CAPABILITY_NAME
            )
            if descriptor.provider_id == provider_id
        )
        original = provider.risk_class
        return _DriftControl(
            mutate=lambda: object.__setattr__(provider, "risk_class", RiskClass.LOW),
            restore=lambda: object.__setattr__(provider, "risk_class", original),
        )
    if drift_kind == "handler":
        handler = next(
            reference
            for reference in fixture.runtime.provider_handlers
            if reference.provider_id == provider_id
        )
        original = object.__getattribute__(handler, "handler")
        return _DriftControl(
            mutate=lambda: object.__setattr__(
                handler,
                "handler",
                lambda _request, _context: None,
            ),
            restore=lambda: object.__setattr__(handler, "handler", original),
        )
    if drift_kind == "source":
        manifest_path = fixture.memory.source_root / "memory_plan_provider_1" / "plugin.json"
        original = manifest_path.read_text(encoding="utf-8")

        def mutate_source() -> None:
            manifest = json.loads(original)
            manifest["version"] = "9.9.9"
            manifest_path.write_text(
                json.dumps(manifest, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )

        return _DriftControl(
            mutate=mutate_source,
            restore=lambda: manifest_path.write_text(original, encoding="utf-8"),
        )
    raise AssertionError(f"unsupported drift kind: {drift_kind}")


def _empty_observe_callback_drift(
    fixture: _ProfilePinFixture,
    *,
    drift_kind: str,
) -> _DriftControl:
    if drift_kind == "settings":
        return _DriftControl(
            mutate=lambda: replace_plugin_settings(
                storage_provider=sqlite_storage_provider(fixture.pin.app_home),
                home=fixture.pin.app_home,
                plugin_source_roots=(fixture.pin.source_root,),
                plugin_id=pin_fixtures.MEMORY_PLUGIN_ID,
                settings={
                    "embedding_target": {
                        "provider_id": pin_fixtures.EMBEDDING_PROVIDER_ID,
                        "model_id": pin_fixtures.EMBEDDING_MODEL_ID,
                    }
                },
                expected_revision=fixture.pin.settings_revision,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                runtime_snapshot=fixture.runtime,
            ),
            restore=lambda: None,
        )
    if drift_kind == "provider":
        provider = next(
            descriptor
            for descriptor in fixture.runtime.active_capabilities.descriptors_for(
                MEMORY_OBSERVE_CAPABILITY_NAME
            )
            if descriptor.provider_id == pin_fixtures.OBSERVE_PROVIDER_ID
        )
        original = provider.risk_class
        return _DriftControl(
            mutate=lambda: object.__setattr__(provider, "risk_class", RiskClass.LOW),
            restore=lambda: object.__setattr__(provider, "risk_class", original),
        )
    if drift_kind == "source":
        manifest_path = fixture.pin.source_root / "memory_pin_materialization" / "plugin.json"
        original = manifest_path.read_text(encoding="utf-8")

        def mutate_source() -> None:
            manifest = json.loads(original)
            manifest["version"] = "9.9.9"
            manifest_path.write_text(
                json.dumps(manifest, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )

        return _DriftControl(
            mutate=mutate_source,
            restore=lambda: manifest_path.write_text(original, encoding="utf-8"),
        )
    raise AssertionError(f"unsupported callback drift kind: {drift_kind}")


def _second_provider_callback_drift(
    fixture: _ProfilePinFixture,
    *,
    provider_id: str,
    drift_kind: str,
) -> _DriftControl:
    if drift_kind == "provider":
        provider = next(
            descriptor
            for descriptor in fixture.runtime.active_capabilities.descriptors_for(
                MEMORY_OBSERVE_CAPABILITY_NAME
            )
            if descriptor.provider_id == provider_id
        )
        original = provider.risk_class
        return _DriftControl(
            mutate=lambda: object.__setattr__(provider, "risk_class", RiskClass.LOW),
            restore=lambda: object.__setattr__(provider, "risk_class", original),
        )
    if drift_kind == "source":
        manifest_path = fixture.pin.source_root / "memory_plan_provider_2" / "plugin.json"
        original = manifest_path.read_text(encoding="utf-8")

        def mutate_source() -> None:
            manifest = json.loads(original)
            manifest["version"] = "9.9.9"
            manifest_path.write_text(
                json.dumps(manifest, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )

        return _DriftControl(
            mutate=mutate_source,
            restore=lambda: manifest_path.write_text(original, encoding="utf-8"),
        )
    raise AssertionError(f"unsupported later-lane drift kind: {drift_kind}")


def _equal_memory_route_reference_replacement(
    fixture: _ProfilePinFixture,
    *,
    replacement_kind: str,
) -> _DriftControl:
    if replacement_kind == "provider":
        registry = fixture.runtime.active_capabilities
        buckets = object.__getattribute__(registry, "_descriptors_by_capability")
        bucket = buckets[MEMORY_RECALL_CAPABILITY_NAME]
        original = next(
            descriptor
            for descriptor in bucket
            if descriptor.provider_id == pin_fixtures.RECALL_PROVIDER_ID
        )
        replacement = replace(original)

        def mutate_provider() -> None:
            bucket.remove(original)
            bucket.add(replacement)

        def restore_provider() -> None:
            bucket.remove(replacement)
            bucket.add(original)

        control = _DriftControl(mutate=mutate_provider, restore=restore_provider)
    elif replacement_kind == "activation":
        original_values = fixture.runtime.activated_manifest_digests
        original = next(
            activation
            for activation in original_values
            if activation.plugin_id == pin_fixtures.MEMORY_PLUGIN_ID
        )
        replacement = replace(original)
        control = _tuple_reference_replacement(
            fixture.runtime,
            field_name="activated_manifest_digests",
            original_values=original_values,
            original=original,
            replacement=replacement,
        )
    elif replacement_kind == "sidecar":
        original_values = fixture.runtime.provider_contract_sidecars
        original = next(
            sidecar
            for sidecar in original_values
            if sidecar.provider_id == pin_fixtures.RECALL_PROVIDER_ID
            and sidecar.contract_digest == MEMORY_RECALL_CONTRACT_DIGEST
        )
        replacement = replace(original)
        control = _tuple_reference_replacement(
            fixture.runtime,
            field_name="provider_contract_sidecars",
            original_values=original_values,
            original=original,
            replacement=replacement,
        )
    elif replacement_kind == "load_result":
        original_values = fixture.runtime.plugin_results
        original = next(
            result
            for result in original_values
            if result.plugin_id == pin_fixtures.MEMORY_PLUGIN_ID
        )
        replacement = replace(original)
        control = _tuple_reference_replacement(
            fixture.runtime,
            field_name="plugin_results",
            original_values=original_values,
            original=original,
            replacement=replacement,
        )
    elif replacement_kind == "handler":
        original_values = fixture.runtime.provider_handlers
        original = next(
            handler
            for handler in original_values
            if handler.provider_id == pin_fixtures.RECALL_PROVIDER_ID
        )
        replacement = replace(original)
        control = _tuple_reference_replacement(
            fixture.runtime,
            field_name="provider_handlers",
            original_values=original_values,
            original=original,
            replacement=replacement,
        )
    else:
        raise AssertionError(f"unsupported Memory route replacement: {replacement_kind}")
    if replacement != original or replacement is original:
        raise AssertionError("route replacement must be equal but identity-distinct")
    return control


def _equal_retention_route_reference_replacement(
    fixture: _ProfilePinFixture,
    *,
    replacement_kind: str,
) -> _DriftControl:
    provider_id = MODEL_INFER_PROVIDER_ID
    provider_plugin_id = MODEL_PROVIDER_PLUGIN_ID
    if replacement_kind == "provider":
        registry = fixture.runtime.active_capabilities
        buckets = object.__getattribute__(registry, "_descriptors_by_capability")
        bucket = buckets[MODEL_INFER_CAPABILITY_NAME]
        original = next(
            descriptor for descriptor in bucket if descriptor.provider_id == provider_id
        )
        replacement = replace(original)

        def mutate_provider() -> None:
            bucket.remove(original)
            bucket.add(replacement)

        def restore_provider() -> None:
            bucket.remove(replacement)
            bucket.add(original)

        control = _DriftControl(mutate=mutate_provider, restore=restore_provider)
    elif replacement_kind == "activation":
        original_values = fixture.runtime.activated_manifest_digests
        original = next(value for value in original_values if value.plugin_id == provider_plugin_id)
        replacement = replace(original)
        control = _tuple_reference_replacement(
            fixture.runtime,
            field_name="activated_manifest_digests",
            original_values=original_values,
            original=original,
            replacement=replacement,
        )
    elif replacement_kind == "sidecar":
        original_values = fixture.runtime.provider_contract_sidecars
        original = next(value for value in original_values if value.provider_id == provider_id)
        replacement = replace(original)
        control = _tuple_reference_replacement(
            fixture.runtime,
            field_name="provider_contract_sidecars",
            original_values=original_values,
            original=original,
            replacement=replacement,
        )
    elif replacement_kind == "load_result":
        original_values = fixture.runtime.plugin_results
        original = next(value for value in original_values if value.plugin_id == provider_plugin_id)
        replacement = replace(original)
        control = _tuple_reference_replacement(
            fixture.runtime,
            field_name="plugin_results",
            original_values=original_values,
            original=original,
            replacement=replacement,
        )
    elif replacement_kind == "handler":
        original_values = fixture.runtime.provider_handlers
        original = next(value for value in original_values if value.provider_id == provider_id)
        replacement = replace(original)
        control = _tuple_reference_replacement(
            fixture.runtime,
            field_name="provider_handlers",
            original_values=original_values,
            original=original,
            replacement=replacement,
        )
    elif replacement_kind == "authority":
        original_values = fixture.runtime.model_inference_authorities
        original = next(value for value in original_values if value.provider_id == provider_id)
        replacement = replace(original)
        control = _tuple_reference_replacement(
            fixture.runtime,
            field_name="model_inference_authorities",
            original_values=original_values,
            original=original,
            replacement=replacement,
        )
    elif replacement_kind == "handler_callable":
        original = next(
            value for value in fixture.runtime.provider_handlers if value.provider_id == provider_id
        )
        original_callable = object.__getattribute__(original, "handler")
        replacement_callable = (
            (lambda _request, _context: None)
            if original.accepts_context
            else (lambda _request: None)
        )
        return _DriftControl(
            mutate=lambda: object.__setattr__(original, "handler", replacement_callable),
            restore=lambda: object.__setattr__(original, "handler", original_callable),
        )
    else:
        raise AssertionError(f"unsupported retention route replacement: {replacement_kind}")
    if replacement != original or replacement is original:
        raise AssertionError("route replacement must be equal but identity-distinct")
    return control


def _tuple_reference_replacement(
    owner: object,
    *,
    field_name: str,
    original_values: tuple[Any, ...],
    original: object,
    replacement: object,
) -> _DriftControl:
    replacement_values = tuple(
        replacement if value is original else value for value in original_values
    )
    return _DriftControl(
        mutate=lambda: object.__setattr__(owner, field_name, replacement_values),
        restore=lambda: object.__setattr__(owner, field_name, original_values),
    )
