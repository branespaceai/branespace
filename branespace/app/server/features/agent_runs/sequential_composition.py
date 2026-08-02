from __future__ import annotations

import asyncio
from collections.abc import Iterable
from pathlib import Path

from branespace.app.services.agent_runs.sequential.composition_option_values import (
    SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON,
    SequentialRunCompositionOptions,
    SequentialRunCompositionOptionsResult,
    SequentialRunCompositionOptionsState,
)
from branespace.app.services.agent_runs.sequential.composition_options import (
    query_sequential_run_composition_options,
)
from branespace.app.services.plugin_runtime import MountedPluginRuntime
from branespace.surfaces.http.features.agent_runs.sequential_contracts import (
    SequentialRunCompositionOptionsProjection,
    SequentialRunComputerOptionProjection,
    SequentialRunMemoryBoundOptionProjection,
    SequentialRunModelOptionProjection,
)


class AppSequentialAgentRunsHttpEndpoint:
    """Server-generation owner for the ADR-123 sequential HTTP surface."""

    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[str | Path],
        mounted_runtime: MountedPluginRuntime,
        authority_scope: str,
    ) -> None:
        self._app_home = app_home
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._mounted_runtime = mounted_runtime
        self._authority_scope = authority_scope

    async def composition_options(
        self,
        *,
        authority_scope: str,
        agent_provider_id: str,
        memory_scope_candidates: tuple[tuple[str, str, str], ...],
    ) -> SequentialRunCompositionOptionsProjection | None:
        # The first public HTTP grammar has no Memory-scope candidate encoding.
        # Bound Memory remains available through explicit challenge preparation,
        # while this alpha projection deliberately advertises only disabled mode.
        if authority_scope != self._authority_scope or memory_scope_candidates != ():
            return None
        result = await asyncio.to_thread(
            query_sequential_run_composition_options,
            home=self._app_home,
            plugin_source_roots=self._plugin_source_roots,
            mounted_runtime=self._mounted_runtime,
            agent_provider_id=agent_provider_id,
            memory_scope_candidates=(),
        )
        return sequential_run_composition_options_projection_from_result(result)


def sequential_run_composition_options_projection_from_result(
    result: SequentialRunCompositionOptionsResult,
) -> SequentialRunCompositionOptionsProjection | None:
    if (
        type(result) is not SequentialRunCompositionOptionsResult
        or type(result.state) is not SequentialRunCompositionOptionsState
    ):
        raise TypeError("sequential agent Run composition options are unavailable.")
    if result.state is SequentialRunCompositionOptionsState.UNAVAILABLE:
        if (
            result.reason != SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON
            or result.options is not None
        ):
            raise TypeError("sequential agent Run composition options are unavailable.")
        return None
    if (
        result.state is not SequentialRunCompositionOptionsState.READY
        or result.reason is not None
        or type(result.options) is not SequentialRunCompositionOptions
    ):
        raise TypeError("sequential agent Run composition options are unavailable.")

    options = result.options
    try:
        exact_options = SequentialRunCompositionOptions(
            schema_id=object.__getattribute__(options, "schema_id"),
            schema_version=object.__getattribute__(options, "schema_version"),
            execution_profile=object.__getattribute__(options, "execution_profile"),
            host_generation_id=object.__getattribute__(options, "host_generation_id"),
            agent_provider_id=object.__getattribute__(options, "agent_provider_id"),
            model_options=object.__getattribute__(options, "model_options"),
            memory_disabled_available=object.__getattribute__(
                options,
                "memory_disabled_available",
            ),
            memory_bound_options=object.__getattribute__(options, "memory_bound_options"),
            computer_options=object.__getattribute__(options, "computer_options"),
        )
    except Exception:
        raise TypeError("sequential agent Run composition options are unavailable.") from None
    if exact_options != options:
        raise TypeError("sequential agent Run composition options are unavailable.")
    options = exact_options

    return SequentialRunCompositionOptionsProjection(
        execution_profile=options.execution_profile,
        host_generation_id=options.host_generation_id,
        agent_provider_id=options.agent_provider_id,
        model_options=tuple(
            SequentialRunModelOptionProjection(
                model_provider_id=item.model_provider_id,
                model_id=item.model_id,
                model_provider_class=item.model_provider_class,
                model_data_egress_class=item.model_data_egress_class,
            )
            for item in options.model_options
        ),
        memory_disabled_available=options.memory_disabled_available,
        memory_bound_options=tuple(
            SequentialRunMemoryBoundOptionProjection(
                memory_recall_provider_id=item.memory_recall_provider_id,
                memory_observe_provider_id=item.memory_observe_provider_id,
                memory_plugin_id=item.memory_plugin_id,
                memory_scope_id=item.memory_scope_id,
            )
            for item in options.memory_bound_options
        ),
        computer_options=tuple(
            SequentialRunComputerOptionProjection(
                resource_reference=item.resource_reference,
                descriptor=item.descriptor,
            )
            for item in options.computer_options
        ),
    )


__all__ = (
    "AppSequentialAgentRunsHttpEndpoint",
    "sequential_run_composition_options_projection_from_result",
)
