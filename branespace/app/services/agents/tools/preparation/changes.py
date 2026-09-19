"""Application-owned configuration frontier for immutable Profile compilation.

The plan owner retains its cursor and dependency keys. This helper retains no
positive eligibility, grant, provider result or mutable preparation. It never
advances a hidden cursor when a caller's compilation fails.
"""

from __future__ import annotations

from pathlib import Path

from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.substrate.events.profile_preparation_changes import (
    ProfilePreparationChangeCursor,
    ProfilePreparationChangeReader,
    ProfilePreparationChanges,
    ProfilePreparationChangesUnavailable,
    ProfilePreparationDependencyKey,
)

__all__ = (
    "ProfilePreparationChangeCursor",
    "ProfilePreparationChanges",
    "ProfilePreparationChangesUnavailable",
    "ProfilePreparationChangeTracker",
    "ProfilePreparationDependencyKey",
)


class ProfilePreparationChangeTracker:
    """Read-only, cross-process invalidation observations for one exact home."""

    def __init__(self, home: Path, *, max_events: int = 512, runtime_only: bool = False) -> None:
        if (
            not isinstance(home, Path)
            or type(max_events) is not int
            or not 1 <= max_events <= 4096
            or type(runtime_only) is not bool
        ):
            raise ValueError("profile_preparation_change_tracker_invalid")
        self._path = database_path(resolve_home(home))
        self._reader = ProfilePreparationChangeReader(self._path)
        self._max_events = max_events
        self._runtime_only = runtime_only

    def acquire_snapshot(self) -> ProfilePreparationChangeCursor:
        """Capture a frontier before compilation; this asserts no plan validity."""
        return self._reader.read(
            max_events=self._max_events, runtime_only=self._runtime_only
        ).cursor

    def changes_since(self, cursor: ProfilePreparationChangeCursor) -> ProfilePreparationChanges:
        """Reconcile before reuse/publication; unavailable means do not reuse."""
        return self._reader.read(
            cursor=cursor,
            max_events=self._max_events,
            runtime_only=self._runtime_only,
        )

    def close(self) -> None:
        """Permanently release this owner's transport after its leases retire."""
        self._reader.close()
