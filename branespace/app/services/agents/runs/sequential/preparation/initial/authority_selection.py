"""Exact current role preflight for tool-capable sequential authority."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from branespace.app.services.agents.runs.sequential.callbacks.native.preparation import (
    PreparedSequentialNativeTool,
    prepare_sequential_native_tool,
)
from branespace.app.services.agents.runs.sequential.execution.host.custody import (
    _sequential_exact_host_loading_result,
)
from branespace.app.services.agents.runs.sequential.memory.preparation.child_authority import (
    PreparedSequentialMemoryChildAuthority,
    prepare_sequential_memory_child_authority,
)
from branespace.app.services.agents.runs.sequential.memory.preparation.outer_prebinding import (
    _resolve_sequential_outer_evidence,
)
from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.sequential.admission.sequential_authority_selection import (
    SEQUENTIAL_AGENT_RUN_AUTHORITY_SELECTION_SCHEMA_ID,
    SequentialAgentRunAuthoritySelection,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_inference_authority import (
    ModelInferenceAuthorityScope,
)
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    IMAGE_GENERATE_CAPABILITY_NAME,
)
from branespace.kernel.domain.tools.capabilities.web_search import WEB_SEARCH_CAPABILITY_NAME

from .preparation import (
    _exact_worker_facet,
)


class SequentialAgentRunAuthoritySelectionUnavailable(RuntimeError):
    """Raised when exact current v2 role evidence cannot be prepared."""


@dataclass(frozen=True, slots=True, repr=False)
class PreparedSequentialAgentRunAuthoritySelection:
    selection: SequentialAgentRunAuthoritySelection
    model_authority_scope: ModelInferenceAuthorityScope
    model_provider_risk_class: RiskClass
    model_provider_class: str
    model_data_egress_class: str
    model_connection_type_id: str | None
    memory: PreparedSequentialMemoryChildAuthority | None = field(repr=False)
    image_generation: PreparedSequentialNativeTool | None = field(repr=False)
    web_search: PreparedSequentialNativeTool | None = field(repr=False)

    @property
    def agent_provider_id(self) -> str:
        return self.selection.payload["agent_provider"]["provider_id"]

    @property
    def agent_provider_plugin_id(self) -> str:
        return self.selection.payload["agent_provider"]["provider_plugin_id"]

    @property
    def model_provider_id(self) -> str:
        return self.selection.payload["model_provider"]["provider_id"]

    @property
    def model_provider_plugin_id(self) -> str:
        return self.selection.payload["model_provider"]["provider_plugin_id"]

    @property
    def model_id(self) -> str:
        return self.selection.payload["model_provider"]["model_id"]

    @property
    def execution_profile(self) -> str:
        return self.selection.execution_profile

    @property
    def binding_digest(self) -> str:
        return self.selection.digest


def prepare_sequential_agent_run_authority_selection(
    *,
    home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    execution_profile: str,
    memory_selection: tuple[str, str, str, str] | None,
    image_generation_selection: tuple[str, str, str] | None,
    web_search_selection: tuple[str, str, str] | None,
) -> PreparedSequentialAgentRunAuthoritySelection:
    """Prepare one current content-free v2 authority binding; perform no grant."""

    try:
        app_home = resolve_home(home)
        roots = _canonical_source_roots(plugin_source_roots)
        if type(mounted_runtime) is not MountedPluginRuntime:
            raise ValueError
        runtime = _sequential_exact_host_loading_result(
            mounted_runtime=mounted_runtime,
            app_home=app_home,
            source_roots=roots,
        )
        if type(runtime) is not PluginRuntimeLoadingResult:
            raise ValueError
        worker_facet = _exact_worker_facet(
            runtime=runtime,
            agent_provider_id=agent_provider_id,
            execution_profile=execution_profile,
        )
        evidence = _resolve_sequential_outer_evidence(
            app_home=app_home,
            source_roots=roots,
            mounted_runtime=mounted_runtime,
            worker_facet=worker_facet,
            model_provider_id=model_provider_id,
            model_id=model_id,
        )
        memory = _prepare_optional_memory(
            selection=memory_selection,
            app_home=app_home,
            roots=roots,
            runtime=runtime,
        )
        image = _prepare_optional_tool(
            selection=image_generation_selection,
            capability_name=IMAGE_GENERATE_CAPABILITY_NAME,
            app_home=app_home,
            roots=roots,
            mounted_runtime=mounted_runtime,
        )
        web = _prepare_optional_tool(
            selection=web_search_selection,
            capability_name=WEB_SEARCH_CAPABILITY_NAME,
            app_home=app_home,
            roots=roots,
            mounted_runtime=mounted_runtime,
        )
        model = evidence.model
        authority = ModelInferenceAuthorityScope.from_parts(
            provider_id=model.provider_snapshot.provider_id,
            provider_plugin_id=model.provider_snapshot.provider_plugin_id,
            provider_class=model.authority_snapshot.provider_class,
            model_id=model.model_id,
            data_egress_class=model.authority_snapshot.data_egress_class,
            connection_type_id=model.authority_snapshot.connection_type_id,
        )
        selection = SequentialAgentRunAuthoritySelection(
            {
                "schema_id": SEQUENTIAL_AGENT_RUN_AUTHORITY_SELECTION_SCHEMA_ID,
                "schema_version": 1,
                "execution_profile": execution_profile,
                "agent_provider": {
                    "provider_id": evidence.agent.provider_snapshot.provider_id,
                    "provider_plugin_id": (evidence.agent.provider_snapshot.provider_plugin_id),
                },
                "model_provider": {
                    "provider_id": model.provider_snapshot.provider_id,
                    "provider_plugin_id": model.provider_snapshot.provider_plugin_id,
                    "model_id": model.model_id,
                },
                "model_authority_scope": {
                    "schema_id": authority.schema_id,
                    "scope": authority.payload,
                    "digest": authority.digest,
                },
                "image_generation_binding": (None if image is None else image.binding.payload),
                "web_search_binding": None if web is None else web.binding.payload,
            }
        )
        return PreparedSequentialAgentRunAuthoritySelection(
            selection=selection,
            model_authority_scope=authority,
            model_provider_risk_class=model.provider_snapshot.risk_class,
            model_provider_class=model.authority_snapshot.provider_class,
            model_data_egress_class=model.authority_snapshot.data_egress_class,
            model_connection_type_id=model.authority_snapshot.connection_type_id,
            memory=memory,
            image_generation=image,
            web_search=web,
        )
    except SequentialAgentRunAuthoritySelectionUnavailable:
        raise
    except Exception:
        raise SequentialAgentRunAuthoritySelectionUnavailable(
            "sequential Agent Run authority selection is unavailable."
        ) from None


def _prepare_optional_tool(
    *,
    selection: tuple[str, str, str] | None,
    capability_name: str,
    app_home: Path,
    roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
) -> PreparedSequentialNativeTool | None:
    if selection is None:
        return None
    if (
        type(selection) is not tuple
        or len(selection) != 3
        or any(type(value) is not str or not value or value != value.strip() for value in selection)
    ):
        raise ValueError
    prepared = prepare_sequential_native_tool(
        home=app_home,
        plugin_source_roots=roots,
        mounted_runtime=mounted_runtime,
        capability_name=capability_name,
        provider_id=selection[0],
        provider_plugin_id=selection[1],
        model_id=selection[2],
    )
    if prepared is None:
        raise ValueError
    binding = prepared.binding.payload
    if (
        binding["capability_name"] != capability_name
        or binding["provider_id"] != selection[0]
        or binding["provider_plugin_id"] != selection[1]
        or binding["model_id"] != selection[2]
    ):
        raise ValueError
    return prepared


def _prepare_optional_memory(
    *,
    selection: tuple[str, str, str, str] | None,
    app_home: Path,
    roots: tuple[Path, ...],
    runtime: PluginRuntimeLoadingResult,
) -> PreparedSequentialMemoryChildAuthority | None:
    if selection is None:
        return None
    if (
        type(selection) is not tuple
        or len(selection) != 4
        or any(type(value) is not str or not value or value != value.strip() for value in selection)
    ):
        raise ValueError
    return prepare_sequential_memory_child_authority(
        app_home=app_home,
        source_roots=roots,
        runtime_snapshot=runtime,
        memory_plugin_id=selection[0],
        memory_recall_provider_id=selection[1],
        memory_observe_provider_id=selection[2],
        memory_scope_id=selection[3],
    )


def _canonical_source_roots(value: tuple[Path, ...]) -> tuple[Path, ...]:
    if type(value) is not tuple or any(not isinstance(root, Path) for root in value):
        raise ValueError
    roots = tuple(root.expanduser().resolve() for root in value)
    if not roots or len(roots) != len(set(roots)) or any(not root.is_dir() for root in roots):
        raise ValueError
    return roots


__all__ = (
    "PreparedSequentialAgentRunAuthoritySelection",
    "SequentialAgentRunAuthoritySelectionUnavailable",
    "prepare_sequential_agent_run_authority_selection",
)
