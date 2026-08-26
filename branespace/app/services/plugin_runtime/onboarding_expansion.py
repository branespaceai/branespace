from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from branespace.bootstrap.home.paths import resolve_home

from .dtos import ActivatedPluginManifestDigest, PluginRuntimeLoadState
from .mount import MountedPluginRuntime
from .queries import PluginRuntimeLoadingResult
from .runtime_loading import load_plugin_runtime_providers

ONBOARDING_RUNTIME_PLUGIN_IDS = frozenset(
    {
        "ai.branespace.core.agentic_engine",
        "ai.branespace.provider.ollama",
        "ai.branespace.provider.openai",
        "ai.branespace.spatial.local_lexical",
    }
)
ONBOARDING_RUNTIME_EXPANSION_UNAVAILABLE = "bounded onboarding runtime expansion is unavailable."


class OnboardingRuntimeExpansionError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class OnboardingRuntimeExpansionResult:
    changed: bool
    loaded_plugin_ids: tuple[str, ...]
    expanded_plugin_ids: tuple[str, ...]


def expand_mounted_onboarding_runtime(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    required_plugin_ids: Iterable[str],
) -> OnboardingRuntimeExpansionResult:
    """Validate and monotonically publish the closed onboarding runtime set."""

    try:
        if type(mounted_runtime) is not MountedPluginRuntime:
            raise ValueError
        roots = tuple(Path(root) for root in plugin_source_roots)
        required = _bounded_plugin_ids(required_plugin_ids)
        current = mounted_runtime.loading_result_for_host(
            app_home=resolve_home(home),
            source_roots=roots,
        )
        if type(current) is not PluginRuntimeLoadingResult:
            raise ValueError
        current_ids = _loaded_plugin_ids(current)
        if required.issubset(current_ids):
            _require_loaded_identities(current, plugin_ids=required)
            return OnboardingRuntimeExpansionResult(
                changed=False,
                loaded_plugin_ids=tuple(sorted(current_ids)),
                expanded_plugin_ids=(),
            )
        _require_closed_runtime(current, loaded_plugin_ids=current_ids)

        candidate = load_plugin_runtime_providers(
            home=home,
            plugin_source_roots=roots,
        )
        candidate_ids = _loaded_plugin_ids(candidate)
        _require_closed_runtime(candidate, loaded_plugin_ids=candidate_ids)
        if not required.issubset(candidate_ids) or not current_ids.issubset(candidate_ids):
            raise ValueError
        _require_retained_identities(
            current=current,
            candidate=candidate,
            retained_plugin_ids=current_ids,
        )
        expanded = tuple(sorted(candidate_ids - current_ids))
        published = mounted_runtime._publish_bounded_onboarding_expansion(
            expected_loading_result=current,
            candidate_loading_result=candidate,
        )
        if not published:
            published_current = mounted_runtime.loading_result_for_host(
                app_home=resolve_home(home),
                source_roots=roots,
            )
            if type(published_current) is not PluginRuntimeLoadingResult:
                raise ValueError
            published_ids = _loaded_plugin_ids(published_current)
            _require_closed_runtime(
                published_current,
                loaded_plugin_ids=published_ids,
            )
            if not candidate_ids.issubset(published_ids):
                raise ValueError
            _require_retained_identities(
                current=candidate,
                candidate=published_current,
                retained_plugin_ids=candidate_ids,
            )
            return OnboardingRuntimeExpansionResult(
                changed=False,
                loaded_plugin_ids=tuple(sorted(published_ids)),
                expanded_plugin_ids=(),
            )
        return OnboardingRuntimeExpansionResult(
            changed=bool(expanded),
            loaded_plugin_ids=tuple(sorted(candidate_ids)),
            expanded_plugin_ids=expanded,
        )
    except OnboardingRuntimeExpansionError:
        raise
    except Exception:
        raise OnboardingRuntimeExpansionError(ONBOARDING_RUNTIME_EXPANSION_UNAVAILABLE) from None


