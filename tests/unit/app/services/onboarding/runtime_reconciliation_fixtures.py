"""Managed profile, runtime, and dependency fixtures for onboarding reconciliation."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.runtime.computer.platforms import resolve_local_computer_platform
from branespace.app.services.extensions.runtime.computer.computer_mount_state import (
    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON,
    MountedComputerResourcesUnavailable,
)
from branespace.app.services.onboarding.standard_sequential_preset_identity import (
    standard_sequential_preset_id,
)

MODULE = "branespace.app.services.onboarding.runtime_reconciliation"
_CURRENT = object()


def _inference() -> SimpleNamespace:
    return SimpleNamespace(
        preset_id=f"preset_{'d' * 32}",
        model_provider_id="ai.branespace.provider.openai.default",
        model_provider_plugin_id="ai.branespace.provider.openai",
        model_id="gpt-5.6-terra",
        revision=f"rev_{'d' * 32}",
    )


def _embedding() -> SimpleNamespace:
    return SimpleNamespace(
        preset_id=f"embedding_{'a' * 32}",
        embedding_provider_id="ai.branespace.provider.openai.default",
        embedding_provider_plugin_id="ai.branespace.provider.openai",
        embedding_model_id="text-embedding-3-small",
        revision=f"rev_{'a' * 32}",
        status="active",
    )


def _sequential(
    *,
    computer_resource_reference: str,
    computer_selection_id: str = "sha256:" + "a" * 64,
    display_name: str = "Agent — gpt-5.6-terra",
    preset_id: str | None = None,
    revision: str = f"rev_{'b' * 32}",
    family: str = "agent.run.composition_preset.sequential_trusted_host.v5",
    image_generation_provider_id: str | None = None,
    image_generation_provider_plugin_id: str | None = None,
    image_generation_model_id: str | None = None,
    web_search_provider_id: str | None = None,
    web_search_provider_plugin_id: str | None = None,
    web_search_model_id: str | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        preset_id=preset_id or standard_sequential_preset_id(_inference().preset_id),
        display_name=display_name,
        agent_provider_id="ai.branespace.core.agentic_engine.agent_run.sequential_trusted_host",
        agent_provider_plugin_id="ai.branespace.core.agentic_engine",
        model_provider_id="ai.branespace.provider.openai.default",
        model_provider_plugin_id="ai.branespace.provider.openai",
        model_id="gpt-5.6-terra",
        compaction_provider_id=None,
        compaction_provider_plugin_id=None,
        memory_mode="bound",
        memory_plugin_id="ai.branespace.memory.local_vector",
        memory_recall_provider_id="ai.branespace.memory.local_vector.recall",
        memory_observe_provider_id="ai.branespace.memory.local_vector.observe",
        memory_scope_id="default",
        computer_resource_reference=computer_resource_reference,
        computer_selection_id=computer_selection_id,
        family=family,
        image_generation_provider_id=image_generation_provider_id,
        image_generation_provider_plugin_id=image_generation_provider_plugin_id,
        image_generation_model_id=image_generation_model_id,
        web_search_provider_id=web_search_provider_id,
        web_search_provider_plugin_id=web_search_provider_plugin_id,
        web_search_model_id=web_search_model_id,
        revision=revision,
        status="active",
    )


def _default(preset: SimpleNamespace) -> SimpleNamespace:
    return SimpleNamespace(preset_id=preset.preset_id, preset_revision=preset.revision)


def _runtime(*, resource_reference: str) -> SimpleNamespace:
    local_platform = resolve_local_computer_platform()
    provider = SimpleNamespace(
        provider_id=local_platform.provider_id,
        provider_plugin_id=local_platform.plugin_id,
    )
    registry = SimpleNamespace(
        descriptors_for=lambda capability_name: (
            (provider,) if capability_name == "computer.execute" else ()
        )
    )
    return SimpleNamespace(
        loading_result=SimpleNamespace(active_capabilities=registry),
        computer_resources=SimpleNamespace(
            resource_reference=resource_reference,
            resolve_current_resource_reference_for_selection=(lambda **_kwargs: resource_reference),
        ),
    )


def _raise_mounted_unavailable() -> None:
    raise MountedComputerResourcesUnavailable(MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON)


def _empty_tool_selections() -> dict[str, str | None]:
    return {
        "image_generation_provider_id": None,
        "image_generation_provider_plugin_id": None,
        "image_generation_model_id": None,
        "web_search_provider_id": None,
        "web_search_provider_plugin_id": None,
        "web_search_model_id": None,
    }


def _memory_settings() -> dict[str, object]:
    return {
        "retention_target": {
            "provider_id": "ai.branespace.provider.openai.default",
            "model_id": "gpt-5.6-terra",
        },
        "embedding_target": {
            "provider_id": "ai.branespace.provider.openai.default",
            "model_id": "text-embedding-3-small",
        },
    }


def _memory_snapshot(*, settings: dict[str, object]) -> SimpleNamespace:
    return SimpleNamespace(revision=f"settings_{'a' * 32}", settings=settings)


@contextmanager
def _managed_reconciliation_dependencies(
    *,
    inference: SimpleNamespace | None = None,
    sequential: SimpleNamespace | None = None,
    currentness: object = _CURRENT,
    embedding: SimpleNamespace | None = None,
    inference_default: SimpleNamespace | None = None,
    sequential_default: SimpleNamespace | None = None,
    embedding_default: SimpleNamespace | None = None,
    get_sequential_side_effect: object = None,
    tool_selections: dict[str, str | None] | None = None,
    resource_reference: str | None = None,
    inspect_side_effect: Exception | None = None,
    replace_settings_side_effect: Exception | None = None,
) -> Iterator[SimpleNamespace]:
    selected_inference = inference or _inference()
    selected_sequential = sequential or _sequential(computer_resource_reference=_uuid("2"))
    selected_embedding = embedding or _embedding()
    resolved_currentness = (
        SimpleNamespace(state="current", snapshot=_memory_snapshot(settings=_memory_settings()))
        if currentness is _CURRENT
        else currentness
    )
    runtime = _runtime(
        resource_reference=resource_reference or selected_sequential.computer_resource_reference
    )
    with (
        patch(
            f"{MODULE}.list_agent_run_composition_presets",
            return_value=SimpleNamespace(default=inference_default or _default(selected_inference)),
        ),
        patch(
            f"{MODULE}.list_sequential_agent_run_composition_presets",
            return_value=SimpleNamespace(
                default=sequential_default or _default(selected_sequential)
            ),
        ),
        patch(f"{MODULE}.get_agent_run_composition_preset", return_value=selected_inference),
        patch(
            f"{MODULE}.get_sequential_agent_run_composition_preset",
            return_value=selected_sequential,
            side_effect=get_sequential_side_effect,
        ) as get_sequential,
        patch(
            f"{MODULE}.resolve_standard_agent_tool_selections",
            return_value=tool_selections or _empty_tool_selections(),
        ) as resolve_tools,
        patch(f"{MODULE}.durable_quarantined_computer_resource_lock_ids", return_value=()),
        patch(
            f"{MODULE}.list_model_embedding_target_presets",
            return_value=SimpleNamespace(default=embedding_default or _default(selected_embedding)),
        ),
        patch(f"{MODULE}.get_model_embedding_target_preset", return_value=selected_embedding),
        patch(
            f"{MODULE}.inspect_standard_memory_settings_currentness",
            return_value=resolved_currentness,
            side_effect=inspect_side_effect,
        ) as inspect_currentness,
        patch(
            f"{MODULE}.replace_plugin_settings",
            return_value=SimpleNamespace(revision=f"settings_{'b' * 32}"),
            side_effect=replace_settings_side_effect,
        ) as replace_settings,
        patch(
            f"{MODULE}.replace_sequential_agent_run_composition_preset_family_v5"
        ) as replace_family,
        patch(f"{MODULE}.replace_sequential_agent_run_composition_preset_v5") as replace_preset,
    ):
        yield SimpleNamespace(
            runtime=runtime,
            get_sequential=get_sequential,
            resolve_tools=resolve_tools,
            inspect_currentness=inspect_currentness,
            replace_settings=replace_settings,
            replace_family=replace_family,
            replace_preset=replace_preset,
        )


def _uuid(character: str) -> str:
    return f"{character * 8}-{character * 4}-4{character * 3}-8{character * 3}-{character * 12}"
