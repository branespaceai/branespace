"""Explicit response-operator routes and a closed conversation construction plan."""

from __future__ import annotations

from dataclasses import dataclass, field

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.agents.runs.sequential.construction.operation.planning import (
    _stage_selection,
)
from branespace.app.services.agents.runs.sequential.construction.preparation.preflight import (
    _resolve_sequential_response_construction_preflight,
    _revalidate_sequential_response_construction_preflight,
)
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _require_mounted_runtime_current,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    AGENT_RUN_SEQUENTIAL_PUBLIC_TEXT_SUBJECT_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_ID,
    agent_run_sequential_response_construction_authority_binding,
    agent_run_sequential_response_construction_contract_identity,
    agent_run_sequential_response_construction_host_initiator_binding,
)
from branespace.kernel.domain.construction_flows.plans import (
    ConstructionGateBinding,
    ConstructionPlanRequest,
    ConstructionPortBinding,
    ConstructionSinkBinding,
    ConstructionSourceBinding,
)
from branespace.kernel.domain.construction_flows.primitives import (
    ConstructionAdmissionReason,
    ConstructionOperationId,
    Sha256Digest,
)
from branespace.kernel.domain.tools.agent.authority import response_construction as contract
from branespace.kernel.services.construction_flows.planning import ConstructionPlanPolicy


@dataclass(frozen=True, slots=True, repr=False)
class PreparedFunctionToolConstruction:
    selection: object = field(repr=False)
    display: object = field(repr=False)
    preflight: object = field(repr=False)

    def require_current(self):
        if _revalidate_sequential_response_construction_preflight(self.preflight) is not (
            ConstructionAdmissionReason.CURRENT
        ) or self.display != contract.construction_display(
            selection=self.selection.payload,
            stages=[stage.payload for stage in self.preflight.operator_runtime_identities],
        ):
            raise ValueError("function_tool_construction_unavailable")
        selected = tuple(
            dict.fromkeys(stage["provider_plugin_id"] for stage in self.display["stages"])
        )
        if selected:
            fence = self.preflight._runtime_fence
            if (
                _require_mounted_runtime_current(
                    home=fence.app_home,
                    plugin_source_roots=fence.source_roots,
                    mounted_runtime=fence.mounted_runtime,
                    selected_plugin_ids=selected,
                )
                is not fence.runtime_snapshot
            ):
                raise ValueError("function_tool_construction_unavailable")

    def __copy__(self):
        raise TypeError("function_tool_construction_custody_is_private")

    def __deepcopy__(self, memo):
        raise TypeError("function_tool_construction_custody_is_private")

    def __reduce_ex__(self, protocol):
        raise TypeError("function_tool_construction_custody_is_private")


def prepare_function_tool_construction(*, profile, selection, command_origin):
    if selection is None:
        return None
    selected = contract.construction_selection(selection)
    preflight = _resolve_sequential_response_construction_preflight(
        selection=selected,
        command_origin=command_origin,
        source_records=discover_source_plugins(profile.source_roots).records,
        mounted_runtime=profile.mounted_runtime,
        runtime_snapshot=profile.mounted_runtime.loading_result,
        app_home=profile.home,
        source_roots=profile.source_roots,
    )
    prepared = PreparedFunctionToolConstruction(
        selected,
        contract.construction_display(
            selection=selected.payload,
            stages=[stage.payload for stage in preflight.operator_runtime_identities],
        ),
        preflight,
    )
    prepared.require_current()
    return prepared


def seal_function_tool_construction(*, prepared, authority_scope, invocation_id):
    prepared.require_current()
    authority = agent_run_sequential_response_construction_authority_binding(authority_scope)
    subject = agent_run_sequential_response_construction_contract_identity(
        AGENT_RUN_SEQUENTIAL_PUBLIC_TEXT_SUBJECT_SCHEMA_ID
    )
    transform = agent_run_sequential_response_construction_contract_identity(
        AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_ID
    )
    port = contract.construction_contract(contract.CONSTRUCTION_PORT)
    disclosure = contract.construction_contract(contract.CONSTRUCTION_DISCLOSURE)
    result = ConstructionPlanPolicy.prepare(
        ConstructionPlanRequest(
            operation_id=ConstructionOperationId("function-tool-response:" + invocation_id),
            initiator=agent_run_sequential_response_construction_host_initiator_binding(
                authority_scope
            ),
            profile=contract.construction_profile(),
            profile_port_contract=port,
            source=ConstructionSourceBinding(
                adapter=contract.construction_adapter(contract.CONSTRUCTION_SOURCE),
                source_contract=contract.construction_contract(contract.CONSTRUCTION_SOURCE),
                subject_contract=subject,
                supported_port_contracts=(port,),
                authority=authority,
            ),
            port=ConstructionPortBinding(
                port_contract=port,
                subject_contract=subject,
                transform_protocol=transform,
                sink_contract=disclosure,
            ),
            stages=tuple(
                _stage_selection(
                    evidence=stage,
                    subject_contract=subject,
                    transform_contract=transform,
                    authority=authority,
                )
                for stage in prepared.preflight.operators
            ),
            gate=ConstructionGateBinding(
                adapter=contract.construction_adapter(contract.CONSTRUCTION_GATE),
                gate_contract=contract.construction_contract(contract.CONSTRUCTION_GATE),
                subject_contract=subject,
                authority=authority,
            ),
            sink=ConstructionSinkBinding(
                adapter=contract.construction_adapter(contract.CONSTRUCTION_SINK),
                sink_contract=disclosure,
                subject_contract=subject,
                destination_scope_commitment=Sha256Digest(authority_scope.digest),
                authority=authority,
            ),
        )
    )
    if result.plan is None:
        raise ValueError("function_tool_construction_unavailable")
    ConstructionPlanPolicy.require_ready(result.plan)
    return result.plan
