from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from branespace.app.runtime.computer.platforms import (
    LOCAL_COMPUTER_PLATFORM_PLUGIN_IDS,
    UnsupportedComputerHostPlatform,
    resolve_local_computer_platform,
)
from branespace.app.services.onboarding.provider_catalog import (
    OnboardingProviderPolicy,
    OnboardingProviderPolicyError,
    onboarding_provider_policy,
    verify_approved_onboarding_manifest,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.ports.extensions.runtime_storage import PluginRuntimeStorageProvider
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
)
from branespace.kernel.services.extensions.plugins.source_catalog import SourcePluginDiscovery

from ..loading.dtos import ActivatedPluginManifestDigest, PluginRuntimeLoadState
from ..loading.queries import PluginRuntimeLoadingResult
from ..loading.runtime_loading import load_plugin_runtime_providers
from .mount import MountedPluginRuntime
from .mounted_currentness import (
    _MountedRuntimeParticipantChanged,
    _require_mounted_runtime_current,
)
from .publication_metadata import RuntimePublicationMetadata

_ONBOARDING_NON_MODEL_RUNTIME_PLUGIN_IDS = (
    frozenset(
        {
            "ai.branespace.core.agentic_engine",
            "ai.branespace.context.compaction",
            "ai.branespace.scheduler.local",
            "ai.branespace.relevance.local_vector",
            "ai.branespace.memory.local_vector",
        }
    )
    | LOCAL_COMPUTER_PLATFORM_PLUGIN_IDS
)


def onboarding_runtime_plugin_ids() -> frozenset[str]:
    policy = onboarding_provider_policy()
    return _ONBOARDING_NON_MODEL_RUNTIME_PLUGIN_IDS | frozenset(policy.by_plugin_id)


def __getattr__(name: str):
    if name == "ONBOARDING_RUNTIME_PLUGIN_IDS":
        return onboarding_runtime_plugin_ids()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


_LOCAL_MEMORY_PLUGIN_ID = "ai.branespace.memory.local_vector"
_LOCAL_MEMORY_RESOLVER_IDENTITIES = frozenset(
    {
        ("ai.branespace.memory.local_vector.observe", "memory.observe"),
        ("ai.branespace.memory.local_vector.recall", "memory.recall"),
        ("ai.branespace.memory.local_vector.revectorize", "memory.revectorize"),
    }
)
ONBOARDING_RUNTIME_EXPANSION_UNAVAILABLE = "bounded onboarding runtime expansion is unavailable."
_FAILED_PLUGIN_RUNTIME_STATES = frozenset(
    {
        PluginRuntimeLoadState.FAILED_IMPORT,
        PluginRuntimeLoadState.FAILED_ENTRYPOINT,
        PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
    }
)


class OnboardingRuntimeExpansionError(RuntimeError):
    pass


class OnboardingRuntimeRestartRequired(OnboardingRuntimeExpansionError):
    """An already mounted participant changed outside monotonic expansion."""


@dataclass(frozen=True, slots=True)
class OnboardingRuntimeExpansionResult:
    changed: bool
    loaded_plugin_ids: tuple[str, ...]
    expanded_plugin_ids: tuple[str, ...]
    loading_result: PluginRuntimeLoadingResult


