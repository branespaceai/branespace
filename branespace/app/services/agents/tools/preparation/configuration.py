"""Owned immutable Profile configuration and its explicit uncached fallback."""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from types import FunctionType as _FunctionType
from typing import NamedTuple

from branespace.app.services.extensions.runtime import MountedPluginRuntime

from .index import ProfilePreparationLease
from .snapshot import _ProfileMetadataCacheIneligible, _ProfileMetadataSnapshot


class FunctionToolProfileUnavailable(RuntimeError):
    """Fixed, content-free pre-effect failure; never an effect settlement."""


class FunctionToolProfileConfigurationChanged(FunctionToolProfileUnavailable):
    """A captured configuration was invalidated or its detached values changed."""


class _PreparedFunctionToolConfiguration(NamedTuple):
    """Immutable configured values; no Run, permission verdict or readiness lease."""

    metadata: object
    dependency_keys: frozenset[tuple[str, str]]
    lease: ProfilePreparationLease

    def __repr__(self):
        return "<prepared Profile configuration>"

    @property
    def cacheable(self) -> bool:
        return type(self.metadata) is _ProfileMetadataSnapshot

    def require_integrity(self) -> None:
        if type(self.metadata) not in (_ProfileMetadataSnapshot, _UncachedProfileMetadata):
            raise FunctionToolProfileUnavailable("function_tool_profile_unavailable")
        self.metadata.require_integrity()

    def require_profile(self, profile) -> None:
        if type(self.metadata) not in (_ProfileMetadataSnapshot, _UncachedProfileMetadata):
            raise FunctionToolProfileUnavailable("function_tool_profile_unavailable")
        if type(self.metadata) is _UncachedProfileMetadata:
            # The fallback can re-enter provider preparation and still needs
            # independent observations on both sides of those callbacks.
            self.lease.require_configuration(self)
        self._require_profile_matches(profile)
        # A cached metadata comparison is pure and bounded. Observe committed
        # dependencies once after it, instead of opening two identical snapshots
        # with no intervening callback or effect.
        self.lease.require_configuration(self)

    def _require_profile_matches(self, profile):
        try:
            self.metadata.require_matches(
                profile.record,
                profile.agent,
                profile.worker_settings,
                profile.computer_resource_reference,
                profile.image_generation,
                profile.web_search,
                profile.projections,
                profile._manifests,
            )
        except Exception:
            # Consumer DTOs are detached; a forged consumer cannot poison the
            # immutable configuration or another Run's copies.
            raise FunctionToolProfileConfigurationChanged("function_tool_profile_stale") from None

    @contextmanager
    def observe_profile_in_storage(self, profile, session, *, scope):
        """One explicit observation for the caller's host metadata validation.

        The caller keeps its native operation. No provisional frontier or
        invalidation is published, and no observation escapes this context.
        """
        publication = profile.agent.generation._publication_metadata
        if publication is None or publication.history != session.admitted_history:
            raise FunctionToolProfileUnavailable("function_tool_profile_unavailable")
        if scope is None:
            session.require_coherent_read()
        else:
            session.require_participant_lifetime(scope)
        if not self.cacheable:
            # Uncached preparation can call providers. Keep its existing fresh
            # observations; it cannot participate in the pure metadata contract.
            self.require_profile(profile)
            yield
            self.require_profile(profile)
        else:
            observation = self.capture_profile_observation(profile)
            try:
                changes = session.preparation_changes.read(cursor=observation.cursor, scope=scope)
            except BaseException:
                self.lease.fail_observation(observation)
                raise
            self.lease.reconcile_observation(observation, changes, publish=False)
            yield
            self.lease.require_local_configuration(self)
            self._require_profile_matches(profile)
        if scope is None:
            session.require_coherent_read()
        else:
            session.require_participant_lifetime(scope)

    def capture_profile_observation(self, profile):
        if type(self.metadata) is not _ProfileMetadataSnapshot:
            raise _ProfileMetadataCacheIneligible
        self._require_profile_matches(profile)
        return self.lease.capture_observation(self)

    def reconcile_profile_observation(self, profile, observation, changes):
        self.lease.reconcile_observation(observation, changes)
        if type(self.metadata) is not _ProfileMetadataSnapshot:
            raise _ProfileMetadataCacheIneligible
        self._require_profile_matches(profile)


class _UncachedProfileMetadata(NamedTuple):
    home: Path
    roots: tuple[Path, ...]
    mounted: MountedPluginRuntime
    preset_id: str
    revision: str

    def __repr__(self):
        return "<uncached Profile configuration>"

    def require_integrity(self):
        if type(self.mounted) is not MountedPluginRuntime:
            raise FunctionToolProfileUnavailable("function_tool_profile_unavailable")

    def materialize(self):
        from .profile import _configuration_values

        values, _ = _configuration_values(
            self.home, self.roots, self.mounted, self.preset_id, self.revision
        )
        return values

    def require_matches(self, *values):
        from branespace.app.services.agents.runs.sequential.memory.preparation.outer_values import (
            _worker_recipe_identity,
        )

        current = self.materialize()
        if len(values) != 8 or current != values:
            raise FunctionToolProfileConfigurationChanged("function_tool_profile_stale")
        old_agent, fresh_agent = values[1], current[1]
        if (
            fresh_agent.generation is not old_agent.generation
            or fresh_agent.worker_recipe is not old_agent.worker_recipe
            or fresh_agent.model.handler is not old_agent.model.handler
            or fresh_agent.role.facet is not old_agent.role.facet
            or fresh_agent.role.handler_registration is not old_agent.role.handler_registration
            or _worker_recipe_identity(fresh_agent.role.worker_recipe_snapshot)
            != _worker_recipe_identity(old_agent.role.worker_recipe_snapshot)
            or any(
                fresh.handler is not old.handler
                for fresh, old in zip(current[6], values[6], strict=True)
            )
            or any(
                fresh is not None and fresh.resolved.handler is not old.resolved.handler
                for fresh, old in zip(current[4:6], values[4:6], strict=True)
            )
        ):
            raise FunctionToolProfileConfigurationChanged("function_tool_profile_stale")


_TRANSFER_DISPATCH = tuple(
    (name, descriptor) for name, descriptor in _PreparedFunctionToolConfiguration.__dict__.items()
    if isinstance(descriptor, (_FunctionType, staticmethod, classmethod, property)))
