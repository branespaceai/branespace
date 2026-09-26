"""Effect-free release review before onboarding changes any configuration."""

from collections.abc import Iterable
from pathlib import Path

from branespace.app.services.extensions.management.lifecycle import list_plugins
from branespace.app.services.extensions.management.lifecycle.queries import (
    activation_statuses_for_home,
)
from branespace.app.services.extensions.runtime import MountedPluginRuntime, PluginRuntimeLoadState
from branespace.app.services.extensions.runtime.mounted.onboarding_expansion import (
    OnboardingRuntimeExpansionError,
    current_onboarding_runtime_plugin_ids,
)
from branespace.bootstrap.home.paths import resolve_home

from .command_errors import OnboardingCommandError
from .provider_catalog import ONBOARDING_SOURCE_ONLY_PLUGIN_IDS


def require_plugin_sources(
    *, home: Path | None, roots: tuple[Path, ...], plugin_ids: Iterable[str]
) -> None:
    """Setup never implicitly replaces an installed release from a changed catalog."""
    inventory = list_plugins(home=home, plugin_source_roots=roots)
    if inventory.lifecycle_error is not None or inventory.activation_error is not None:
        raise OnboardingCommandError("Plugin readiness could not be verified.")
    entries = {entry.plugin_id: entry for entry in inventory.entries}
    required = tuple(plugin_ids)
    missing = tuple(
        plugin_id
        for plugin_id in required
        if not (entries.get(plugin_id) and entries[plugin_id].source_discovered)
    )
    if missing:
        raise OnboardingCommandError(
            "required plugin source is unavailable: " + ", ".join(missing) + ".",
            failure_code="plugin_source_unavailable",
            repair_plugin_ids=missing,
        )
    activations, error = activation_statuses_for_home(resolve_home(home))
    if error is not None:
        raise OnboardingCommandError("Plugin readiness could not be verified.")
    review = []
    for plugin_id in required:
        entry = entries[plugin_id]
        if not entry.installed or plugin_id in ONBOARDING_SOURCE_ONLY_PLUGIN_IDS:
            continue
        activation = activations.get(plugin_id)
        if entry.source_version != entry.lifecycle_version or (
            activation is not None
            and activation.activated
            and activation.version == entry.lifecycle_version
            and (
                activation.manifest_digest != entry.source_manifest_digest
                or activation.manifest_path != entry.manifest_path
            )
        ):
            review.append(plugin_id)
    if review:
        raise OnboardingCommandError(
            "Review the changed plugin releases before continuing setup.",
            failure_code="plugin_release_review_required",
            repair_plugin_ids=review,
        )


def require_current_onboarding_runtime(
    *, home: Path | None, roots: tuple[Path, ...], mounted_runtime: MountedPluginRuntime | None
) -> None:
    if mounted_runtime is None:
        return
    loaded = {
        item.plugin_id
        for item in mounted_runtime.loading_result.plugin_results
        if item.state is PluginRuntimeLoadState.LOADED
    }
    try:
        current = set(
            current_onboarding_runtime_plugin_ids(
                home=home, plugin_source_roots=roots, mounted_runtime=mounted_runtime
            )
        )
    except OnboardingRuntimeExpansionError:
        raise OnboardingCommandError(
            "The active plugin runtime could not be verified.",
            failure_code="runtime_expansion_unavailable",
        ) from None
    if stale := tuple(sorted(loaded - current)):
        raise OnboardingCommandError(
            "Load the activated plugin releases before continuing setup.",
            failure_code="runtime_restart_required",
            repair_plugin_ids=stale[:32],
        )
