"""Recognize an explicitly chosen ordinary chat profile from canonical onboarding facts."""

from __future__ import annotations

import json
from uuid import NAMESPACE_URL, uuid5

from branespace.app.runtime.computer import windows_host
from branespace.app.runtime.plugins.artifacts import (
    PluginRuntimeArtifactError,
    verify_plugin_runtime_artifact_stage,
)
from branespace.app.services.extensions.runtime.loading.dtos import PluginRuntimeLoadState
from branespace.app.services.onboarding.command_errors import OnboardingCommandError
from branespace.app.services.onboarding.provider_catalog import (
    AGENT_PLUGIN_ID,
    AGENT_PROVIDER_ID,
    COMPACTION_PLUGIN_ID,
    COMPACTION_PROVIDER_ID,
    COMPACTION_STEWARD_PLUGIN_ID,
    COMPUTER_RESOURCES_STEWARD_PLUGIN_ID,
    onboarding_providers,
)
from branespace.kernel.domain.agents.presets.composition_presets import (
    AgentRunCompositionPresetDocument,
)

WINDOWS_COMPUTER = "ai.branespace.provider.computer.local_windows"
CHAT_CONVERSATIONS = "ai.branespace.core.conversations"
CHAT_RUNTIME = (COMPACTION_PLUGIN_ID, AGENT_PLUGIN_ID)
CHAT_SOURCES = (
    "ai.branespace.core.models",
    "ai.branespace.core.agent_runtime",
    COMPACTION_STEWARD_PLUGIN_ID,
    COMPUTER_RESOURCES_STEWARD_PLUGIN_ID,
    WINDOWS_COMPUTER,
    CHAT_CONVERSATIONS,
    *CHAT_RUNTIME,
)


def chat_only_account(*, storage, home, roots, mounted_runtime):
    """The operator cannot nominate the OS, token or mounted application."""
    if mounted_runtime is None or not windows_host.is_local_windows_filtered_administrator():
        return False
    try:
        storage.require_full_apply()
    except OnboardingCommandError:
        return False
    runtime = mounted_runtime.loading_result_for_host(app_home=home, source_roots=roots)
    # Optional plugins and the excluded computer keep their own reported state.
    # Only failures of required Basic participants make this offering unavailable.
    return runtime is not None and all(
        item.state
        in (
            PluginRuntimeLoadState.LOADED,
            PluginRuntimeLoadState.SKIPPED_NOT_ACTIVATED,
        )
        for item in runtime.plugin_results
        if item.plugin_id in CHAT_RUNTIME
    )


def chat_document(provider, model_id):
    return AgentRunCompositionPresetDocument(
        display_name=f"Chat only — {provider.label}",
        agent_provider_id=AGENT_PROVIDER_ID,
        agent_provider_plugin_id=AGENT_PLUGIN_ID,
        model_provider_id=provider.model_provider_id,
        model_provider_plugin_id=provider.plugin_id,
        model_id=model_id,
        compaction_provider_id=COMPACTION_PROVIDER_ID,
        compaction_provider_plugin_id=COMPACTION_PLUGIN_ID,
    )


def chat_preset_id(selection):
    # The public ADR-127 create command cannot choose this host-owned identity.
    identity = json.dumps(
        [selection.model_provider_plugin_id, selection.model_provider_id, selection.model_id],
        ensure_ascii=True,
        separators=(",", ":"),
    )
    return (
        "preset_"
        + uuid5(
            NAMESPACE_URL, "https://branespace.ai/ids/onboarding/chat-only-preset/v1/" + identity
        ).hex
    )


def previous_computer_stage_current(home, observation):
    """Check the selected immutable stage without loading the excluded provider."""
    from branespace.kernel.services.extensions.plugins.activation import (
        activation_statuses_from_events,
    )

    statuses = activation_statuses_from_events(
        fact.activation_event
        for fact in observation.activation_facts
        if fact.lifecycle.plugin_id == WINDOWS_COMPUTER and fact.activation_event is not None
    )
    computer = statuses.get(WINDOWS_COMPUTER)
    if computer is None or not computer.activated:
        return True
    if not computer.runtime_artifact_revision:
        return False
    try:
        verify_plugin_runtime_artifact_stage(
            app_home=home,
            plugin_id=WINDOWS_COMPUTER,
            runtime_artifact_revision=computer.runtime_artifact_revision,
        )
    except PluginRuntimeArtifactError, OSError, ValueError:
        return False
    return True


def chat_state(observation, plugins, default_connections):
    entries = {item.plugin_id: item for item in plugins.entries}
    if (
        plugins.lifecycle_error is not None
        or plugins.activation_error is not None
        or any(key not in entries or not entries[key].source_discovered for key in CHAT_SOURCES)
        or any(
            entry.installed
            and (
                entry.lifecycle_version != entry.source_version
                or entry.installed_release_activated
                and not entry.activated
            )
            for entry in (entries[key] for key in CHAT_SOURCES)
        )
    ):
        return "unavailable"
    default = observation.inference_default
    preset = observation.inference_record
    if (
        default is None
        or preset is None
        or preset.status != "active"
        or "*" in preset.document.model_id
    ):
        return "available"
    provider = next(
        (
            item
            for item in onboarding_providers()
            if item.plugin_id == preset.document.model_provider_plugin_id
            and item.model_provider_id == preset.document.model_provider_id
        ),
        None,
    )
    if provider is None or not default_connections.get(provider.connection_type_id):
        return "available"
    document = chat_document(provider, preset.document.model_id)
    if (
        preset.document != document
        or default.preset_id != preset.preset_id
        or preset.preset_id != chat_preset_id(document)
        or default.preset_revision != preset.revision
        or not entries[CHAT_CONVERSATIONS].activated
        or any(
            key not in entries or not entries[key].activated or not entries[key].runtime_loaded
            for key in (*CHAT_RUNTIME, provider.plugin_id)
        )
    ):
        return "available"
    return "profile_configured"


def offers_standard_windows_setup(plugins) -> bool:
    """Presentation for an already verified filtered login, never execution authority."""
    if plugins.lifecycle_error is not None or plugins.activation_error is not None:
        return False
    computer = next(
        (entry for entry in plugins.entries if entry.plugin_id == WINDOWS_COMPUTER), None
    )
    if computer is None or not computer.source_discovered or not computer.source_version:
        return False
    # Manifest versions are validated numeric triples. 0.1.4 first supports this token.
    # An installed older release must go through the ordinary plugin update review.
    try:
        version = tuple(map(int, computer.source_version.split(".")))
    except ValueError:
        return False
    return (
        version >= (0, 1, 4)
        and computer.activation_failure_code is None
        and (
            computer.installed is False
            or computer.installed is True
            and computer.lifecycle_version == computer.source_version
        )
        and (
            not computer.installed_release_activated
            or (computer.activated and computer.runtime_loaded)
        )
    )
