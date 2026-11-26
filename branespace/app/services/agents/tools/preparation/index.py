"""Bounded, generation-owned prepared configuration; never an authority cache."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable
from contextlib import contextmanager
from functools import partial
from inspect import getattr_static
from pathlib import Path
from threading import Condition, RLock, get_ident
from types import FunctionType
from typing import Protocol
from weakref import WeakSet

from branespace.kernel.ports.substrate.transactions import TransactionAdmissionBusy

from .changes import (
    ProfilePreparationChangeCursor,
    ProfilePreparationChanges,
    ProfilePreparationChangeTracker,
)


class ProfilePreparationStale(RuntimeError):
    """The caller must acquire a new configuration, without replaying effects."""


class _Configuration(Protocol):
    dependency_keys: frozenset[tuple[str, str]]

    def require_integrity(self) -> None: ...


class _ProfilePreparationObservation:
    """One host observation request; no permission or currentness outcome.

    Only cursor/dependency values cross the storage boundary. The lease and
    configuration references remain with the host until post-cleanup settlement.
    """

    __slots__ = ("_lease", "_configuration", "_cursor", "_dependencies", "_consumed")

    def __init__(self, lease, configuration, cursor):
        self._lease, self._configuration = lease, configuration
        self._cursor, self._dependencies = cursor, lease._dependencies
        self._consumed = False

    @property
    def cursor(self):
        return self._cursor

    @property
    def dependency_keys(self):
        return self._dependencies


class ProfilePreparationLease:
    """Invalidation custody for one immutable, published configuration."""

    __slots__ = (
        "_owner",
        "_dependencies",
        "_published",
        "_invalid",
        "_configuration",
        "_publication_cursor",
        "__weakref__",
    )

    def __init__(self, owner: ProfilePreparationIndex) -> None:
        self._owner = owner
        self._dependencies: frozenset[tuple[str, str]] = frozenset()
        self._published = False
        self._invalid = False
        self._configuration: object | None = None
        self._publication_cursor: ProfilePreparationChangeCursor | None = None

    def require_current(self) -> None:
        self._owner._require_lease(self)

    def require_configuration(self, configuration: object) -> None:
        self._owner._require_lease(self, configuration=configuration)

    def capture_observation(self, configuration: object):
        """Capture before native acquisition, without observing the database."""
        return self._owner._capture_observation(self, configuration)

    def capture_storage_observation(self, configuration: object):
        """Validate an already-open snapshot from this configuration's publication."""
        return self._owner._capture_observation(self, configuration, in_storage=True)

    def reconcile_observation(self, observation, changes, *, publish=True):
        """Publish completed reads; validate provisional facts without retaining them."""
        self._owner._reconcile_observation(self, observation, changes, publish=publish)

    def require_local_configuration(self, configuration):
        """Recheck the local generation/lease after pure operation participants."""
        with self._owner._condition:
            self._owner._require_observation_generation()
            self._owner._require_lease_identity(self, configuration)

    def fail_observation(self, observation):
        """Indeterminate evidence retires the old configuration."""
        self._owner._fail_observation(self, observation)

    def discard_unstarted_observation(self, observation):
        """Consume a refused acquisition without publishing any currentness evidence."""
        with self._owner._condition:
            self._owner._consume_observation(self, observation)

    def invalidate(self) -> None:
        with self._owner._condition:
            self._invalid = True


