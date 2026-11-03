"""One local source/activation read for the callback-free OAuth input join."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from branespace.app.runtime.plugins.sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.app.services.extensions.management.activated_contracts.queries import (
    _session_activation_facts,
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
    """Read anew inside the caller's snapshot; never retain across joins or callbacks."""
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
        lifecycle, lifecycle_error, statuses, activation_error = _session_activation_facts(
            storage_session
        )
    else:
        # A host-owned storage phase supplied exact lifecycle/activation facts;
        # this join still validates them against the borrowed loaded releases.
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
        lifecycle_error = activation_error = None
    if (
        lifecycle_error is not None
        or activation_error is not None
        or discovery.errors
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