def expand_mounted_onboarding_runtime(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    required_plugin_ids: Iterable[str],
) -> OnboardingRuntimeExpansionResult:
    """Validate and monotonically publish the closed onboarding runtime delta."""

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
        publication = current._publication_metadata
        if (
            type(publication) is not RuntimePublicationMetadata
            or publication.storage_provider is None
            or publication.history is None
        ):
            raise ValueError
        current_ids = _loaded_plugin_ids(current)
        if current_ids:
            observed = _require_mounted_runtime_current(
                home=resolve_home(home),
                plugin_source_roots=roots,
                mounted_runtime=mounted_runtime,
                selected_plugin_ids=tuple(sorted(current_ids)),
            )
            if observed is not current:
                raise ValueError
        if required.issubset(current_ids):
            _require_closed_runtime(
                current,
                loaded_plugin_ids=current_ids,
                tolerated_failed_plugin_ids=_unrelated_failed_plugin_ids(
                    current,
                    protected_plugin_ids=(required | current_ids),
                ),
            )
            return OnboardingRuntimeExpansionResult(
                changed=False,
                loaded_plugin_ids=tuple(sorted(current_ids)),
                expanded_plugin_ids=(),
                loading_result=current,
            )
        _require_closed_runtime(
            current,
            loaded_plugin_ids=current_ids,
            tolerated_failed_plugin_ids=_unrelated_failed_plugin_ids(
                current,
                protected_plugin_ids=(required | current_ids),
            ),
        )
        included_ids = current_ids | required

        candidate = load_plugin_runtime_providers(
            review_selection=_require_approved_pre_import_releases,
            home=home,
            plugin_source_roots=roots,
            included_plugin_ids=included_ids,
            storage_provider=publication.storage_provider,
            native_stats_repository=publication.native_stats_repository,
            memory_native_vector_layouts=publication.memory_native_vector_layouts,
            expected_history=publication.history,
        )
        candidate_publication = candidate._publication_metadata
        if (
            type(candidate_publication) is not RuntimePublicationMetadata
            or candidate_publication.storage_provider is not publication.storage_provider
            or candidate_publication.native_stats_repository
            is not publication.native_stats_repository
            or candidate_publication.memory_native_vector_layouts
            is not publication.memory_native_vector_layouts
            or candidate_publication.history != publication.history
        ):
            raise ValueError
        candidate_ids = _loaded_plugin_ids(candidate)
        added_ids = candidate_ids - current_ids
        _require_closed_runtime(
            candidate,
            loaded_plugin_ids=candidate_ids,
            tolerated_failed_plugin_ids=_unrelated_failed_plugin_ids(
                candidate,
                protected_plugin_ids=(required | current_ids),
            ),
        )
        if (
            not required.issubset(candidate_ids)
            or not current_ids.issubset(candidate_ids)
            or not added_ids.issubset(required)
        ):
            raise ValueError
        _require_retained_identities(
            current=current,
            candidate=candidate,
            retained_plugin_ids=current_ids,
        )
        _require_retained_contributions(
            current=current,
            candidate=candidate,
            retained_plugin_ids=current_ids,
        )
        expanded = tuple(sorted(candidate_ids - current_ids))
        resource_bearing = not current.computer_provider_runtime_facets and bool(
            candidate.computer_provider_runtime_facets
        )
        published = (
            mounted_runtime._publish_standard_onboarding_foundation_expansion(
                expected_loading_result=current,
                candidate_loading_result=candidate,
            )
            if resource_bearing
            else mounted_runtime._publish_bounded_onboarding_expansion(
                expected_loading_result=current,
                candidate_loading_result=candidate,
            )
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
                tolerated_failed_plugin_ids=_unrelated_failed_plugin_ids(
                    published_current,
                    protected_plugin_ids=candidate_ids,
                ),
            )
            if not candidate_ids.issubset(published_ids):
                raise ValueError
            _require_retained_identities(
                current=candidate,
                candidate=published_current,
                retained_plugin_ids=candidate_ids,
            )
            _require_retained_contributions(
                current=candidate,
                candidate=published_current,
                retained_plugin_ids=candidate_ids,
            )
            return OnboardingRuntimeExpansionResult(
                changed=False,
                loaded_plugin_ids=tuple(sorted(published_ids)),
                expanded_plugin_ids=(),
                loading_result=published_current,
            )
        return OnboardingRuntimeExpansionResult(
            changed=bool(expanded),
            loaded_plugin_ids=tuple(sorted(candidate_ids)),
            expanded_plugin_ids=expanded,
            loading_result=candidate,
        )
    except _MountedRuntimeParticipantChanged:
        raise OnboardingRuntimeRestartRequired(
            "a mounted plugin changed; restart Core to load the activated release."
        ) from None
    except OnboardingRuntimeExpansionError:
        raise
    except Exception:
        raise OnboardingRuntimeExpansionError(ONBOARDING_RUNTIME_EXPANSION_UNAVAILABLE) from None