def load_ephemeral_onboarding_runtime(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    required_plugin_ids: Iterable[str],
) -> OnboardingRuntimeExpansionResult:
    """Load the same closed candidate for one short-lived CLI process."""

    try:
        roots = tuple(Path(root) for root in plugin_source_roots)
        required = _bounded_plugin_ids(required_plugin_ids)
        candidate = load_plugin_runtime_providers(
            home=home,
            plugin_source_roots=roots,
        )
        candidate_ids = _loaded_plugin_ids(candidate)
        _require_closed_runtime(
            candidate,
            loaded_plugin_ids=candidate_ids,
            tolerated_failed_plugin_ids=(ONBOARDING_RUNTIME_PLUGIN_IDS - required),
        )
        if not required.issubset(candidate_ids):
            raise ValueError
        return OnboardingRuntimeExpansionResult(
            changed=True,
            loaded_plugin_ids=tuple(sorted(candidate_ids)),
            expanded_plugin_ids=tuple(sorted(required)),
        )
    except OnboardingRuntimeExpansionError:
        raise
    except Exception:
        raise OnboardingRuntimeExpansionError(ONBOARDING_RUNTIME_EXPANSION_UNAVAILABLE) from None


def _bounded_plugin_ids(plugin_ids: Iterable[str]) -> frozenset[str]:
    if isinstance(plugin_ids, str | bytes):
        raise ValueError
    values = tuple(plugin_ids)
    if not values or any(type(plugin_id) is not str for plugin_id in values):
        raise ValueError
    bounded = frozenset(values)
    if len(bounded) != len(values) or not bounded.issubset(ONBOARDING_RUNTIME_PLUGIN_IDS):
        raise ValueError
    return bounded


def _loaded_plugin_ids(runtime: PluginRuntimeLoadingResult) -> frozenset[str]:
    loaded = tuple(
        result.plugin_id
        for result in runtime.plugin_results
        if result.state is PluginRuntimeLoadState.LOADED
    )
    if len(loaded) != len(frozenset(loaded)):
        raise ValueError
    return frozenset(loaded)


def _require_closed_runtime(
    runtime: PluginRuntimeLoadingResult,
    *,
    loaded_plugin_ids: frozenset[str],
    tolerated_failed_plugin_ids: frozenset[str] = frozenset(),
) -> None:
    if (
        type(runtime) is not PluginRuntimeLoadingResult
        or not loaded_plugin_ids.issubset(ONBOARDING_RUNTIME_PLUGIN_IDS)
        or runtime.source_error_count
        or runtime.source_conflict_count
        or runtime.lifecycle_error is not None
        or runtime.activation_error is not None
        or runtime.app_lifecycle_hooks
        or runtime.app_lifecycle_hook_handlers
        or runtime.computer_provider_runtime_facets
        or runtime.memory_active_generation_pin_resolvers
        or any(
            result.state
            in {
                PluginRuntimeLoadState.FAILED_IMPORT,
                PluginRuntimeLoadState.FAILED_ENTRYPOINT,
                PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
            }
            and result.plugin_id not in tolerated_failed_plugin_ids
            for result in runtime.plugin_results
        )
    ):
        raise ValueError
    _require_loaded_identities(runtime, plugin_ids=loaded_plugin_ids)


def _require_loaded_identities(
    runtime: PluginRuntimeLoadingResult,
    *,
    plugin_ids: frozenset[str],
) -> None:
    identities = _activated_identities(runtime)
    if any(
        plugin_id not in identities or identities[plugin_id].runtime_artifact_revision is None
        for plugin_id in plugin_ids
    ):
        raise ValueError


def _activated_identities(
    runtime: PluginRuntimeLoadingResult,
) -> dict[str, ActivatedPluginManifestDigest]:
    identities: dict[str, ActivatedPluginManifestDigest] = {}
    for identity in runtime.activated_manifest_digests:
        if identity.plugin_id in identities:
            raise ValueError
        identities[identity.plugin_id] = identity
    return identities


def _require_retained_identities(
    *,
    current: PluginRuntimeLoadingResult,
    candidate: PluginRuntimeLoadingResult,
    retained_plugin_ids: frozenset[str],
) -> None:
    current_identities = _activated_identities(current)
    candidate_identities = _activated_identities(candidate)
    if any(
        current_identities.get(plugin_id) != candidate_identities.get(plugin_id)
        for plugin_id in retained_plugin_ids
    ):
        raise ValueError
