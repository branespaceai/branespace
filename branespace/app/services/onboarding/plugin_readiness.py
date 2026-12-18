"""Effect-free release review before onboarding changes any configuration."""

from collections.abc import Iterable
from pathlib import Path

from branespace.app.runtime.plugins.artifacts import (
    PluginRuntimeArtifactError,
    plugin_runtime_source_revision,
)
from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.extensions.management.lifecycle import list_plugins
from branespace.app.services.extensions.management.lifecycle.queries import (
    configuration_facts_for_home,
)
from branespace.app.services.extensions.runtime import MountedPluginRuntime, PluginRuntimeLoadState
from branespace.app.services.extensions.runtime.mounted.onboarding_expansion import (
    OnboardingRuntimeExpansionError,
    current_onboarding_runtime_plugin_ids,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError

from .command_errors import OnboardingCommandError
from .provider_catalog import (
    ONBOARDING_SOURCE_ONLY_PLUGIN_IDS,
    OnboardingProviderPolicyError,
    onboarding_provider_policy,
    verify_approved_onboarding_manifest,
)


def require_plugin_sources(
    *, home: Path | None, roots: tuple[Path, ...], plugin_ids: Iterable[str], storage_provider
) -> None:
    """Setup never implicitly replaces an installed release from a changed catalog."""
    if storage_provider is None:
        raise OnboardingCommandError("Plugin readiness requires the selected storage provider.")
    inventory = list_plugins(
        home=home, plugin_source_roots=roots, storage_provider=storage_provider
    )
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
    _, (activations, error) = configuration_facts_for_home(
        resolve_home(home), storage_provider=storage_provider
    )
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
    try:
        policy = onboarding_provider_policy()
    except OnboardingProviderPolicyError:
        raise OnboardingCommandError(
            "The host onboarding provider policy could not be verified.",
            failure_code="runtime_expansion_unavailable",
        ) from None
    policy_ids = tuple(
        dict.fromkeys(plugin_id for plugin_id in required if plugin_id in policy.by_plugin_id)
    )
    if policy_ids:
        discovery = discover_source_plugins(roots)
        if discovery.errors or discovery.conflicts:
            raise OnboardingCommandError(
                "The plugin release could not be verified for onboarding setup.",
                failure_code="runtime_expansion_unavailable",
                repair_plugin_ids=policy_ids[:32],
            )
        source_records = {record.manifest.id: record for record in discovery.records}
        unapproved: list[str] = []
        for plugin_id in policy_ids:
            record = source_records.get(plugin_id)
            activation = activations.get(plugin_id)
            try:
                if record is None:
                    raise OnboardingProviderPolicyError("missing provider source record.")
                approved = policy.release_for(
                    record.manifest, record.manifest_path, resolve_home(home), storage_provider
                )
                revision = plugin_runtime_source_revision(
                    plugin_id=plugin_id,
                    source_root=Path(record.manifest_path).parent,
                    artifact_paths=record.manifest.runtime_artifacts,
                )
                verify_approved_onboarding_manifest(
                    record.manifest,
                    runtime_artifact_revision=revision,
                    approved=approved,
                )
                if (
                    activation is not None
                    and activation.activated
                    and (
                        activation.version != approved.version
                        or activation.manifest_digest != approved.manifest_contract_digest
                        or activation.runtime_artifact_revision
                        != approved.runtime_artifact_revision
                    )
                ):
                    raise OnboardingProviderPolicyError("activated provider release is unapproved.")
            except OnboardingProviderPolicyError, PluginRuntimeArtifactError, OSError, ValueError:
                unapproved.append(plugin_id)
        if unapproved:
            raise OnboardingCommandError(
                "The plugin release is not approved for onboarding setup.",
                failure_code="runtime_expansion_unavailable",
                repair_plugin_ids=tuple(unapproved[:32]),
            )


def require_current_onboarding_runtime(
    *,
    home: Path | None,
    roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime | None,
    storage_provider,
) -> None:
    if mounted_runtime is None:
        return
    loaded = {
        item.plugin_id
        for item in mounted_runtime.loading_result.plugin_results
        if item.state is PluginRuntimeLoadState.LOADED
    }
    try:
        publication = mounted_runtime.loading_result._publication_metadata
        if publication is None or publication.history is None or storage_provider is None:
            raise OnboardingRuntimeExpansionError("Runtime storage identity is unavailable.")
        with storage_provider.session(readonly=True) as session, session.read_snapshot():
            session.history.require_current(publication.history)
        current = set(
            current_onboarding_runtime_plugin_ids(
                home=home, plugin_source_roots=roots, mounted_runtime=mounted_runtime
            )
        )
    except OnboardingRuntimeExpansionError, CoreStorageUnavailable, ConversationStorageError:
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