def current_onboarding_runtime_plugin_ids(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
) -> tuple[str, ...]:
    """Exclude stale mounted releases from onboarding readiness, without loading code."""
    try:
        policy = onboarding_provider_policy()
        roots = tuple(Path(root) for root in plugin_source_roots)
        current = mounted_runtime.loading_result_for_host(
            app_home=resolve_home(home), source_roots=roots
        )
        current_ids = []
        for plugin_id in sorted(_loaded_plugin_ids(current)):
            try:
                observed = _require_mounted_runtime_current(
                    home=resolve_home(home),
                    plugin_source_roots=roots,
                    mounted_runtime=mounted_runtime,
                    selected_plugin_ids=(plugin_id,),
                )
                if observed is not current:
                    raise ValueError
            except _MountedRuntimeParticipantChanged:
                continue
            if plugin_id in policy.by_plugin_id and not _matches_loaded_policy_release(
                current, plugin_id, policy=policy
            ):
                continue
            current_ids.append(plugin_id)
        if (
            mounted_runtime.loading_result_for_host(app_home=resolve_home(home), source_roots=roots)
            is not current
        ):
            raise ValueError
        return tuple(current_ids)
    except Exception:
        raise OnboardingRuntimeExpansionError(ONBOARDING_RUNTIME_EXPANSION_UNAVAILABLE) from None


def load_ephemeral_onboarding_runtime(
    *,
    storage_provider: PluginRuntimeStorageProvider,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    required_plugin_ids: Iterable[str],
) -> OnboardingRuntimeExpansionResult:
    """Load the same closed candidate using the CLI startup participant."""

    if storage_provider is None:
        raise TypeError("Onboarding runtime requires a storage provider.")
    try:
        roots = tuple(Path(root) for root in plugin_source_roots)
        required = _bounded_plugin_ids(required_plugin_ids)
        host_plugin_ids = _host_onboarding_plugin_ids()
        candidate = load_plugin_runtime_providers(
            review_selection=_require_approved_pre_import_releases,
            home=home,
            plugin_source_roots=roots,
            included_plugin_ids=host_plugin_ids,
            storage_provider=storage_provider,
        )
        candidate_ids = _loaded_plugin_ids(candidate)
        if not candidate_ids.issubset(host_plugin_ids):
            raise ValueError
        _require_closed_runtime(
            candidate,
            loaded_plugin_ids=candidate_ids,
            tolerated_failed_plugin_ids=(host_plugin_ids - required),
        )
        if not required.issubset(candidate_ids):
            raise ValueError
        return OnboardingRuntimeExpansionResult(
            changed=True,
            loaded_plugin_ids=tuple(sorted(candidate_ids)),
            expanded_plugin_ids=tuple(sorted(required)),
            loading_result=candidate,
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
    if len(bounded) != len(values) or not bounded.issubset(_host_onboarding_plugin_ids()):
        raise ValueError
    return bounded


def _host_onboarding_plugin_ids() -> frozenset[str]:
    common = onboarding_runtime_plugin_ids() - LOCAL_COMPUTER_PLATFORM_PLUGIN_IDS
    try:
        return common | {resolve_local_computer_platform().plugin_id}
    except UnsupportedComputerHostPlatform:
        return common


def _require_approved_pre_import_releases(
    discovery: SourcePluginDiscovery,
    activated_plugins: tuple[ActivatedPluginManifest, ...],
) -> None:
    if discovery.errors or discovery.conflicts:
        raise ValueError
    releases = onboarding_provider_policy().by_plugin_id
    for activated in activated_plugins:
        if approved := releases.get(activated.plugin_id):
            verify_approved_onboarding_manifest(
                activated.manifest,
                runtime_artifact_revision=activated.runtime_artifact_revision,
                approved=approved,
                manifest_digest=activated.manifest_digest,
            )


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
        or runtime.source_error_count
        or runtime.source_conflict_count
        or runtime.lifecycle_error is not None
        or runtime.activation_error is not None
        or runtime.app_lifecycle_hooks
        or runtime.app_lifecycle_hook_handlers
        or not _standard_foundation_contributions_are_exact(
            runtime,
            loaded_plugin_ids=loaded_plugin_ids,
        )
        or any(
            result.state in _FAILED_PLUGIN_RUNTIME_STATES
            and result.plugin_id not in tolerated_failed_plugin_ids
            for result in runtime.plugin_results
        )
    ):
        raise ValueError
    _require_loaded_identities(runtime, plugin_ids=loaded_plugin_ids)


