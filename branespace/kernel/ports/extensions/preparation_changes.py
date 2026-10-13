"""Committed configuration observations for preparation and runtime publication."""

from typing import Protocol, runtime_checkable

from branespace.kernel.domain.extensions.preparation_changes import (
    ProfilePreparationChangeCursor,
    ProfilePreparationChanges,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.substrate.transactions import TransactionScope


class ProfilePreparationChangeQuery(Protocol):
    def require_runtime_current(
        self, cursor: ProfilePreparationChangeCursor, *, scope: TransactionScope
    ) -> None:
        """Fence a loaded publication under its writer; never mint a cursor."""
        ...

    def read(
        self,
        *,
        cursor: ProfilePreparationChangeCursor | None = None,
        max_events: int = 512,
        runtime_only: bool = False,
        scope: TransactionScope | None = None,
    ) -> ProfilePreparationChanges:
        """Read in the caller's snapshot, or join its exact supplied writer scope."""
        ...


@runtime_checkable
class ProfilePreparationChangeReader(Protocol):
    def read(
        self,
        *,
        cursor: ProfilePreparationChangeCursor | None = None,
        max_events: int = 512,
        runtime_only: bool = False,
    ) -> ProfilePreparationChanges: ...

    def read_runtime_history(
        self,
        *,
        cursor: ProfilePreparationChangeCursor,
        event_types: tuple[str, ...],
        event_source: str,
        plugin_id: str,
        current_manifest_digest: str,
        limit: int,
        include_scoped: bool = False,
        current_fallback_runtime_artifact_revision: str | None = None,
    ) -> tuple[Event, ...]: ...

    def close(self) -> None: ...