class ProfilePreparationIndex:
    """Compile once per key and dependency frontier, with one build in flight.

    The owner retains only bounded configuration entries. Live preparations may
    retain a lease after eviction; weak dependency sets still invalidate those
    leases without retaining their Run or configuration. No callback executes
    while the index lock is held, except the host's generation identity read.
    """

    def __init__(
        self,
        home: Path,
        *,
        is_current: Callable[[], bool],
        capacity: int = 64,
        storage_provider=None,
    ) -> None:
        if type(capacity) is not int or not 1 <= capacity <= 256:
            raise ValueError("profile_preparation_capacity_invalid")
        self._tracker = ProfilePreparationChangeTracker(home, storage_provider=storage_provider)
        self._is_current = is_current
        self._capacity = capacity
        self._condition = Condition(RLock())
        self._cursor = None
        self._closed = False
        self._entries: OrderedDict[
            tuple[str, str], tuple[_Configuration, ProfilePreparationLease]
        ] = OrderedDict()
        self._building: dict[tuple[str, str], int] = {}
        self._leases: WeakSet[ProfilePreparationLease] = WeakSet()
        self._dependents: dict[tuple[str, str], WeakSet[ProfilePreparationLease]] = {}

    def configuration_candidate(self, preset_id, revision):
        """Return local configuration for validation in the caller's own read.

        This is not a currentness answer. The caller may only materialize inert
        metadata before checking the lease against its new storage snapshot.
        """
        with self._condition:
            self._require_observation_generation()
            entry = self._entries.get((preset_id, revision))
            if entry is None or entry[1]._invalid:
                return None
            configuration, lease = entry
            self._entries.move_to_end((preset_id, revision))
        try:
            configuration.require_integrity()
            lease.require_local_configuration(configuration)
        except Exception:
            lease.invalidate()
            raise ProfilePreparationStale("profile_preparation_stale") from None
        return configuration

    def get_or_prepare[T: _Configuration](
        self,
        preset_id: str,
        revision: str,
        prepare: Callable[[ProfilePreparationLease], T],
    ) -> T:
        if type(preset_id) is not str or not preset_id or type(revision) is not str or not revision:
            raise ValueError("profile_preparation_key_invalid")
        key = (preset_id, revision)
        while True:
            with self._observed():
                entry = self._entries.get(key)
                if entry is not None and entry[1]._invalid:
                    del self._entries[key]
                    entry = None
                if entry is not None:
                    self._entries.move_to_end(key)
                    configuration, lease = entry
                    break
                building_thread = self._building.get(key)
                if building_thread is not None:
                    if building_thread == get_ident():
                        raise ProfilePreparationStale("profile_preparation_recursive")
                    self._condition.wait()
                    continue
                self._building[key] = get_ident()
                frontier = self._cursor
                lease = ProfilePreparationLease(self)
                configuration = None
                break
        if configuration is not None:
            try:
                configuration.require_integrity()
                # The immediately preceding observation already reconciled this
                # host-only stage; integrity inspection performs no effect.
                lease.require_local_configuration(configuration)
            except Exception:
                lease.invalidate()
                raise ProfilePreparationStale("profile_preparation_stale") from None
            return configuration
        try:
            configuration = prepare(lease)
            configuration.require_integrity()
            dependencies = configuration.dependency_keys
            if type(dependencies) is not frozenset or ("profile", preset_id) not in dependencies:
                raise ValueError("profile_preparation_dependencies_invalid")
            with self._observed(build_frontier=frontier, dependencies=dependencies):
                lease._dependencies = dependencies
                lease._configuration = configuration
                lease._publication_cursor = self._cursor
                lease._published = True
                self._leases.add(lease)
                for dependency in dependencies:
                    self._dependents.setdefault(dependency, WeakSet()).add(lease)
                self._entries[key] = (configuration, lease)
                while len(self._entries) > self._capacity:
                    self._entries.popitem(last=False)
            lease.require_local_configuration(configuration)
            return configuration
        except Exception:
            lease.invalidate()
            raise
        finally:
            with self._condition:
                self._building.pop(key, None)
                self._condition.notify_all()

    def _require_lease(
        self, lease: ProfilePreparationLease, *, configuration: object | None = None
    ) -> None:
        with self._observed():
            self._require_lease_identity(lease, configuration)

    def _require_lease_identity(self, lease, configuration):
        if (
            type(lease) is not ProfilePreparationLease
            or lease._owner is not self
            or lease not in self._leases
            or not lease._published
            or lease._invalid
            or configuration is not None
            and lease._configuration is not configuration
        ):
            raise ProfilePreparationStale("profile_preparation_stale")

    def _require_observation_generation(self):
        try:
            if self._closed or self._is_current() is not True:
                self.close()
                raise ProfilePreparationStale("profile_preparation_owner_closed")
        except Exception:
            self._invalidate_all()
            raise ProfilePreparationStale("profile_preparation_changes_unavailable") from None

    def _capture_observation(self, lease, configuration, *, in_storage=False):
        with self._condition:
            self._require_observation_generation()
            self._require_lease_identity(lease, configuration)
            # A caller-owned snapshot may predate another reader's latest
            # observation. Publication is an immutable baseline known to have
            # validated this configuration, not a retained authority verdict.
            cursor = lease._publication_cursor if in_storage else self._cursor
            if type(cursor) is not ProfilePreparationChangeCursor:
                raise ProfilePreparationStale("profile_preparation_changes_unavailable")
            return _ProfilePreparationObservation(lease, configuration, cursor)

    def _consume_observation(self, lease, observation):
        if (
            type(observation) is not _ProfilePreparationObservation
            or observation._lease is not lease
            or lease._owner is not self
            or observation._consumed
        ):
            raise ProfilePreparationStale("profile_preparation_observation_invalid")
        observation._consumed = True
        self._require_observation_generation()
        self._require_lease_identity(lease, observation._configuration)

    def _reconcile_observation(self, lease, observation, changes, *, publish=True):
        with self._condition:
            self._consume_observation(lease, observation)
            try:
                if type(changes) is not ProfilePreparationChanges or type(publish) is not bool:
                    raise ValueError
                prior, current, shared = observation.cursor, changes.cursor, self._cursor
                if (
                    type(current) is not ProfilePreparationChangeCursor
                    or (current.store_id, current.history_id) != (prior.store_id, prior.history_id)
                    or (shared.store_id, shared.history_id) != (prior.store_id, prior.history_id)
                    or current.sequence < prior.sequence
                    or current.sequence == prior.sequence
                    and current != prior
                    or current.sequence == shared.sequence
                    and current != shared
                ):
                    raise ValueError
                affected = changes.affects(observation.dependency_keys)
                if publish:
                    self._apply_invalidations(changes)
                # A newer observation may have reconciled while this acquisition
                # was running. Its frontier and sticky invalidations survive.
                if publish and current.sequence > shared.sequence:
                    self._cursor = current
            except Exception:
                if publish:
                    self._invalidate_all()
                raise ProfilePreparationStale("profile_preparation_changes_unavailable") from None
            if not publish and affected:
                raise ProfilePreparationStale("profile_preparation_stale")
            self._require_lease_identity(lease, observation._configuration)

    def _fail_observation(self, lease, observation):
        with self._condition:
            self._consume_observation(lease, observation)
            self._invalidate_all()

    @contextmanager
    def _observed(self, *, build_frontier=None, dependencies=None):
        """Read outside the index lock, then reconcile and publish under it."""
        while True:
            with self._condition:
                self._require_observation_generation()
                previous = self._cursor
            try:
                if previous is None:
                    current, changes = self._tracker.acquire_snapshot(), None
                else:
                    changes = self._tracker.changes_since(previous)
                    if (
                        type(changes) is not ProfilePreparationChanges
                        or type(changes.changed_keys) is not frozenset
                    ):
                        raise ValueError("profile_preparation_changes_invalid")
                    changes.affects(changes.changed_keys)
                    current = changes.cursor
                if type(current) is not ProfilePreparationChangeCursor:
                    raise ValueError("profile_preparation_changes_invalid")
                # A build may predate a different caller's fresh observation.
                # Validate the entire build without reapplying historical changes to newer leases.
                build_changes = (
                    self._tracker.changes_since(build_frontier)
                    if build_frontier is not None and build_frontier != previous
                    else changes
                )
            except TransactionAdmissionBusy:
                # Admission refused this reader before it acquired a snapshot.
                # Its caller still owes a fresh check on every later use.
                raise
            except Exception:
                with self._condition:
                    self._invalidate_all()
                raise ProfilePreparationStale("profile_preparation_changes_unavailable") from None
            with self._condition:
                self._require_observation_generation()
                if self._cursor != previous:
                    continue
                if changes is not None:
                    self._apply_invalidations(changes)
                self._cursor = current
                if build_frontier is not None and build_changes.affects(dependencies):
                    raise ProfilePreparationStale("profile_preparation_changed_during_build")
                yield
                return

    def _invalidate_all(self) -> None:
        for lease in self._leases:
            lease._invalid = True
        self._entries.clear()

    def _apply_invalidations(self, changes) -> None:
        if changes.invalidate_all:
            self._invalidate_all()
        else:
            for dependency in changes.changed_keys:
                for lease in self._dependents.get(dependency, ()):
                    lease._invalid = True
        # Discard empty reverse-index buckets after bounded entry churn.
        self._dependents = {key: value for key, value in self._dependents.items() if value}

    def close(self) -> None:
        with self._condition:
            self._closed = True
            for lease in self._leases:
                lease._invalid = True
            self._entries.clear()
            self._dependents.clear()
            try:
                self._tracker.close()
            finally:
                self._condition.notify_all()


