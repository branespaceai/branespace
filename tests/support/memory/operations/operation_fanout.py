from __future__ import annotations

import ast
import asyncio
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    mount_plugin_runtime,
)
from branespace.app.services.extensions.runtime.loading.lifetime import runtime_result_handoff
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _MemoryObservePrebindingPlan,
    _MemoryObservePrebindingSelection,
    _MemoryRecallPrebindingPlan,
    _MemoryRecallPrebindingSelection,
)
from branespace.app.services.memory.operation_contracts.dtos import (
    MemoryLimitsProfile,
    MemoryPolicyProfile,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    MemoryObserveParticipantSelection,
    MemoryRecallParticipantSelection,
    PreparedMemoryObservePlan,
    PreparedMemoryRecallPlan,
)
from branespace.app.services.memory.operation_invocations import (
    fanout_execution,
    fanout_types,
    fanout_validation,
    observe_context,
    observe_context_values,
    observe_execution,
    observe_outcomes,
    recall_context,
    recall_execution,
    recall_outcomes,
)
from tests.support.memory.operations import operation_plans as plan_fixtures

_PERSISTENCE_ADMITTED_POLICY_ID = "agent.memory_policy.persistence_admitted.v1"
_BOUNDED_LIMITS_ID = "agent.memory_limits.bounded.v1"
_FANOUT_INVOCATION_MODULES = (fanout_types, fanout_execution, fanout_validation)
_PRIVATE_INVOCATION_MODULES = (
    *_FANOUT_INVOCATION_MODULES,
    observe_context_values,
    observe_context,
    observe_execution,
    observe_outcomes,
    recall_context,
    recall_execution,
    recall_outcomes,
)


@dataclass(frozen=True, slots=True)
class _InvocationModuleEvidence:
    module: ModuleType
    source: str
    tree: ast.Module


def _private_invocation_module_evidence() -> tuple[_InvocationModuleEvidence, ...]:
    evidence = []
    for module in _PRIVATE_INVOCATION_MODULES:
        source = Path(module.__file__).read_text(encoding="utf-8")
        evidence.append(
            _InvocationModuleEvidence(
                module=module,
                source=source,
                tree=ast.parse(source),
            )
        )
    return tuple(evidence)


def _private_invocation_package_source() -> str:
    return Path(fanout_execution.__file__).with_name("__init__.py").read_text(encoding="utf-8")


def _public_top_level_definition_names(tree: ast.Module) -> tuple[str, ...]:
    return tuple(
        node.name
        for node in tree.body
        if isinstance(node, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef)
        and not node.name.startswith("_")
    )


def _imported_module_names(
    evidence: tuple[_InvocationModuleEvidence, ...],
) -> tuple[str, ...]:
    return tuple(
        node.module
        for item in evidence
        for node in ast.walk(item.tree)
        if isinstance(node, ast.ImportFrom) and node.module is not None
    )


def _called_names(
    evidence: tuple[_InvocationModuleEvidence, ...],
    *,
    modules: tuple[ModuleType, ...] = _PRIVATE_INVOCATION_MODULES,
) -> tuple[str, ...]:
    return tuple(
        node.func.id
        if isinstance(node.func, ast.Name)
        else node.func.attr
        if isinstance(node.func, ast.Attribute)
        else ""
        for item in evidence
        if item.module in modules
        for node in ast.walk(item.tree)
        if isinstance(node, ast.Call)
    )


