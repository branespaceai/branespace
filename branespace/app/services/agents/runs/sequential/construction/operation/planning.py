"""Exact sealed-plan assembly for private sequential construction operations."""

from __future__ import annotations

from branespace.app.services.agents.runs.sequential.construction.preparation.preflight import (
    _SequentialResponseConstructionOperatorPreflightEvidence,
    _SequentialResponseConstructionPreflightEvidence,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_DISCLOSURE_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_GATE_ID,
    AGENT_RUN_SEQUENTIAL_PUBLIC_TEXT_SUBJECT_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_PORT_ID,
    AGENT_RUN_SEQUENTIAL_RESPONSE_SOURCE_ADAPTER_ID,
    AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_ID,
    agent_run_sequential_response_construction_adapter_identity,
    agent_run_sequential_response_construction_authority_binding,
    agent_run_sequential_response_construction_contract_identity,
    agent_run_sequential_response_construction_host_initiator_binding,
    agent_run_sequential_response_construction_operation_id,
    agent_run_sequential_response_construction_profile_identity,
    agent_run_sequential_response_construction_stage_id,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunAuthorityScope,
)
from branespace.kernel.domain.construction_flows.plans import (
    ConstructionGateBinding,
    ConstructionOperatorRuntimeIdentity,
    ConstructionPlanRequest,
    ConstructionPortBinding,
    ConstructionSinkBinding,
    ConstructionSourceBinding,
    ConstructionStageSelection,
    SealedConstructionPlan,
)
from branespace.kernel.domain.construction_flows.primitives import (
    ConstructionHandlerShape,
    Sha256Digest,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.services.construction_flows.planning import ConstructionPlanPolicy

__all__: tuple[str, ...] = ()


def _seal_operation_plan(
    *,
    invocation_id: str,
    preflight: _SequentialResponseConstructionPreflightEvidence,
    authority_scope: SequentialAgentRunAuthorityScope,
) -> SealedConstructionPlan:
    display = preflight.display
    authority = agent_run_sequential_response_construction_authority_binding(authority_scope)
    source_contract = agent_run_sequential_response_construction_contract_identity(
        AGENT_RUN_SEQUENTIAL_RESPONSE_SOURCE_ADAPTER_ID
    )
    port_contract = agent_run_sequential_response_construction_contract_identity(
        AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_PORT_ID
    )
    subject_contract = agent_run_sequential_response_construction_contract_identity(
        AGENT_RUN_SEQUENTIAL_PUBLIC_TEXT_SUBJECT_SCHEMA_ID
    )
    transform_contract = agent_run_sequential_response_construction_contract_identity(
        AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_ID
    )
    gate_contract = agent_run_sequential_response_construction_contract_identity(
        AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_GATE_ID
    )
    sink_contract = agent_run_sequential_response_construction_contract_identity(
        AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_DISCLOSURE_SCHEMA_ID
    )
    source = ConstructionSourceBinding(
        adapter=agent_run_sequential_response_construction_adapter_identity(
            AGENT_RUN_SEQUENTIAL_RESPONSE_SOURCE_ADAPTER_ID
        ),
        source_contract=source_contract,
        subject_contract=subject_contract,
        supported_port_contracts=(port_contract,),
        authority=authority,
    )
    port = ConstructionPortBinding(
        port_contract=port_contract,
        subject_contract=subject_contract,
        transform_protocol=transform_contract,
        sink_contract=sink_contract,
    )
    stages = tuple(
        _stage_selection(
            evidence=evidence,
            subject_contract=subject_contract,
            transform_contract=transform_contract,
            authority=authority,
        )
        for evidence in preflight.operators
    )
    request = ConstructionPlanRequest(
        operation_id=agent_run_sequential_response_construction_operation_id(invocation_id),
        initiator=agent_run_sequential_response_construction_host_initiator_binding(
            authority_scope
        ),
        profile=agent_run_sequential_response_construction_profile_identity(),
        profile_port_contract=port_contract,
        source=source,
        port=port,
        stages=stages,
        gate=ConstructionGateBinding(
            adapter=agent_run_sequential_response_construction_adapter_identity(
                AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_GATE_ID
            ),
            gate_contract=gate_contract,
            subject_contract=subject_contract,
            authority=authority,
        ),
        sink=ConstructionSinkBinding(
            adapter=agent_run_sequential_response_construction_adapter_identity(
                display.payload["sink_adapter_id"]
            ),
            sink_contract=sink_contract,
            subject_contract=subject_contract,
            destination_scope_commitment=Sha256Digest(authority_scope.digest),
            authority=authority,
        ),
    )
    preparation = ConstructionPlanPolicy.prepare(request)
    if preparation.plan is None:
        raise ValueError
    ConstructionPlanPolicy.require_ready(preparation.plan)
    return preparation.plan


def _stage_selection(
    *,
    evidence: _SequentialResponseConstructionOperatorPreflightEvidence,
    subject_contract,
    transform_contract,
    authority,
) -> ConstructionStageSelection:
    stage = evidence.stage
    payload = stage.payload
    return ConstructionStageSelection(
        ordinal=stage.ordinal,
        stage_id=agent_run_sequential_response_construction_stage_id(stage.ordinal),
        operator=ConstructionOperatorRuntimeIdentity(
            provider_id=payload["provider_id"],
            provider_plugin_id=payload["provider_plugin_id"],
            capability_name=payload["capability_name"],
            risk_class=RiskClass(payload["risk_class"]),
            activated_manifest_digest=Sha256Digest(payload["activated_manifest_digest"]),
            runtime_artifact_revision=Sha256Digest(payload["runtime_artifact_revision"]),
            operator_contract=transform_contract,
            transform_protocol=transform_contract,
            input_subject_contract=subject_contract,
            output_subject_contract=subject_contract,
            handler_shape=ConstructionHandlerShape(payload["handler_shape"]),
        ),
        configuration_commitment=Sha256Digest(payload["configuration_digest"]),
        reveal_authority=authority,
    )
