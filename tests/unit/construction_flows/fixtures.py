from __future__ import annotations

import hashlib

from branespace.kernel.domain.construction_flows.plans import (
    ConstructionGateBinding,
    ConstructionInitiatorBinding,
    ConstructionOperatorRuntimeIdentity,
    ConstructionPlanRequest,
    ConstructionPortBinding,
    ConstructionSinkBinding,
    ConstructionSourceBinding,
    ConstructionStageSelection,
    SealedConstructionPlan,
)
from branespace.kernel.domain.construction_flows.primitives import (
    ConstructionAdapterIdentity,
    ConstructionAuthorityBinding,
    ConstructionContractIdentity,
    ConstructionHandlerShape,
    ConstructionInitiatorKind,
    ConstructionOperationId,
    ConstructionProfileIdentity,
    Sha256Digest,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.services.construction_flows.planning import ConstructionPlanPolicy


def digest(label: str) -> Sha256Digest:
    return Sha256Digest("sha256:" + hashlib.sha256(label.encode()).hexdigest())


def contract(contract_id: str) -> ConstructionContractIdentity:
    return ConstructionContractIdentity(
        steward_id="org.example.contracts",
        contract_id=contract_id,
        contract_digest=digest(contract_id),
    )


PORT = contract("org.example.flow.public_text.before_disclosure.v17")
SUBJECT = contract("org.example.subject.immutable_public_text.v9")
TRANSFORM = contract("org.example.transform.endomorphic_subject.v3")
SINK = contract("org.example.sink.public_disclosure.v2")
SOURCE = contract("org.example.source.agent_response.v4")
GATE = contract("org.example.gate.public_disclosure.v5")
OPERATOR = contract("org.example.operator.remove_links.v11")
AUTHORITY = contract("org.example.authority.construction_host.v6")


def authority(label: str) -> ConstructionAuthorityBinding:
    return ConstructionAuthorityBinding(
        authority_contract=AUTHORITY,
        scope_commitment=digest(f"authority:{label}"),
    )


def make_request(
    *,
    stage_count: int = 2,
    source_supports_port: bool = True,
) -> ConstructionPlanRequest:
    stages = tuple(make_stage(ordinal) for ordinal in range(1, stage_count + 1))
    return ConstructionPlanRequest(
        operation_id=ConstructionOperationId("operation:test-001"),
        initiator=ConstructionInitiatorBinding(
            kind=ConstructionInitiatorKind.HOST,
            initiator_id="branespace.host.test",
            initiator_revision=digest("initiator-revision"),
            authority=authority("initiator"),
        ),
        profile=ConstructionProfileIdentity(
            profile_id="org.example.profile.safe_disclosure.v8",
            profile_revision=digest("profile-revision"),
        ),
        profile_port_contract=PORT,
        source=ConstructionSourceBinding(
            adapter=ConstructionAdapterIdentity(
                adapter_id="org.example.adapter.agent_response.v4",
                adapter_revision=digest("source-adapter"),
            ),
            source_contract=SOURCE,
            subject_contract=SUBJECT,
            supported_port_contracts=(PORT,) if source_supports_port else (),
            authority=authority("source"),
        ),
        port=ConstructionPortBinding(
            port_contract=PORT,
            subject_contract=SUBJECT,
            transform_protocol=TRANSFORM,
            sink_contract=SINK,
        ),
        stages=stages,
        gate=ConstructionGateBinding(
            adapter=ConstructionAdapterIdentity(
                adapter_id="org.example.adapter.disclosure_gate.v3",
                adapter_revision=digest("gate-adapter"),
            ),
            gate_contract=GATE,
            subject_contract=SUBJECT,
            authority=authority("gate"),
        ),
        sink=ConstructionSinkBinding(
            adapter=ConstructionAdapterIdentity(
                adapter_id="org.example.adapter.cli_sink.v2",
                adapter_revision=digest("sink-adapter"),
            ),
            sink_contract=SINK,
            subject_contract=SUBJECT,
            destination_scope_commitment=digest("destination:cli:test"),
            authority=authority("sink"),
        ),
    )


def make_stage(ordinal: int) -> ConstructionStageSelection:
    return ConstructionStageSelection(
        ordinal=ordinal,
        stage_id=f"stage-{ordinal}",
        operator=ConstructionOperatorRuntimeIdentity(
            provider_id=f"org.example.provider.operator_{ordinal}",
            provider_plugin_id=f"org.example.plugin.operator_{ordinal}",
            capability_name="org.example.capability.transform_subject",
            risk_class=RiskClass.LOW,
            activated_manifest_digest=digest(f"manifest:{ordinal}"),
            runtime_artifact_revision=digest(f"runtime:{ordinal}"),
            operator_contract=OPERATOR,
            transform_protocol=TRANSFORM,
            input_subject_contract=SUBJECT,
            output_subject_contract=SUBJECT,
            handler_shape=ConstructionHandlerShape.IMMUTABLE_SUBJECT_TRANSFORM_V1,
        ),
        configuration_commitment=digest(f"configuration:{ordinal}"),
        reveal_authority=authority(f"stage:{ordinal}"),
    )


def make_plan(
    *,
    stage_count: int = 2,
    source_supports_port: bool = True,
) -> SealedConstructionPlan:
    preparation = ConstructionPlanPolicy.prepare(
        make_request(
            stage_count=stage_count,
            source_supports_port=source_supports_port,
        )
    )
    if preparation.plan is None:
        raise AssertionError(f"fixture plan was blocked: {preparation.reason.value}")
    return preparation.plan
