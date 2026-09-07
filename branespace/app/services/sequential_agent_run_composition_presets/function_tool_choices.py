"""Momentary, non-authorizing choices for the opt-in function-tool editor.

Only declared model-contract compatibility and exact mounted worker facets are
offered. This query neither selects a provider nor prepares a Run. Profile save
and Run admission independently revalidate their respective boundaries.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from branespace.app.services.agent_runs.sequential.composition_options import (
    _agent_witness,
    _computer_options,
)
from branespace.app.services.agent_tools.function_tool_preparation import (
    _current_contributions,
    resolve_model_tool_contract_compatibility,
)
from branespace.app.services.models.provider_options import resolve_model_provider_option
from branespace.app.services.plugin_runtime import (
    MountedPluginRuntime,
    load_plugin_runtime_providers,
)


@dataclass(frozen=True, slots=True)
class FunctionToolAgentChoice:
    provider_id: str
    provider_plugin_id: str


@dataclass(frozen=True, slots=True)
class FunctionToolModelChoice:
    provider_id: str
    provider_plugin_id: str
    model_id: str
    provider_class: str
    data_egress_class: str


@dataclass(frozen=True, slots=True)
class FunctionToolComputerChoice:
    resource_reference: str
    computer_selection_id: str
    display_label: str
    target_kind: str
    trust_class: str
    containment: str


@dataclass(frozen=True, slots=True)
class FunctionToolCompositionChoices:
    execution_profile: str
    host_generation_id: str
    agent_options: tuple[FunctionToolAgentChoice, ...]
    model_options: tuple[FunctionToolModelChoice, ...]
    computer_options: tuple[FunctionToolComputerChoice, ...]


def query_function_tool_composition_choices(
    *,
    home: Path,
    roots: tuple[Path, ...],
    mounted: MountedPluginRuntime,
    execution_profile: str,
    model_contract_id: str,
) -> FunctionToolCompositionChoices:
    with mounted.open_operation_scope() as scope:
        return scope._run_while_active(
            lambda: _capture(home, roots, mounted, execution_profile, model_contract_id)
        )


def _capture(home, roots, mounted, profile, contract):
    runtime = mounted.loading_result_for_host(app_home=home, source_roots=roots)
    if runtime is None:
        raise ValueError("function_tool_choices_unavailable")
    fresh = load_plugin_runtime_providers(home=home, plugin_source_roots=roots)
    # Validate both complete admissions even when neither has any tool facets.
    _current_contributions(runtime)
    _current_contributions(fresh)
    providers = runtime.active_capabilities.descriptors_for("agent.run")
    if len(providers) > 256:
        raise ValueError("function_tool_choices_unavailable")
    agents = []
    for provider in sorted(providers, key=lambda item: item.provider_id):
        try:
            witnesses = [
                _agent_witness(
                    app_home=home,
                    source_roots=roots,
                    runtime=observed,
                    agent_provider_id=provider.provider_id,
                    execution_profile=profile,
                )
                for observed in (runtime, fresh)
            ]
            if _agent_identity(witnesses[0]) != _agent_identity(witnesses[1]):
                continue
        except Exception:
            continue
        agents.append(FunctionToolAgentChoice(provider.provider_id, provider.provider_plugin_id))
    candidates = set()
    for owner in _current_contributions(runtime):
        for compatibility in owner.model_compatibilities:
            value = compatibility.payload
            if value["contract_id"] == contract:
                candidates.add((value["provider_id"], value["model_id"]))
                if len(candidates) > 256:
                    raise ValueError("function_tool_choices_unavailable")
    models = []
    for provider_id, model_id in sorted(candidates):
        try:
            pairs = [
                resolve_model_tool_contract_compatibility(
                    observed, provider_id=provider_id, model_id=model_id, contract_id=contract
                )
                for observed in (runtime, fresh)
            ]
            if _model_identity(pairs[0]) != _model_identity(pairs[1]):
                continue
            option = resolve_model_provider_option(
                home=home,
                plugin_source_roots=roots,
                runtime_snapshot=fresh,
                provider_id=provider_id,
                model_id=model_id,
            )
            if option.provider_plugin_id != pairs[0][0].plugin_id:
                continue
        except Exception:
            continue
        models.append(
            FunctionToolModelChoice(
                provider_id,
                option.provider_plugin_id,
                model_id,
                option.provider_class,
                option.data_egress_class,
            )
        )
    generation, computers = _computer_options(app_home=home, mounted_runtime=mounted)
    if mounted.loading_result_for_host(app_home=home, source_roots=roots) is not runtime:
        raise ValueError("function_tool_choices_unavailable")
    return FunctionToolCompositionChoices(
        profile,
        generation,
        tuple(agents),
        tuple(models),
        tuple(
            FunctionToolComputerChoice(
                item.resource_reference,
                item.computer_selection_id.value,
                item.descriptor.display_label,
                item.descriptor.target_kind,
                item.descriptor.trust_class,
                item.descriptor.containment,
            )
            for item in computers
        ),
    )


def _agent_identity(witness):
    return (
        witness.provider_snapshot,
        witness.activation_snapshot,
        witness.runtime_requirement_snapshot.digest,
    )


def _model_identity(pair):
    owner, compatibility = pair
    return (
        owner.plugin_id,
        owner.activated_manifest_digest,
        owner.runtime_artifact_revision,
        compatibility.digest,
    )
