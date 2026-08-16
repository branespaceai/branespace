"""Exact selected-v2 response-construction operator sealing."""

from __future__ import annotations

from branespace.app.services.agent_runs.sequential.response_construction_preflight import (
    _SequentialResponseConstructionPreflightEvidence,
)
from branespace.app.services.agent_runs.sequential.response_construction_source import (
    _EmptyConfigurationContract,
    _SequentialPublicTextSubjectCodec,
)
from branespace.app.services.construction_flows.contracts import (
    _ConstructionHostAuthority,
    _ConstructionOperatorConfiguration,
)
from branespace.app.services.construction_flows.operator_bindings import (
    _BoundConstructionOperator,
    _seal_construction_operator_binding,
)
from branespace.kernel.domain.construction_flows.plans import SealedConstructionPlan


def _seal_response_construction_operators(
    *,
    plan: SealedConstructionPlan,
    preflight: _SequentialResponseConstructionPreflightEvidence,
    codec: _SequentialPublicTextSubjectCodec,
    authority: _ConstructionHostAuthority,
) -> tuple[_BoundConstructionOperator, ...]:
    from .response_construction_operation import _VALIDATION_BUDGET

    sealed: list[_BoundConstructionOperator] = []
    configuration_contract = _EmptyConfigurationContract()
    for stage, evidence in zip(plan.stages, preflight.operators, strict=True):
        configuration = _ConstructionOperatorConfiguration(
            payload={},
            commitment=stage.selection.configuration_commitment,
            committer=configuration_contract,
            validator=configuration_contract,
            validation_budget=_VALIDATION_BUDGET,
        )
        binding = _seal_construction_operator_binding(
            plan=plan,
            stage=stage,
            source_records=evidence._source_records,
            runtime_fence=preflight._runtime_fence,
            configuration=configuration,
            codec=codec,
            authority=authority,
            validation_budget=_VALIDATION_BUDGET,
        )
        if (
            binding.package != preflight._package
            or binding._source_records != evidence._source_records
            or binding.provider is not evidence._provider
            or binding.activation is not evidence._activation
            or binding.sidecar is not evidence._sidecar
            or binding.handler is not evidence._handler
            or binding._handler_callable is not evidence._handler_callable
        ):
            raise ValueError
        sealed.append(binding)
    return tuple(sealed)


__all__: tuple[str, ...] = ()