_GENERATION_DISPATCH = tuple(
    (
        owner,
        tuple(
            (name, value)
            for name, value in owner.__dict__.items()
            if type(value) is FunctionType or isinstance(value, property)
        ),
    )
    for owner in (ProfilePreparationLease, ProfilePreparationIndex)
)


def original_generation_lease(configuration, mounted, generation):
    """Inspect host callback ownership without invoking a supplied callback.

    This is only eligibility for sharing a native read. Every generation and
    lease check still runs within that read; no currentness verdict is retained.
    """
    from branespace.app.services.agents.tools.authority.binding_observation import (
        _original_dispatch,
        _plain_fields,
    )
    from branespace.app.services.extensions.runtime.mounted.mount import (
        _PROFILE_GENERATION_CURRENT,
        _PROFILE_GENERATION_DISPATCH,
        MountedPluginRuntime,
    )

    lease = configuration.lease
    if not _original_dispatch(
        lease, ProfilePreparationLease, _GENERATION_DISPATCH[0][1]
    ) or not _plain_fields(lease, ("_owner", "_publication_cursor")):
        return False
    index = lease._owner
    if (
        not _original_dispatch(index, ProfilePreparationIndex, _GENERATION_DISPATCH[1][1])
        or not _original_dispatch(mounted, MountedPluginRuntime, _PROFILE_GENERATION_DISPATCH)
        or not _plain_fields(index, ("_is_current", "_condition"))
        or not _plain_fields(mounted, ("_profile_preparations", "_host_identity"))
    ):
        return False
    retained = getattr_static(mounted, "_profile_preparations", None)
    callback = getattr_static(index, "_is_current", None)
    return (
        type(retained) is tuple
        and len(retained) == 2
        and retained[0] is generation
        and retained[1] is index
        and type(callback) is partial
        and callback.func is _PROFILE_GENERATION_CURRENT
        and len(callback.args) == 2
        and callback.args[0] is mounted
        and callback.args[1] is generation
        and not callback.keywords
    )