def _direct_handler_calls(
    evidence: tuple[_InvocationModuleEvidence, ...],
    *,
    modules: tuple[ModuleType, ...],
) -> tuple[ast.Call, ...]:
    return tuple(
        node
        for item in evidence
        if item.module in modules
        for node in ast.walk(item.tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "handler"
    )


@dataclass(frozen=True, slots=True)
class _Fixture:
    plan_fixture: plan_fixtures._Fixture
    mounted_runtime: MountedPluginRuntime

    @property
    def app_home(self) -> Path:
        return self.plan_fixture.app_home

    @property
    def source_root(self) -> Path:
        return self.plan_fixture.source_root


@contextmanager
def _fanout_fixture():
    with tempfile.TemporaryDirectory() as tmpdir:
        plan = plan_fixtures._build_fixture(Path(tmpdir))
        with runtime_result_handoff(plan.runtime, owned=True):
            mounted = mount_plugin_runtime(
                home=plan.app_home,
                loading_result=plan.runtime,
                source_roots=(plan.source_root,),
            )
        try:
            yield _Fixture(plan_fixture=plan, mounted_runtime=mounted)
        finally:
            asyncio.run(mounted.stop())


def _observe_selection(
    fixture: _Fixture,
    *,
    provider_number: int,
    ordinal: int,
    required: bool = True,
) -> MemoryObserveParticipantSelection:
    return plan_fixtures._observe_selection(
        fixture.plan_fixture,
        provider_number=provider_number,
        ordinal=ordinal,
        required=required,
    )


def _recall_selection(
    fixture: _Fixture,
    *,
    provider_number: int,
    ordinal: int,
    required: bool = True,
) -> MemoryRecallParticipantSelection:
    return plan_fixtures._recall_selection(
        fixture.plan_fixture,
        provider_number=provider_number,
        ordinal=ordinal,
        required=required,
    )


def _observe_plan(
    fixture: _Fixture,
    *selections: MemoryObserveParticipantSelection,
) -> PreparedMemoryObservePlan:
    return plan_fixtures._prepare_observe_plan(fixture.plan_fixture, tuple(selections))


def _recall_plan(
    fixture: _Fixture,
    *selections: MemoryRecallParticipantSelection,
) -> PreparedMemoryRecallPlan:
    return plan_fixtures._prepare_recall_plan(fixture.plan_fixture, tuple(selections))


def _recall_prebinding_plan(
    fixture: _Fixture,
    *,
    provider_numbers: tuple[int, ...],
) -> _MemoryRecallPrebindingPlan:
    selections = tuple(
        plan_fixtures._recall_selection(
            fixture.plan_fixture,
            provider_number=provider_number,
            ordinal=index,
        )
        for index, provider_number in enumerate(provider_numbers)
    )
    return _MemoryRecallPrebindingPlan(
        caller_plugin_id=plan_fixtures.CALLER_PLUGIN_ID,
        selections=tuple(
            _MemoryRecallPrebindingSelection(
                provider_id=selection.provider_id,
                participant_ordinal=selection.participant_ordinal,
                participant_required=selection.participant_required,
                memory_scope=selection.memory_scope,
                recipient=selection.recipient,
                downstream_flow=selection.downstream_flow,
                policy=MemoryPolicyProfile(_PERSISTENCE_ADMITTED_POLICY_ID),
                limits=MemoryLimitsProfile(_BOUNDED_LIMITS_ID),
                dependency_id=selection.dependency.dependency_id,
            )
            for selection in selections
        ),
    )


def _observe_prebinding_plan(
    fixture: _Fixture,
    *,
    provider_numbers: tuple[int, ...],
    policy_id: str = _PERSISTENCE_ADMITTED_POLICY_ID,
) -> _MemoryObservePrebindingPlan:
    selections = tuple(
        plan_fixtures._observe_selection(
            fixture.plan_fixture,
            provider_number=provider_number,
            ordinal=index,
        )
        for index, provider_number in enumerate(provider_numbers)
    )
    return _MemoryObservePrebindingPlan(
        caller_plugin_id=plan_fixtures.CALLER_PLUGIN_ID,
        selections=tuple(
            _MemoryObservePrebindingSelection(
                provider_id=selection.provider_id,
                participant_ordinal=selection.participant_ordinal,
                participant_required=selection.participant_required,
                memory_scope=selection.memory_scope,
                recipient=selection.recipient,
                downstream_flow=selection.downstream_flow,
                policy=MemoryPolicyProfile(policy_id),
                limits=MemoryLimitsProfile(_BOUNDED_LIMITS_ID),
                dependency_id=selection.dependency.dependency_id,
                retention_inference=selection.dependency.retention_inference,
            )
            for selection in selections
        ),
    )
