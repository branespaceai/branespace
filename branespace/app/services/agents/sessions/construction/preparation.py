"""Resolve selected public-text operators and seal one ordinary conversation plan."""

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
from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    AGENT_RUN_SEQUENTIAL_PUBLIC_TEXT_SUBJECT_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_ID,
    agent_run_sequential_response_construction_contract_identity,
)
from branespace.kernel.domain.agents.sessions import response_construction as contract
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
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.services.construction_flows.planning import ConstructionPlanPolicy


@dataclass(frozen=True, slots=True, repr=False)
class PreparedConversationConstruction:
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
            raise ValueError("conversation_construction_unavailable")

    def __copy__(self):
        raise TypeError("conversation_construction_custody_is_private")

    def __deepcopy__(self, memo):
        raise TypeError("conversation_construction_custody_is_private")

    def __reduce_ex__(self, protocol):
        raise TypeError("conversation_construction_custody_is_private")


def prepare_conversation_construction(*, home, source_roots, mounted_runtime, selection):
    selected = contract.construction_selection(selection)
    preflight = _resolve_sequential_response_construction_preflight(
        selection=selected,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        source_records=discover_source_plugins(source_roots).records,
        mounted_runtime=mounted_runtime,
        runtime_snapshot=mounted_runtime.loading_result,
        app_home=home,
        source_roots=source_roots,
    )
    prepared = PreparedConversationConstruction(
        selected,
        contract.construction_display(
            selection=selected.payload,
            stages=[stage.payload for stage in preflight.operator_runtime_identities],
        ),
        preflight,
    )
    prepared.require_current()
    return prepared


def seal_conversation_construction(*, prepared, review, invocation_id):
    prepared.require_current()
    authority = contract.construction_authority_binding(review)
    if review["construction_display"] != prepared.display:
        raise ValueError("conversation_construction_unavailable")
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
            operation_id=ConstructionOperationId("conversation-response:" + invocation_id),
            initiator=contract.construction_host_initiator_binding(review),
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
                destination_scope_commitment=authority.scope_commitment,
                authority=authority,
            ),
        )
    )
    if result.plan is None:
        raise ValueError("conversation_construction_unavailable")
    ConstructionPlanPolicy.require_ready(result.plan)
    return result.plan
