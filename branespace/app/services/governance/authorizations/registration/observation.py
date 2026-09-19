"""One local source/activation read for the callback-free OAuth input join."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from branespace.app.runtime.plugins.sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.app.services.extensions.management.lifecycle.queries import (
    activation_statuses_for_home,
    lifecycle_records_for_home,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
    currently_activated_plugin_manifests,
)
from branespace.kernel.services.extensions.plugins.activation import PluginActivationStatus


@dataclass(frozen=True, slots=True, repr=False)
class _OAuthSourceObservation:
    activated_plugins: tuple[ActivatedPluginManifest, ...]
    activation_statuses: Mapping[str, PluginActivationStatus]


def _observe_oauth_sources(*, home, plugin_source_roots, database, _source_inputs=None):
    """Read anew inside the caller's snapshot; never retain across joins or callbacks."""
    app_home = resolve_home(home)
    if not database_path(app_home).is_file():
        raise ValueError("oauth_source_unavailable")
    if _source_inputs is None:
        discovery = discover_source_plugins(tuple(plugin_source_roots))
        candidates = discover_activation_manifest_candidates(discovery)
    else:
        # Borrowed loaded-release declarations only. Activation and all current
        # source/connection/registration records still join in this snapshot.
        discovery, candidates = _source_inputs
    lifecycle, lifecycle_error = lifecycle_records_for_home(app_home, database=database)
    statuses, activation_error = activation_statuses_for_home(app_home, database=database)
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
    return _OAuthSourceObservation(activated, MappingProxyType(dict(statuses)))
