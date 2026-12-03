"""Explicit Windows onboarding for one reviewed Basic Inference Profile."""

from dataclasses import asdict

from branespace.app.services.agents.composition_presets import (
    AgentRunCompositionPresetCommandError,
    AgentRunCompositionPresetCommandOutcomeUnknown,
    AgentRunCompositionPresetQueryError,
    AgentRunCompositionPresetQueryNotFound,
    create_agent_run_composition_preset,
    get_agent_run_composition_preset,
    set_default_agent_run_composition_preset,
)
from branespace.app.services.extensions.management.lifecycle import (
    PluginActivationCommandError,
    PluginInstallError,
    PluginLifecycleChangeError,
)
from branespace.app.services.extensions.runtime.mounted.onboarding_expansion import (
    OnboardingRuntimeExpansionError,
    expand_mounted_onboarding_runtime,
)
from branespace.app.services.onboarding.command_errors import (
    OnboardingCommandError,
    OnboardingCommandOutcomeUnknown,
)
from branespace.app.services.onboarding.command_values import _require_role_support
from branespace.app.services.onboarding.commands import (
    APPLY_ONBOARDING_COMMAND,
    ONBOARDING_ACTOR_ID,
    _ensure_plugin_activated,
    _ensure_plugin_enabled,
    _require_onboarding_command,
)
from branespace.app.services.onboarding.plugin_readiness import (
    require_current_onboarding_runtime,
    require_plugin_sources,
)
from branespace.app.services.onboarding.provider_catalog import onboarding_provider_definition
from branespace.app.services.onboarding.queries import OnboardingQueryError, inspect_onboarding
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError

from .profile import (
    CHAT_CONVERSATIONS,
    CHAT_RUNTIME,
    CHAT_SOURCES,
    chat_document,
    chat_only_account,
    chat_preset_id,
)


def apply_chat_only(
    *,
    storage_context,
    home,
    plugin_source_roots,
    mounted_runtime,
    provider_key,
    model_id,
    command_origin,
    actor_id=ONBOARDING_ACTOR_ID,
):
    _require_onboarding_command(
        command_name=APPLY_ONBOARDING_COMMAND, command_origin=command_origin, actor_id=actor_id
    )
    context = dict(home=home, storage_provider=storage_context.provider)
    roots = tuple(plugin_source_roots)
    account = dict(storage=storage_context, home=home, roots=roots, mounted_runtime=mounted_runtime)
    if not chat_only_account(**account):
        raise OnboardingCommandError(
            "Chat-only setup is unavailable.", failure_code="chat_only_unavailable"
        )
    try:
        provider = onboarding_provider_definition(provider_key)
        _require_role_support(provider, role="inference")
        document = chat_document(provider, model_id)
        if "*" in document.model_id:
            raise ValueError("An exact inference model is required.")
    except ValueError:
        raise OnboardingCommandError(
            "Invalid inference selection.", failure_code="invalid_inference_selection"
        ) from None
    preset_id = chat_preset_id(document)
    subject = dict(**context, roots=roots)
    require_plugin_sources(**subject, plugin_ids=(*CHAT_SOURCES, provider.plugin_id))
    require_current_onboarding_runtime(**subject, mounted_runtime=mounted_runtime)
    inspect = dict(
        **context,
        plugin_source_roots=roots,
        mounted_runtime=mounted_runtime,
        chat_only_eligible=True,
    )
    try:
        before = inspect_onboarding(**inspect)
    except OnboardingQueryError:
        raise OnboardingCommandError(
            "Chat prerequisites could not be verified.", failure_code="chat_setup_unavailable"
        ) from None
    selected = next((p for p in before.providers if p.provider_key == provider_key), None)
    if before.chat_only_state == "unavailable":
        raise OnboardingCommandError(
            "Chat-only setup is unavailable.", failure_code="chat_only_unavailable"
        )
    if selected is None or not (
        selected.activated and selected.runtime_loaded and selected.default_connection_available
    ):
        raise OnboardingCommandError(
            "Prepare the selected inference provider first.",
            failure_code="provider_preparation_required",
        )
    try:
        existing = get_agent_run_composition_preset(**context, preset_id=preset_id)
    except AgentRunCompositionPresetQueryNotFound:
        existing = None
    except AgentRunCompositionPresetQueryError:
        raise OnboardingCommandError(
            "The Basic Inference Profile could not be verified.",
            failure_code="chat_setup_unavailable",
        ) from None
    if existing is not None and (
        existing.status != "active"
        or any(getattr(existing, key) != value for key, value in asdict(document).items())
    ):
        raise OnboardingCommandError(
            "Review the changed Basic Inference Profile.", failure_code="chat_profile_changed"
        )

    writer = dict(command_origin=command_origin, actor_id=actor_id)
    completed = []
    try:
        for plugin_id in (CHAT_CONVERSATIONS, *CHAT_RUNTIME):
            _ensure_plugin_enabled(**subject, plugin_id=plugin_id, **writer)
            _ensure_plugin_activated(**subject, plugin_id=plugin_id, **writer)
            completed.append(f"plugin:{plugin_id}:activated")
        expand_mounted_onboarding_runtime(
            home=home,
            plugin_source_roots=roots,
            mounted_runtime=mounted_runtime,
            required_plugin_ids=(*CHAT_RUNTIME, provider.plugin_id),
        )
        saved = create_agent_run_composition_preset(
            **context, **asdict(document), **writer, preset_id_factory=lambda: preset_id
        ).preset
        completed.append(f"inference_preset:{saved.preset_id}")
        set_default_agent_run_composition_preset(
            **context, **writer, preset_id=saved.preset_id, expected_revision=saved.revision
        )
    except (TransactionOutcomeUnknownError, AgentRunCompositionPresetCommandOutcomeUnknown) as exc:
        raise OnboardingCommandOutcomeUnknown(
            "Refetch the selected profile before another command.",
            failure_code="outcome_unknown",
            completed_steps=completed,
        ) from exc
    except (
        OnboardingRuntimeExpansionError,
        AgentRunCompositionPresetCommandError,
        PluginActivationCommandError,
        PluginInstallError,
        PluginLifecycleChangeError,
    ) as exc:
        raise OnboardingCommandError(
            "The reviewed chat setup could not be completed.",
            failure_code="chat_setup_unavailable",
            completed_steps=completed,
        ) from exc
    try:
        after = inspect_onboarding(**inspect)
    except OnboardingQueryError:
        raise OnboardingCommandOutcomeUnknown(
            "Refetch the selected profile before another command.",
            failure_code="outcome_unknown",
            completed_steps=completed,
        ) from None
    if (
        after.chat_only_state != "profile_configured"
        or after.default_inference is None
        or after.default_inference.preset_id != preset_id
    ):
        raise OnboardingCommandError(
            "Review the current Basic Inference Profile.",
            failure_code="chat_profile_changed",
            completed_steps=completed,
        )
    return preset_id