def _unrelated_failed_plugin_ids(
    runtime: PluginRuntimeLoadingResult,
    *,
    protected_plugin_ids: frozenset[str],
) -> frozenset[str]:
    return frozenset(
        result.plugin_id
        for result in runtime.plugin_results
        if result.state in _FAILED_PLUGIN_RUNTIME_STATES
        and result.plugin_id not in protected_plugin_ids
    )


def _standard_foundation_contributions_are_exact(
    runtime: PluginRuntimeLoadingResult,
    *,
    loaded_plugin_ids: frozenset[str],
) -> bool:
    computer_facets = runtime.computer_provider_runtime_facets
    expected_computer = loaded_plugin_ids & LOCAL_COMPUTER_PLATFORM_PLUGIN_IDS
    if expected_computer:
        try:
            computer = resolve_local_computer_platform()
        except UnsupportedComputerHostPlatform:
            return False
        if (
            expected_computer != {computer.plugin_id}
            or len(computer_facets) != 1
            or computer_facets[0].provider_plugin_id != computer.plugin_id
            or computer_facets[0].provider_id != computer.provider_id
        ):
            return False
    elif computer_facets:
        return False

    resolver_identities = frozenset(
        (resolver.provider_id, resolver.capability_name)
        for resolver in runtime.memory_active_generation_pin_resolvers
        if resolver.provider_plugin_id == _LOCAL_MEMORY_PLUGIN_ID
    )
    if _LOCAL_MEMORY_PLUGIN_ID in loaded_plugin_ids:
        return (
            len(runtime.memory_active_generation_pin_resolvers)
            == len(_LOCAL_MEMORY_RESOLVER_IDENTITIES)
            and resolver_identities == _LOCAL_MEMORY_RESOLVER_IDENTITIES
        )
    return not runtime.memory_active_generation_pin_resolvers


def _matches_loaded_policy_release(
    runtime: PluginRuntimeLoadingResult,
    plugin_id: str,
    *,
    policy: OnboardingProviderPolicy,
    identities: Mapping[str, ActivatedPluginManifestDigest] | None = None,
) -> bool:
    approved = policy.by_plugin_id.get(plugin_id)
    if approved is None:
        return True
    resolved_identities = _activated_identities(runtime) if identities is None else identities
    identity = resolved_identities.get(plugin_id)
    if (
        identity is None
        or identity.manifest_digest != approved.manifest_contract_digest
        or identity.runtime_artifact_revision != approved.runtime_artifact_revision
    ):
        return False
    publication = runtime._publication_metadata
    if type(publication) is RuntimePublicationMetadata and publication.activation_candidates:
        candidates = publication.materialize_activation_candidates(
            plugin_ids=frozenset({plugin_id})
        )
        if not candidates or candidates[0].manifest is None:
            return False
        try:
            verify_approved_onboarding_manifest(
                candidates[0].manifest,
                runtime_artifact_revision=identity.runtime_artifact_revision,
                approved=approved,
                manifest_digest=identity.manifest_digest,
            )
        except OnboardingProviderPolicyError:
            return False
    descriptors = {
        (item.provider_id, item.provider_plugin_id, item.capability_name)
        for item in runtime.active_capabilities.descriptors()
        if item.provider_plugin_id == plugin_id
    }
    expected = approved.definition
    if expected.model_provider_id is not None:
        if (expected.model_provider_id, plugin_id, "model.infer") not in descriptors:
            return False
        if not any(
            authority.provider_id == expected.model_provider_id
            and authority.provider_plugin_id == plugin_id
            and authority.connection_type_id == expected.connection_type_id
            for authority in runtime.model_inference_authorities
        ):
            return False
    if expected.embedding_provider_id is not None:
        if (expected.embedding_provider_id, plugin_id, "model.embed") not in descriptors:
            return False
        if not any(
            authority.provider_id == expected.embedding_provider_id
            and authority.provider_plugin_id == plugin_id
            and authority.connection_type_id == expected.connection_type_id
            for authority in runtime.model_embedding_authorities
        ):
            return False
    return True


