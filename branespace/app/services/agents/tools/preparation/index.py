"""Bounded, generation-owned prepared configuration; never an authority cache."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path
from threading import Condition, RLock, get_ident
from typing import Protocol
from weakref import WeakSet

from .changes import ProfilePreparationChangeTracker


class ProfilePreparationStale(RuntimeError):
    """The caller must acquire a new configuration, without replaying effects."""


class _Configuration(Protocol):
    dependency_keys: frozenset[tuple[str, str]]

    def require_integrity(self) -> None: ...


class ProfilePreparationLease:
    """Invalidation custody for one immutable, published configuration."""

    __slots__ = (
        "_owner",
        "_dependencies",
        "_published",
        "_invalid",
        "_configuration",
        "__weakref__",
    )

    def __init__(self, owner: ProfilePreparationIndex) -> None:
        self._owner = owner
        self._dependencies: frozenset[tuple[str, str]] = frozenset()
        self._published = False
        self._invalid = False
        self._configuration: object | None = None

    def require_current(self) -> None:
        self._owner._require_lease(self)

    def require_configuration(self, configuration: object) -> None:
        self._owner._require_lease(self, configuration=configuration)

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
            with self._condition:
                self._observe()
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
                lease.require_current()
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
            with self._condition:
                self._observe()
                try:
                    changes = self._tracker.changes_since(frontier)
                except Exception:
                    self._invalidate_all()
                    raise ProfilePreparationStale(
                        "profile_preparation_changes_unavailable"
                    ) from None
                if changes.affects(dependencies):
                    raise ProfilePreparationStale("profile_preparation_changed_during_build")
                # Incorporate the final read before publication. A later commit
                # is seen by the next lease check, including the returning one.
                self._apply(changes)
                lease._dependencies = dependencies
                lease._configuration = configuration
                lease._published = True
                self._leases.add(lease)
                for dependency in dependencies:
                    self._dependents.setdefault(dependency, WeakSet()).add(lease)
                self._entries[key] = (configuration, lease)
                while len(self._entries) > self._capacity:
                    self._entries.popitem(last=False)
            lease.require_current()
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
        with self._condition:
            self._observe()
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

    def _observe(self) -> None:
        try:
            if self._closed or self._is_current() is not True:
                self.close()
                raise ProfilePreparationStale("profile_preparation_owner_closed")
            if self._cursor is None:
                self._cursor = self._tracker.acquire_snapshot()
            else:
                self._apply(self._tracker.changes_since(self._cursor))
        except Exception:
            # A failed observation cannot later resurrect an earlier lease.
            self._invalidate_all()
            raise ProfilePreparationStale("profile_preparation_changes_unavailable") from None

    def _invalidate_all(self) -> None:
        for lease in self._leases:
            lease._invalid = True
        self._entries.clear()

    def _apply(self, changes) -> None:
        if changes.invalidate_all:
            self._invalidate_all()
        else:
            for dependency in changes.changed_keys:
                for lease in self._dependents.get(dependency, ()):
                    lease._invalid = True
        self._cursor = changes.cursor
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
