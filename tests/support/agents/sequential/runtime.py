from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
from collections.abc import Iterator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

from branespace.app.runtime.agent_worker.recipe import (
    AgentRunSequentialWorkerLaunchRecipe,
)
from branespace.app.runtime.agent_worker.session import (
    AgentRunSequentialWorkerBootstrapSession,
    launch_agent_run_sequential_worker,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.resource_profile import (
    SequentialRunComputerResourcePreparation,
    prepare_sequential_run_computer_resource,
)
from branespace.app.services.agents.runs.sequential.preparation.session.contracts import (
    SequentialRunDelegationScopeSeed,
)
from branespace.app.services.agents.runs.sequential.preparation.session.fixture_initialization import (
    _initialize_sequential_agent_session_for_test_fixture,
)
from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGates,
)
from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    handler_ready_active_capabilities,
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.models.inference.bindings import (
    model_inference_provider_binding_context_from_plan,
    plan_model_inference_provider_bindings,
)
from branespace.app.services.models.inference.bound_invocations import (
    _preseal_model_inference_child,
    _PresealedModelInferenceChild,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunInitiator,
    AgentRunRequest,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_SEQUENTIAL_CONTEXTUAL_CONTRACT_DIGEST,
    AGENT_RUN_SEQUENTIAL_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_CONTRACT_DIGEST,
    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunBinding,
    sequential_agent_run_authority_scope,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_worker_contracts import (
    AgentRunSequentialComputerPlan,
    AgentRunSequentialWorkerSettings,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
    ComputerExecutionResponse,
)
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
)
from branespace.kernel.domain.models.model_inference_authority import (
    ModelInferenceAuthorityScope,
)
from branespace.kernel.domain.models.model_inference_contextual import (
    MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST,
    MODEL_INFER_CONTEXTUAL_CONTRACT_ID,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from tests.support.agents.sequential.computer_policy import (
    configure_computer_policy,
    delegation_times,
)
from tests.support.agents.sequential.execution_preparation import (
    prepare_preconsent_sequential_agent_run_execution_fixture,
)
from tests.support.agents.sequential.memory_runtime import (
    _MEMORY_SCOPE_ID,
    SequentialBoundMemoryAdmission,
    SequentialBoundMemoryCoordination,
    SequentialBoundMemoryRuntimeOwners,
    build_sequential_bound_memory_runtime_owners,
    finalize_sequential_bound_memory_coordination,
    prepare_sequential_bound_memory_admission,
    release_sequential_bound_memory_initial_generation_fence_for_test_fixture,
    sequential_bound_memory_binding_fields,
)
from tests.support.memory.operations.operation_plan_dependencies import (
    MODEL_INFER_CONTRACT_DIGEST,
    MODEL_INFER_CONTRACT_ID,
    MODEL_INFER_PROVIDER_ID,
    MODEL_PROVIDER_PLUGIN_ID,
    RETENTION_MODEL_ID,
    _activation,
    _build_dependency_fixture,
)
from tests.support.memory.operations.operation_plans import PROVIDER_ONE_PLUGIN_ID
from tests.support.models.inference_provider import grant_scoped_model_infer
from tests.support.plugins.catalog import conformance_plugin_directory
from tests.support.plugins.lifecycle import install_enable_activate_plugin
from tests.support.secrets.recording_vault import RecordingReadWriteVault

if TYPE_CHECKING:
    from branespace.app.services.agents.runs.sequential.execution.coordinator.preparation import (
        _SequentialAgentRunExecutionCustody,
    )

AGENT_PLUGIN_ID = "ai.branespace.fixture.sequential_agent"
AGENT_PROVIDER_ID = f"{AGENT_PLUGIN_ID}.local"
COMPUTER_PLUGIN_ID = "ai.branespace.fixture.sequential_computer"
COMPUTER_PROVIDER_ID = f"{COMPUTER_PLUGIN_ID}.local"
RESPONSE_CONSTRUCTION_PLUGIN_ID = "ai.branespace.provider.public_text_link_filter"
RESPONSE_CONSTRUCTION_PROVIDER_ID = f"{RESPONSE_CONSTRUCTION_PLUGIN_ID}.default"
AGENT_VERSION = "0.1.0"

_AGENT_CONTRACT_REFERENCE = {
    "steward_plugin_id": "ai.branespace.core.agent_runtime",
    "contract_id": "agent.run.sequential.trusted_host.v1",
    "contract_digest": AGENT_RUN_SEQUENTIAL_CONTRACT_DIGEST,
}
_CONTEXTUAL_AGENT_CONTRACT_REFERENCE = {
    "steward_plugin_id": "ai.branespace.core.agent_runtime",
    "contract_id": AGENT_RUN_SEQUENTIAL_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE,
    "contract_digest": AGENT_RUN_SEQUENTIAL_CONTEXTUAL_CONTRACT_DIGEST,
}
_MODEL_CONTRACT_REFERENCE = {
    "steward_plugin_id": "ai.branespace.core.models",
    "contract_id": MODEL_INFER_CONTRACT_ID,
    "contract_digest": MODEL_INFER_CONTRACT_DIGEST,
}
_CONTEXTUAL_MODEL_CONTRACT_REFERENCE = {
    "steward_plugin_id": "ai.branespace.core.models",
    "contract_id": MODEL_INFER_CONTEXTUAL_CONTRACT_ID,
    "contract_digest": MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST,
}
_COMPUTER_CONTRACT_REFERENCE = {
    "steward_plugin_id": COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
    "contract_id": COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    "contract_digest": COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
}


@dataclass(slots=True)
class SequentialRuntimeFixture:
    app_home: Path
    source_root: Path
    mounted_runtime: MountedPluginRuntime
    worker: AgentRunSequentialWorkerBootstrapSession
    custody: _SequentialAgentRunExecutionCustody
    model_call_log: Path
    memory_call_logs: tuple[Path, Path]
    memory_owners: SequentialBoundMemoryRuntimeOwners | None
    worker_recipe: AgentRunSequentialWorkerLaunchRecipe
    consumed_challenge_token: str
    computer_resource: SequentialRunComputerResourcePreparation
    computer_process_gates: ComputerExecutionProcessGates
    runtime_scope: object
    binding: SequentialAgentRunBinding
    request: AgentRunRequest
    worker_settings: AgentRunSequentialWorkerSettings
    computer_plan: AgentRunSequentialComputerPlan
    model_child: _PresealedModelInferenceChild


@contextmanager
def sequential_runtime_fixture(
    root: Path,
    *,
    handler_source: str,
    command_origin: str = "local.cli",
    goal_text: str = "goal",
    artifact_inputs: tuple[Mapping[str, object], ...] = (),
    model_request_rejected: bool = False,
    memory_mode: str = "disabled",
    memory_recall_items: tuple[str, ...] = (),
    memory_observe_calls_retention: bool = False,
    model_echo_last_input: bool = False,
    model_output_text: str | None = None,
    model_output_texts: tuple[str, ...] | None = None,
    computer_allowance: int = 1,
    computer_policy: dict[str, int] | None = None,
    computer_approval_requirement: str = "run_delegated",
    delegation_lifetime_seconds: int = 300,
    computer_response_payload: Mapping[str, object] | None = None,
    computer_cancel_response_on_signal: bool = False,
    handler_name: str = "handle",
    consumed_challenge_token: str = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8",
    with_response_construction_provider: bool = False,
) -> Iterator[SequentialRuntimeFixture]:
    if type(command_origin) is not str or command_origin not in {"local.cli", "local.http"}:
        raise ValueError("sequential runtime fixture command origin is invalid")
    if type(goal_text) is not str or not goal_text:
        raise ValueError("sequential runtime fixture goal must be non-empty text")
    if type(artifact_inputs) is not tuple:
        raise TypeError("sequential runtime fixture artifact inputs must be a tuple")
    if type(model_request_rejected) is not bool:
        raise TypeError("sequential runtime fixture model-rejection flag is invalid")
    request_payload: dict[str, object] = {
        "schema_version": 1,
        "goal": [{"type": "text", "text": goal_text}],
        "metadata": {},
    }
    if artifact_inputs:
        request_payload["attachments"] = list(artifact_inputs)
    request = AgentRunRequest.from_sequential_payload(request_payload)
    exact_artifact_inputs = tuple(request.payload.get("attachments", ()))
    if memory_mode not in ("disabled", "bound"):
        raise ValueError("sequential runtime fixture Memory mode is invalid")
    if type(memory_recall_items) is not tuple or any(
        type(item) is not str or not item for item in memory_recall_items
    ):
        raise ValueError("sequential runtime fixture Recall items are invalid")
    if memory_mode == "disabled" and memory_recall_items:
        raise ValueError("disabled sequential Memory cannot supply Recall items")
    if type(memory_observe_calls_retention) is not bool:
        raise TypeError("sequential Memory Observe-retention flag is invalid")
    if memory_observe_calls_retention and memory_mode != "bound":
        raise ValueError("sequential Memory Observe retention requires bound mode")
    if type(model_echo_last_input) is not bool:
        raise TypeError("sequential runtime fixture model echo flag is invalid")
    if model_output_text is not None and (
        type(model_output_text) is not str or not model_output_text
    ):
        raise ValueError("sequential runtime fixture model output text is invalid")
    if model_output_texts is not None and (
        type(model_output_texts) is not tuple
        or not model_output_texts
        or any(type(value) is not str or not value for value in model_output_texts)
    ):
        raise ValueError("sequential runtime fixture model output sequence is invalid")
    if model_output_text is not None and model_output_texts is not None:
        raise ValueError("sequential runtime fixture model behavior is ambiguous")
    if model_echo_last_input and (model_output_text is not None or model_output_texts is not None):
        raise ValueError("sequential runtime fixture model behavior is ambiguous")
    if computer_approval_requirement not in {"run_delegated", "per_operation"}:
        raise ValueError("sequential runtime fixture approval requirement is invalid")
    if type(computer_cancel_response_on_signal) is not bool:
        raise TypeError("sequential runtime fixture computer cancellation flag is invalid")
    raw_computer_response = (
        {"schema_version": 1, "outcome": "launch_failed"}
        if computer_response_payload is None
        else computer_response_payload
    )
    computer_response = ComputerExecutionResponse.from_payload(
        raw_computer_response,
        contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    )
    normalized_computer_response = to_json_compatible(computer_response.payload)
    if type(normalized_computer_response) is not dict:
        raise ValueError("sequential runtime fixture computer response is invalid")
    if type(handler_name) is not str or not handler_name.isidentifier():
        raise ValueError("sequential runtime fixture handler name is invalid")
    if type(consumed_challenge_token) is not str or not consumed_challenge_token:
        raise ValueError("sequential runtime fixture challenge token is invalid")
    if type(with_response_construction_provider) is not bool:
        raise TypeError("response-construction fixture flag is invalid")
    root = root.expanduser().resolve()
    base, model_call_log = _build_dependency_fixture(
        root,
        memory_recall_items=memory_recall_items,
        memory_scope_id=_MEMORY_SCOPE_ID,
        model_behavior="echo_last_input" if model_echo_last_input else "fixed",
        model_output_text=model_output_text,
        model_output_texts=model_output_texts,
        model_contextual=bool(exact_artifact_inputs),
        model_request_rejected=model_request_rejected,
        with_memory_provider_database=memory_mode == "bound",
        synchronous_memory_handlers=memory_mode == "bound",
        with_retention_settings=memory_mode == "bound",
        memory_observe_calls_retention=memory_observe_calls_retention,
    )
    # Setup below replaces this preliminary runtime after adding Agent facets.
    # Its consumers have settled; it must not retain a second selected pool.
    base.runtime.close()
    configure_computer_policy(
        base.app_home, computer_policy, computer_allowance, delegation_lifetime_seconds
    )
    _copy_contract_stewards(base.source_root)
    if with_response_construction_provider:
        _copy_response_construction_provider(base.source_root)
    _write_agent_plugin(
        base.source_root,
        handler_source=handler_source,
        handler_name=handler_name,
        agent_contract_reference=(
            _CONTEXTUAL_AGENT_CONTRACT_REFERENCE
            if exact_artifact_inputs
            else _AGENT_CONTRACT_REFERENCE
        ),
        model_contract_reference=(
            _CONTEXTUAL_MODEL_CONTRACT_REFERENCE
            if exact_artifact_inputs
            else _MODEL_CONTRACT_REFERENCE
        ),
    )
    if computer_cancel_response_on_signal:
        _write_computer_plugin(
            base.source_root,
            response_payload=normalized_computer_response,
            cancel_response_on_signal=True,
        )
    else:
        _write_computer_plugin(
            base.source_root,
            response_payload=normalized_computer_response,
        )
    plugin_ids = [
        "ai.branespace.core.agent_runtime",
        "ai.branespace.core.computer_resources",
        AGENT_PLUGIN_ID,
        COMPUTER_PLUGIN_ID,
    ]
    if with_response_construction_provider:
        plugin_ids.append(RESPONSE_CONSTRUCTION_PLUGIN_ID)
    for plugin_id in plugin_ids:
        install_enable_activate_plugin(base.app_home, plugin_id, base.source_root)

    runtime = load_plugin_runtime_providers(
        home=base.app_home,
        plugin_source_roots=(base.source_root,),
    )
    _require_runtime_ready(runtime)
    fixture = replace(base, runtime=runtime)
    child = _model_child(fixture, contextual=bool(exact_artifact_inputs))
    grant_scoped_model_infer(
        fixture.app_home,
        caller_plugin_id=AGENT_PLUGIN_ID,
        provider_id=MODEL_INFER_PROVIDER_ID,
        provider_plugin_id=MODEL_PROVIDER_PLUGIN_ID,
        model_id=RETENTION_MODEL_ID,
        provider_class="deterministic_test",
        data_egress_class="none",
        connection_type_id=None,
    )
    if memory_mode == "bound":
        grant_scoped_model_infer(
            fixture.app_home,
            caller_plugin_id=PROVIDER_ONE_PLUGIN_ID,
            provider_id=MODEL_INFER_PROVIDER_ID,
            provider_plugin_id=MODEL_PROVIDER_PLUGIN_ID,
            model_id=RETENTION_MODEL_ID,
            provider_class="deterministic_test",
            data_egress_class="none",
            connection_type_id=None,
        )

    mounted = mount_plugin_runtime(
        home=fixture.app_home,
        loading_result=runtime,
        source_roots=(fixture.source_root,),
    )
    runtime_scope = mounted.open_operation_scope()
    worker: AgentRunSequentialWorkerBootstrapSession | None = None
    memory_admission: SequentialBoundMemoryAdmission | None = None
    memory_coordination: SequentialBoundMemoryCoordination | None = None
    memory_owners: SequentialBoundMemoryRuntimeOwners | None = None
    computer_process_gates = ComputerExecutionProcessGates()
    try:
        child = _preseal_model_inference_child(
            caller_activation=child.caller_activation,
            provider=child.provider,
            provider_activation=child.provider_activation,
            provider_contract=child.provider_contract,
            authority_scope=child.authority_scope,
            loading_result=runtime,
            app_home=fixture.app_home,
            plugin_source_roots=(fixture.source_root,),
            mounted_runtime=mounted,
            storage_provider=runtime._publication_metadata.storage_provider,
        )
        records = mounted.computer_resources.inspection_records(
            durable_quarantined_physical_resource_lock_ids=(),
        )
        matches = tuple(
            record
            for record in records
            if record.descriptor.display_label == "Sequential fixture computer"
        )
        if len(matches) != 1:
            raise AssertionError("sequential computer fixture did not mount exactly once")
        prepared_computer = mounted.computer_resources.prepare_resource_for_challenge(
            resource_reference=matches[0].descriptor.resource_reference,
            durable_quarantined_physical_resource_lock_ids=(),
        )
        times = delegation_times(delegation_lifetime_seconds)
        computer_resource = prepare_sequential_run_computer_resource(
            app_home=fixture.app_home,
            storage_provider=runtime_storage_provider(fixture.app_home, runtime),
            catalog=mounted.computer_resources,
            prepared_resource=prepared_computer,
            presenter_id=SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
            approval_method=SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
            predicate_count=1,
            computer_allowance=computer_allowance,
            delegation_lifetime_seconds=delegation_lifetime_seconds,
            challenge_token=consumed_challenge_token,
        )
        facet = next(
            item
            for item in runtime.agent_run_sequential_worker_facets
            if item.provider_id == AGENT_PROVIDER_ID
        )
        recipe = facet.worker_launch_recipe
        if memory_mode == "bound":
            memory_admission = prepare_sequential_bound_memory_admission(
                fixture=fixture,
                mounted_runtime=mounted,
                worker_facet=facet,
                caller_plugin_id=AGENT_PLUGIN_ID,
            )
        binding = _binding(
            runtime=runtime,
            child=child,
            computer_binding=computer_resource.binding,
            requirement_digest=facet.runtime_requirement.digest,
            recipe=recipe,
            memory_admission=memory_admission,
        )
        commitment = "hmac-sha256:" + ("a" * 64)
        initiator = AgentRunInitiator.for_local_operator(command_origin=command_origin)
        authority = sequential_agent_run_authority_scope(
            initiator=initiator,
            binding=binding,
            plan_commitment=commitment,
        )
        if memory_admission is not None:
            memory_coordination = finalize_sequential_bound_memory_coordination(
                fixture=fixture,
                mounted_runtime=mounted,
                admission=memory_admission,
                binding=binding,
                authority_scope=authority,
            )
        initialized = _initialize_sequential_agent_session_for_test_fixture(
            app_home=fixture.app_home,
            storage_provider=runtime_storage_provider(fixture.app_home, runtime),
            initiator=initiator,
            binding=binding,
            authority_scope=authority,
            delegation_scope_seed=SequentialRunDelegationScopeSeed(
                challenge_id=str(uuid4()),
                invocation_id=str(uuid4()),
                command_origin=command_origin,
                authority_scope=f"app_home:{fixture.app_home}",
                agent_binding_digest=binding.digest,
                computer_binding_digest=binding.computer_binding_digest,
                physical_resource_lock_id=binding.computer_binding["physical_resource_lock_id"],
                principal_digest=binding.computer_binding["principal_digest"],
                policy_digest=binding.computer_binding["policy_digest"],
                limits_digest=binding.computer_binding["limits_digest"],
                predicate_count=1,
                plan_commitment=commitment,
                allowance_total=computer_allowance,
                issued_at=times[0],
                approved_at=times[1],
                consumed_at=times[2],
                expires_at=times[3],
                execution_profile=binding.payload["execution_profile"],
            ),
            computer_policy=computer_resource.policy,
            computer_limits=computer_resource.limits,
        )
        if initialized.custody is None:
            raise AssertionError("sequential session fixture did not initialize")
        claim = initialized.custody.claim_for_worker_launch()
        if memory_admission is not None:
            if memory_coordination is None:
                raise AssertionError("sequential Memory fixture lost exact coordination")
            # The fixture bypasses the production initial-challenge ceremony.
            # Mirror its strict-readback fence transfer only after the
            # synthetic session commit has returned exact launch custody.
            release_sequential_bound_memory_initial_generation_fence_for_test_fixture(
                admission=memory_admission,
                coordination=memory_coordination,
            )
        settings = AgentRunSequentialWorkerSettings(
            {
                "schema_id": "agent.run.sequential.worker_settings.v1",
                "schema_version": 1,
                "plugin_id": AGENT_PLUGIN_ID,
                "plugin_version": AGENT_VERSION,
                "manifest_digest": recipe.activated_manifest_digest,
                "revision": None,
                "settings": {},
            }
        )
        computer_plan = AgentRunSequentialComputerPlan(
            {
                "schema_id": "agent.run.sequential.computer_plan.v1",
                "schema_version": 1,
                "role_alias": "computer",
                "safe_resource_descriptor": prepared_computer.mounted_resource.descriptor.payload,
                "approved_cwd": "/tmp",
                "approved_predicates": [
                    {
                        "schema_id": "computer.execute.predicate.run_delegated.v1",
                        "schema_version": 1,
                        "predicate_ordinal": 1,
                        "approval_requirement": computer_approval_requirement,
                        "predicate_kind": "exact_executable",
                        "executable": "/bin/printf",
                    }
                ],
                "allowance_total": computer_allowance,
                "delegation_expires_at": times[3],
                "principal_class": "current_user",
                "computer_output_flow_id": (
                    "computer.output_to_agent_bound_model_and_local_operator.v1"
                ),
                "mediated_callbacks_only": True,
                "agent_worker_containment": "none",
            }
        )
        worker = launch_agent_run_sequential_worker(
            app_home=fixture.app_home,
            recipe=recipe,
        )
        if memory_coordination is not None:
            memory_owners = build_sequential_bound_memory_runtime_owners(
                fixture=fixture,
                mounted_runtime=mounted,
                coordination=memory_coordination,
                binding=binding,
                authority_scope=authority,
                claim=claim,
                request=request,
            )
        custody = prepare_preconsent_sequential_agent_run_execution_fixture(
            app_home=fixture.app_home,
            plugin_source_roots=(fixture.source_root,),
            mounted_runtime=mounted,
            runtime_scope=runtime_scope,
            initialized_session=claim,
            worker=worker,
            request=request,
            original_input=request.text_goals,
            worker_settings=settings,
            computer_plan=computer_plan,
            worker_recipe=recipe,
            computer=computer_resource,
            computer_process_gates=computer_process_gates,
            model=_bound_model(
                fixture,
                child,
                artifact_inputs=exact_artifact_inputs,
            ),
            memory_currentness=None if memory_owners is None else memory_owners.currentness,
            memory_recall_owner=None if memory_owners is None else memory_owners.recall_owner,
            memory_recall_revalidate=(
                None if memory_owners is None else memory_owners.recall_revalidate
            ),
            memory_observe_owner=None if memory_owners is None else memory_owners.observe_owner,
        )
        yield SequentialRuntimeFixture(
            app_home=fixture.app_home,
            source_root=fixture.source_root,
            mounted_runtime=mounted,
            worker=worker,
            custody=custody,
            model_call_log=model_call_log,
            memory_call_logs=fixture.call_logs,
            memory_owners=memory_owners,
            worker_recipe=recipe,
            consumed_challenge_token=consumed_challenge_token,
            computer_resource=computer_resource,
            computer_process_gates=computer_process_gates,
            runtime_scope=runtime_scope,
            binding=binding,
            request=request,
            worker_settings=settings,
            computer_plan=computer_plan,
            model_child=child,
        )
    finally:
        if worker is not None and not worker.is_closed:
            with suppress(BaseException):
                worker.terminate()
        with suppress(BaseException):
            runtime_scope.revoke()
        if memory_owners is not None:
            memory_owners.close()
        if memory_coordination is not None:
            memory_coordination.revoke()
        elif memory_admission is not None:
            memory_admission.revoke()
        computer_process_gates.finish_shutdown(timeout_seconds=0.0)
        asyncio.run(mounted.stop())


def _bound_model(
    fixture,
    child: _PresealedModelInferenceChild,
    *,
    artifact_inputs: tuple[Mapping[str, object], ...] = (),
):
    from branespace.app.services.agents.runs.sequential.callbacks.model.contracts import (
        SequentialBoundModelEffectCustody,
    )

    return SequentialBoundModelEffectCustody(
        app_home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        child=child,
        artifact_inputs=artifact_inputs,
        vault=RecordingReadWriteVault(),
    )


def _model_child(fixture, *, contextual: bool = False) -> _PresealedModelInferenceChild:
    owner = _activation(fixture, AGENT_PLUGIN_ID)
    provider = next(
        item
        for item in fixture.runtime.active_capabilities.descriptors_for(MODEL_INFER_CAPABILITY_NAME)
        if item.provider_id == MODEL_INFER_PROVIDER_ID
    )
    provider_activation = _activation(fixture, MODEL_PROVIDER_PLUGIN_ID)
    provider_contract = next(
        item
        for item in fixture.runtime.provider_contract_sidecars
        if item.provider_id == MODEL_INFER_PROVIDER_ID
        and item.contract_id
        == (MODEL_INFER_CONTEXTUAL_CONTRACT_ID if contextual else MODEL_INFER_CONTRACT_ID)
    )
    authority = next(
        item
        for item in fixture.runtime.model_inference_authorities
        if item.provider_id == MODEL_INFER_PROVIDER_ID
    )
    plan = plan_model_inference_provider_bindings(
        active_capabilities=handler_ready_active_capabilities(
            fixture.runtime,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
        ),
        primary_provider_id=MODEL_INFER_PROVIDER_ID,
        downstream_provider_id=None,
        downstream_requirements=fixture.runtime.model_inference_downstream_requirements,
    )
    binding_context = model_inference_provider_binding_context_from_plan(plan)
    if binding_context is None:
        raise AssertionError("sequential fixture model binding did not resolve")
    authority_scope = ModelInferenceAuthorityScope.from_parts(
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        provider_class=authority.provider_class,
        model_id=RETENTION_MODEL_ID,
        data_egress_class=authority.data_egress_class,
        connection_type_id=authority.connection_type_id,
    )
    return _PresealedModelInferenceChild(
        caller_activation=owner,
        provider=provider,
        provider_activation=provider_activation,
        provider_contract=provider_contract,
        authority_scope=authority_scope,
        binding_context=binding_context,
    )


def _binding(
    *,
    runtime,
    child,
    computer_binding,
    requirement_digest,
    recipe,
    memory_admission=None,
):
    contextual = child.provider_contract.contract_id == MODEL_INFER_CONTEXTUAL_CONTRACT_ID
    execution_profile = (
        AGENT_RUN_SEQUENTIAL_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE
        if contextual
        else AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE
    )
    agent_sidecar = next(
        item
        for item in runtime.provider_contract_sidecars
        if item.provider_id == AGENT_PROVIDER_ID and item.contract_id == execution_profile
    )
    computer = dict(computer_binding)
    model = child.provider_activation
    return SequentialAgentRunBinding(
        {
            "schema_id": "agent.run.sequential.binding.v1",
            "schema_version": 1,
            "execution_profile": execution_profile,
            "capability_name": "agent.run",
            "host_generation_id": computer["host_generation_id"],
            "agent_provider_id": AGENT_PROVIDER_ID,
            "agent_provider_plugin_id": AGENT_PLUGIN_ID,
            "agent_manifest_digest": recipe.activated_manifest_digest,
            "agent_runtime_artifact_revision": recipe.runtime_artifact_revision,
            "agent_contract_steward_plugin_id": agent_sidecar.steward_plugin_id,
            "agent_contract_id": agent_sidecar.contract_id,
            "agent_contract_digest": agent_sidecar.contract_digest,
            "agent_runtime_sidecar_steward_plugin_id": agent_sidecar.steward_plugin_id,
            "agent_runtime_sidecar_contract_id": agent_sidecar.contract_id,
            "agent_runtime_sidecar_contract_digest": agent_sidecar.contract_digest,
            "agent_worker_handler_facet_id": "agent.run.worker_handler.sequential.v1",
            "agent_settings_revision": None,
            "model_provider_id": child.provider.provider_id,
            "model_provider_plugin_id": child.provider.provider_plugin_id,
            "model_id": child.authority_scope.payload["model"]["model_id"],
            "model_manifest_digest": model.manifest_digest,
            "model_runtime_artifact_revision": model.runtime_artifact_revision,
            "model_contract_steward_plugin_id": child.provider_contract.steward_plugin_id,
            "model_contract_id": child.provider_contract.contract_id,
            "model_contract_digest": child.provider_contract.contract_digest,
            "model_runtime_sidecar_steward_plugin_id": (child.provider_contract.steward_plugin_id),
            "model_runtime_sidecar_contract_id": child.provider_contract.contract_id,
            "model_runtime_sidecar_contract_digest": (child.provider_contract.contract_digest),
            "model_authority_scope_schema_id": child.authority_scope.schema_id,
            "model_authority_scope_digest": child.authority_scope.digest,
            **sequential_bound_memory_binding_fields(memory_admission),
            "computer_binding": computer,
            "computer_output_flow_id": (
                "computer.output_to_agent_bound_model_and_local_operator.v1"
            ),
            "runtime_requirement_digest": requirement_digest,
        }
    )


def _copy_contract_stewards(source_root: Path) -> None:
    repository = Path(__file__).resolve().parents[4]
    for source_name, destination_name in (
        ("core.agent_runtime", "core_agent_runtime"),
        ("core.computer_resources", "core_computer_resources"),
    ):
        shutil.copytree(
            repository / "plugins" / source_name,
            source_root / destination_name,
        )


def _copy_response_construction_provider(source_root: Path) -> None:
    shutil.copytree(
        conformance_plugin_directory("provider.public_text_link_filter"),
        source_root / "provider_public_text_link_filter",
    )


def _write_agent_plugin(
    source_root: Path,
    *,
    handler_source: str,
    handler_name: str,
    agent_contract_reference: Mapping[str, str] = _AGENT_CONTRACT_REFERENCE,
    model_contract_reference: Mapping[str, str] = _MODEL_CONTRACT_REFERENCE,
) -> None:
    execution_profile = agent_contract_reference["contract_id"]
    plugin = source_root / "sequential_agent"
    plugin.mkdir()
    manifest = {
        "id": AGENT_PLUGIN_ID,
        "name": "Sequential agent fixture",
        "version": AGENT_VERSION,
        "type": "feature",
        "entrypoints": {"python": "runtime:register"},
        "runtime_artifacts": ["runtime.py", "sequential.py"],
        "capabilities": {
            "provides": [
                {
                    "name": "agent.run",
                    "risk_class": "high",
                    "contract_references": [dict(agent_contract_reference)],
                }
            ],
            "requires": ["model.infer"],
            "contract_requirements": [
                {"name": "model.infer", "accepts": [dict(model_contract_reference)]}
            ],
        },
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
    }
    (plugin / "plugin.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (plugin / "runtime.py").write_text(
        f"""def register(context):
    context.provide_capability(
        provider_id={AGENT_PROVIDER_ID!r},
        capability_name="agent.run",
        risk_class="high",
    )
    context.declare_agent_run_worker_handler(
        provider_id={AGENT_PROVIDER_ID!r},
        execution_profile={execution_profile!r},
        staged_module_name="sequential",
        handler_name={handler_name!r},
    )
    context.declare_provider_contract(
        provider_id={AGENT_PROVIDER_ID!r},
        steward_plugin_id="ai.branespace.core.agent_runtime",
        contract_id={execution_profile!r},
        contract_digest={agent_contract_reference["contract_digest"]!r},
    )
""",
        encoding="utf-8",
    )
    (plugin / "sequential.py").write_text(handler_source, encoding="utf-8")


def _write_computer_plugin(
    source_root: Path,
    *,
    response_payload: Mapping[str, object],
    cancel_response_on_signal: bool = False,
    call_log_path: Path | None = None,
) -> None:
    windows = sys.platform == "win32"
    contract_id = (
        COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID
        if windows
        else COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID
    )
    contract_digest = (
        COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_DIGEST
        if windows
        else COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST
    )
    contract_reference = dict(
        _COMPUTER_CONTRACT_REFERENCE, contract_id=contract_id, contract_digest=contract_digest
    )
    shell = str(Path(os.environ["SYSTEMROOT"]) / "System32" / "cmd.exe") if windows else "/bin/sh"
    plugin = source_root / "sequential_computer"
    plugin.mkdir()
    manifest = {
        "id": COMPUTER_PLUGIN_ID,
        "name": "Sequential computer fixture",
        "version": "0.1.0",
        "type": "provider",
        "entrypoints": {"python": "runtime:register"},
        "runtime_artifacts": ["runtime.py"],
        "capabilities": {
            "provides": [
                {
                    "name": "computer.execute",
                    "risk_class": "critical",
                    "contract_references": [contract_reference],
                }
            ],
            "requires": [],
        },
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
    }
    (plugin / "plugin.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    call_log_body = (
        """    with open(CALL_LOG_PATH, "a", encoding="utf-8") as stream:
        stream.write("computer.execute called\\n")
        stream.flush()
"""
        if call_log_path is not None
        else ""
    )
    execute_body = call_log_body + (
        """    while not context.cancellation_requested():
        time.sleep(0.002)
    return ComputerExecutionResponse.from_payload(
        {"schema_version": 1, "outcome": "cancelled"},
        contract_id=CONTRACT_ID,
    )
"""
        if cancel_response_on_signal
        else f"""    return ComputerExecutionResponse.from_payload(
        {response_payload!r},
        contract_id=CONTRACT_ID,
    )
"""
    )
    (plugin / "runtime.py").write_text(
        f"""from branespace.app.runtime.computer.host import resolve_local_computer_host_facts
import time

from branespace.kernel.domain.computer.resources.computer_resources import (
    ComputerExecutionResponse,
)
from branespace.kernel.domain.computer.resources.execution_limits_policies import ComputerExecutionLimits
from branespace.kernel.domain.computer.resources.resource_declarations import (
    ComputerResourceAffordances,
    ComputerResourceDescriptorDeclaration,
    ComputerResourceShellProfile,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
    COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
)
from branespace.kernel.domain.governance.permissions import RiskClass

CONTRACT_ID = {contract_id!r}
CALL_LOG_PATH = {None if call_log_path is None else str(call_log_path)!r}


def resource():
    facts = resolve_local_computer_host_facts()
    return ComputerResourceDescriptorDeclaration(
        schema_id=COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
        provider_resource_id="sequential.local",
        provider_principal_revision="sequential-fixture-principal-v1",
        display_label="Sequential fixture computer",
        target_kind="local_current_host",
        platform_family=facts.platform_family,
        platform_release=facts.platform_release,
        platform_build=facts.platform_build,
        architecture=facts.architecture,
        shell_profiles=(ComputerResourceShellProfile(
            shell_profile_id={"shell.windows.cmd.v1" if windows else "shell.posix.sh.v1"!r},
            executable={shell!r},
            executable_revision="sequential-fixture-shell-v1",
            dialect_id={"shell.windows.cmd.v1" if windows else "shell.posix.v1"!r},
        ),),
        principal_class="current_user",
        trust_class="trusted_host",
        containment="none",
        affordances=ComputerResourceAffordances(
            filesystem="ambient", network="ambient", persistence="ambient",
            stdin="eof", pty="unsupported", streaming="buffered",
            background="unsupported", descendant_lifetime="unmanaged",
        ),
        limits=ComputerExecutionLimits(
            schema_id=COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
            deadline_milliseconds=120000, stdout_bytes=786432,
            stderr_bytes=786432, argument_count=128, argument_bytes=8192,
            aggregate_argument_bytes=65536, command_line_limit={32767 if windows else None!r},
            command_line_unit={"utf16_code_units" if windows else "none"!r}, concurrency=1,
        ),
    )


def execute(request, context):
{execute_body}


def register(context):
    context.provide_capability(
        provider_id={COMPUTER_PROVIDER_ID!r},
        capability_name="computer.execute",
        risk_class=RiskClass.CRITICAL,
        handler=execute,
    )
    context.declare_computer_resource_resolver(
        provider_id={COMPUTER_PROVIDER_ID!r}, resolver=resource,
    )
    context.declare_provider_contract(
        provider_id={COMPUTER_PROVIDER_ID!r},
        steward_plugin_id={COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID!r},
        contract_id={contract_id!r},
        contract_digest={contract_digest!r},
    )
""",
        encoding="utf-8",
    )


def _require_runtime_ready(runtime: PluginRuntimeLoadingResult) -> None:
    failures = tuple(
        result for result in runtime.plugin_results if result.state.value.startswith("failed")
    )
    if failures:
        raise AssertionError(
            "sequential runtime fixture failed to load: "
            + "; ".join(f"{item.plugin_id}: {item.detail}" for item in failures)
        )


__all__ = [
    "AGENT_PLUGIN_ID",
    "AGENT_PROVIDER_ID",
    "SequentialRuntimeFixture",
    "sequential_runtime_fixture",
]