def _require_loaded_identities(
    runtime: PluginRuntimeLoadingResult,
    *,
    plugin_ids: frozenset[str],
) -> None:
    policy = onboarding_provider_policy()
    identities = _activated_identities(runtime)
    for plugin_id in plugin_ids:
        if plugin_id not in identities or identities[plugin_id].runtime_artifact_revision is None:
            raise ValueError
        if plugin_id in policy.by_plugin_id and not _matches_loaded_policy_release(
            runtime,
            plugin_id,
            policy=policy,
            identities=identities,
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


def _require_retained_contributions(
    *,
    current: PluginRuntimeLoadingResult,
    candidate: PluginRuntimeLoadingResult,
    retained_plugin_ids: frozenset[str],
) -> None:
    if any(
        _plugin_contribution_projection(current, plugin_id)
        != _plugin_contribution_projection(candidate, plugin_id)
        for plugin_id in retained_plugin_ids
    ):
        raise ValueError


def _plugin_contribution_projection(
    runtime: PluginRuntimeLoadingResult,
    plugin_id: str,
) -> tuple[object, ...]:
    load_results = tuple(
        result
        for result in runtime.plugin_results
        if result.plugin_id == plugin_id and result.state is PluginRuntimeLoadState.LOADED
    )
    if len(load_results) != 1 or not runtime.active_capabilities.has_plugin(plugin_id):
        raise ValueError
    load_result = load_results[0]
    return (
        runtime.active_capabilities.required_by_plugin(plugin_id),
        _sorted_projection(
            runtime.active_capabilities.descriptors(),
            plugin_id=plugin_id,
            field_names=(
                "provider_id",
                "provider_plugin_id",
                "capability_name",
                "risk_class",
            ),
        ),
        (
            tuple(load_result.provider_ids),
            tuple(load_result.provider_handler_ids),
            _sidecar_projection(load_result.provider_contract_sidecars),
        ),
        _sorted_projection(
            runtime.provider_handlers,
            plugin_id=plugin_id,
            field_names=(
                "provider_id",
                "provider_plugin_id",
                "capability_name",
                "accepts_context",
            ),
        ),
        _sidecar_projection(
            sidecar
            for sidecar in runtime.provider_contract_sidecars
            if sidecar.provider_plugin_id == plugin_id
        ),
        _sorted_projection(
            runtime.model_inference_authorities,
            plugin_id=plugin_id,
            field_names=(
                "provider_id",
                "provider_plugin_id",
                "provider_class",
                "data_egress_class",
                "connection_type_id",
            ),
        ),
        _sorted_projection(
            runtime.model_embedding_authorities,
            plugin_id=plugin_id,
            field_names=(
                "provider_id",
                "provider_plugin_id",
                "provider_class",
                "data_egress_class",
                "connection_type_id",
            ),
        ),
        _sorted_projection(
            runtime.agent_tool_authorities,
            plugin_id=plugin_id,
            field_names=(
                "provider_id",
                "provider_plugin_id",
                "capability_name",
                "provider_class",
                "data_egress_class",
                "connection_type_id",
            ),
        ),
        _resolver_projection(runtime.model_provider_option_resolvers, plugin_id),
        _resolver_projection(runtime.model_provider_account_catalog_resolvers, plugin_id),
        _resolver_projection(runtime.agent_tool_provider_option_resolvers, plugin_id),
        _sorted_projection(
            runtime.model_inference_downstream_requirements,
            plugin_id=plugin_id,
            field_names=(
                "provider_id",
                "provider_plugin_id",
                "execution_profile",
                "role",
                "capability_name",
                "required",
            ),
        ),
        _requirement_projection(runtime.agent_run_model_requirements, plugin_id),
        _requirement_projection(runtime.agent_run_memory_aware_requirements, plugin_id),
        _resolver_projection(runtime.memory_active_generation_pin_resolvers, plugin_id),
        _sorted_projection(
            runtime.model_embedding_runtime_artifact_facets,
            plugin_id=plugin_id,
            field_names=(
                "provider_id",
                "provider_plugin_id",
                "capability_name",
                "activated_manifest_digest",
                "runtime_artifact_revision",
                "provider_artifact_digest",
                "artifact_paths",
            ),
        ),
        _relevance_provider_facet_projection(
            runtime.relevance_provider_runtime_facets,
            plugin_id,
        ),
        _relevance_projection_planner_facet_projection(
            runtime.relevance_host_projection_planner_runtime_facets,
            plugin_id,
        ),
        _relevance_projection_worker_facet_projection(
            runtime.relevance_projection_worker_runtime_facets,
            plugin_id,
        ),
        _relevance_authority_local_readiness_facet_projection(
            runtime.relevance_authority_local_readiness_runtime_facets,
            plugin_id,
        ),
        _worker_facet_projection(runtime.agent_run_sequential_worker_facets, plugin_id),
        _computer_facet_projection(runtime.computer_provider_runtime_facets, plugin_id),
    )


_PROVIDER_REF_FIELDS = ("provider_id", "provider_plugin_id", "capability_name")
_SIDECAR_FIELDS = (
    "provider_id",
    "provider_plugin_id",
    "capability_name",
    "activated_manifest_digest",
    "runtime_artifact_revision",
    "steward_plugin_id",
    "contract_id",
    "contract_digest",
)


def _resolver_projection(values: Iterable[object], plugin_id: str) -> tuple[object, ...]:
    return _sorted_projection(values, plugin_id=plugin_id, field_names=_PROVIDER_REF_FIELDS)


def _requirement_projection(values: Iterable[object], plugin_id: str) -> tuple[object, ...]:
    return tuple(
        sorted(
            (
                item.provider_id,
                item.provider_plugin_id,
                _closed_projection_value(item.payload),
            )
            for item in values
            if item.provider_plugin_id == plugin_id
        )
    )


def _route_support_projection(support: object) -> tuple[object, ...]:
    return (
        support.authority_kind,
        support.route_kind.value,
        support.query_mode.value,
        support.provider_class,
        support.connection_type_id,
        support.destination_id,
        support.data_egress_class,
        support.host_vector_space_digests,
    )


def _worker_facet_projection(values: Iterable[object], plugin_id: str) -> tuple[object, ...]:
    projected = []
    for facet in values:
        if facet.provider_plugin_id != plugin_id:
            continue
        recipe = facet.worker_launch_recipe
        projected.append(
            (
                _provider_projection(facet.provider),
                _closed_projection_value(facet.runtime_requirement.payload),
                (
                    recipe.provider_id,
                    recipe.provider_plugin_id,
                    recipe.execution_profile,
                    recipe.activated_manifest_digest,
                    recipe.runtime_artifact_revision,
                    recipe.runtime_artifact_paths,
                    recipe.staged_module_name,
                    recipe.handler_name,
                ),
                _value_projection(facet.handler_registration, _PROVIDER_REF_FIELDS),
            )
        )
    return tuple(sorted(projected))


def _relevance_provider_facet_projection(
    values: Iterable[object],
    plugin_id: str,
) -> tuple[object, ...]:
    projected = []
    for facet in values:
        if facet.provider_plugin_id != plugin_id:
            continue
        projected.append(
            (
                _provider_projection(facet.provider),
                facet.provider_plugin_version,
                facet.activated_manifest_digest,
                facet.runtime_artifact_revision,
                facet.provider_artifact_digest,
                tuple(facet.artifact_paths),
                _value_projection(facet.contract_sidecar, _SIDECAR_FIELDS),
                tuple(
                    (
                        support.authority_kind,
                        support.route_kind.value,
                        support.query_mode.value,
                        support.connection_type_id,
                        support.destination_id,
                        support.data_egress_class,
                        support.host_vector_space_digests,
                    )
                    for support in facet.route_supports
                ),
            )
        )
    return tuple(sorted(projected))


def _relevance_projection_worker_facet_projection(
    values: Iterable[object],
    plugin_id: str,
) -> tuple[object, ...]:
    return tuple(
        sorted(
            (
                _provider_projection(facet.provider),
                facet.worker_facet_id,
                facet.provider_plugin_version,
                facet.activated_manifest_digest,
                facet.runtime_artifact_revision,
                facet.provider_artifact_digest,
                tuple(facet.artifact_paths),
                _route_support_projection(facet.route_support),
            )
            for facet in values
            if facet.provider_plugin_id == plugin_id
        )
    )


def _relevance_projection_planner_facet_projection(
    values: Iterable[object],
    plugin_id: str,
) -> tuple[object, ...]:
    return tuple(
        sorted(
            (
                _provider_projection(facet.provider),
                facet.facet_id,
                facet.provider_plugin_version,
                facet.activated_manifest_digest,
                facet.runtime_artifact_revision,
                facet.provider_artifact_digest,
                tuple(facet.artifact_paths),
                facet.route_support_digest,
                _route_support_projection(facet.route_support),
            )
            for facet in values
            if facet.provider_plugin_id == plugin_id
        )
    )


def _relevance_authority_local_readiness_facet_projection(
    values: Iterable[object],
    plugin_id: str,
) -> tuple[object, ...]:
    return tuple(
        sorted(
            (
                _provider_projection(facet.provider),
                facet.facet_id,
                facet.corpus_id,
                facet.provider_plugin_version,
                facet.activated_manifest_digest,
                facet.runtime_artifact_revision,
                facet.provider_artifact_digest,
                tuple(facet.artifact_paths),
                _route_support_projection(facet.route_support),
            )
            for facet in values
            if facet.provider_plugin_id == plugin_id
        )
    )


def _computer_facet_projection(values: Iterable[object], plugin_id: str) -> tuple[object, ...]:
    projected = []
    for facet in values:
        if facet.provider_plugin_id != plugin_id:
            continue
        handler = facet.handler_registration
        projected.append(
            (
                _provider_projection(facet.provider),
                facet.activated_manifest_digest,
                facet.runtime_artifact_revision,
                _value_projection(facet.contract_sidecar, _SIDECAR_FIELDS),
                _value_projection(facet.resource_resolver, _PROVIDER_REF_FIELDS),
                None if handler is None else _value_projection(handler, _PROVIDER_REF_FIELDS),
                _computer_recipe_projection(facet.supervisor_launch_recipe),
            )
        )
    return tuple(sorted(projected))


def _computer_recipe_projection(recipe: object | None) -> object:
    if recipe is None:
        return None
    return _value_projection(
        recipe,
        (
            "provider_id",
            "provider_plugin_id",
            "capability_name",
            "activated_manifest_digest",
            "runtime_artifact_revision",
            "runtime_artifact_paths",
            "runtime_entrypoint",
            "steward_plugin_id",
            "contract_id",
            "contract_digest",
        ),
    )


def _sidecar_projection(values: Iterable[object]) -> tuple[object, ...]:
    return tuple(sorted(_value_projection(item, _SIDECAR_FIELDS) for item in values))


def _provider_projection(value: object) -> tuple[object, ...]:
    return _value_projection(
        value,
        ("provider_id", "provider_plugin_id", "capability_name", "risk_class"),
    )


def _sorted_projection(
    values: Iterable[object],
    *,
    plugin_id: str,
    field_names: tuple[str, ...],
) -> tuple[object, ...]:
    return tuple(
        sorted(
            _value_projection(item, field_names)
            for item in values
            if item.provider_plugin_id == plugin_id
        )
    )


def _value_projection(value: object, field_names: tuple[str, ...]) -> tuple[object, ...]:
    return tuple(_closed_projection_value(getattr(value, name)) for name in field_names)


def _closed_projection_value(value: object) -> object:
    if value is None or type(value) in {str, bool, int}:
        return value
    if hasattr(value, "value") and type(value.value) is str:
        return value.value
    if isinstance(value, Mapping):
        if any(type(key) is not str for key in value):
            raise ValueError
        return tuple(sorted((key, _closed_projection_value(item)) for key, item in value.items()))
    if isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray):
        return tuple(_closed_projection_value(item) for item in value)
    raise ValueError
