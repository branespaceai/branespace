"""One local source/activation read for the callback-free OAuth input join."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from branespace.app.runtime.plugins.sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.ports.extensions.plugins import PluginActivationCurrentFacts
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
    currently_activated_plugin_manifests,
)
from branespace.kernel.services.extensions.plugins.activation import (
    PluginActivationStatus,
    activation_statuses_from_events,
)


@dataclass(frozen=True, slots=True, repr=False)
class _OAuthSourceObservation:
    activated_plugins: tuple[ActivatedPluginManifest, ...]
    activation_statuses: Mapping[str, PluginActivationStatus]
    participant: object


def _observe_oauth_sources(
    *,
    home,
    plugin_source_roots,
    database=None,
    storage_session,
    _source_inputs=None,
    _activation_facts=None,
):
    """Bind a new join to this session; only proven canonical facts may be reused."""
    resolve_home(home)
    if database is not None:
        raise ValueError("oauth_source_unavailable")
    if _source_inputs is None:
        discovery = discover_source_plugins(tuple(plugin_source_roots))
        candidates = discover_activation_manifest_candidates(discovery)
    else:
        # Borrowed loaded-release declarations only. Activation and all current
        # source/connection/registration records still join in this snapshot.
        discovery, candidates = _source_inputs
    if _activation_facts is None:
        # Only these already borrowed declarations can contribute to this
        # join. Unrelated installed plugins cannot become source candidates.
        candidates = tuple(candidates)
        plugin_ids = tuple(sorted({candidate.plugin_id for candidate in candidates}))
        observed = getattr(storage_session.lifecycle, "observed_activation_facts", None)
        _activation_facts = (
            storage_session.lifecycle.current_activation_facts(plugin_ids=plugin_ids)
            if observed is None else observed(storage_session=storage_session, plugin_ids=plugin_ids)
        )
    # A host-owned storage phase may also supply the exact current facts.
    # Either acquisition still joins them to the borrowed loaded releases.
    if type(_activation_facts) is not tuple or any(
        type(item) is not PluginActivationCurrentFacts for item in _activation_facts
    ):
        raise ValueError("oauth_source_unavailable")
    lifecycle = tuple(item.lifecycle for item in _activation_facts)
    if len({item.plugin_id for item in lifecycle}) != len(lifecycle):
        raise ValueError("oauth_source_unavailable")
    statuses = activation_statuses_from_events(
        item.activation_event for item in _activation_facts if item.activation_event is not None
    )
    if (
        discovery.errors
        or discovery.conflicts
    ):
        raise ValueError("oauth_source_unavailable")
    activated = currently_activated_plugin_manifests(
        lifecycle_records=lifecycle,
        activation_candidates=candidates,
        activation_statuses=statuses,
    )
    return _OAuthSourceObservation(
        activated,
        MappingProxyType(dict(statuses)),
        storage_session,
    )
