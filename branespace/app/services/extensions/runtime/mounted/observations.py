"""One fresh publication observation shared by immediate, pure host validators."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path
from threading import get_ident
from typing import TYPE_CHECKING

from branespace.kernel.domain.extensions.preparation_changes import (
    ProfilePreparationChangeCursor,
    ProfilePreparationChanges,
)
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission

if TYPE_CHECKING:
    from ..loading.queries import PluginRuntimeLoadingResult
    from .mount import MountedPluginRuntime


@dataclass(frozen=True, slots=True, repr=False)
class _ObservedRuntimeSources:
    """Publication coordinates and requested declarations, never database authority."""

    source_inputs: tuple | None
    plugin_ids: tuple[str, ...]
    cursor: ProfilePreparationChangeCursor
    history: CoreHistoryAdmission
    _require_local: Callable[[], None]
    _home: Path
    _roots: tuple[Path, ...]
    _mounted: MountedPluginRuntime
    _runtime: PluginRuntimeLoadingResult

    def require_current(self):
        """Check only the live local generation; the phase owns the SQL fence."""
        self._require_local()

    def namespace_observation(self, changes):
        return _RuntimeNamespaceObservation(self, changes)


@contextmanager
def _borrow_published_runtime_sources(
    *,
    home,
    plugin_source_roots,
    mounted_runtime,
    runtime,
    storage_session=None,
    transaction_scope=None,
):
    """Validate inert sources in the caller's cut, without publishing its frontier."""
    from .mounted_currentness import (
        _borrow_independent_runtime_sources,
        _borrow_observed_runtime_sources,
    )

    if storage_session is None:
        if transaction_scope is not None:
            raise ValueError("mounted_runtime_storage_scope_unavailable")
        with _borrow_independent_runtime_sources(
            home=home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            runtime=runtime,
        ) as inputs:
            yield inputs
        return
    with _borrow_observed_runtime_sources(
        home=home,
        plugin_source_roots=plugin_source_roots,
        mounted_runtime=mounted_runtime,
        runtime=runtime,
    ) as observed:
        if storage_session.admitted_history != observed.history:
            raise ValueError("mounted_runtime_history_changed")
        changes = storage_session.preparation_changes.read(
            cursor=observed.cursor,
            runtime_only=True,
            scope=transaction_scope,
        )
        _require_publication_changes(observed.cursor, changes)
        if changes.invalidate_all or changes.changed_keys:
            raise ValueError("mounted_runtime_namespace_changed")
        yield observed.source_inputs


def _require_publication_changes(before, changes):
    if (
        type(before) is not ProfilePreparationChangeCursor
        or type(before.sequence) is not int
        or not 0 <= before.sequence < 2**63
        or type(changes) is not ProfilePreparationChanges
        or type(changes.cursor) is not ProfilePreparationChangeCursor
        or type(changes.invalidate_all) is not bool
        or type(changes.changed_keys) is not frozenset
        or any(
            type(key) is not tuple
            or len(key) != 2
            or any(type(value) is not str or not value for value in key)
            for key in changes.changed_keys
        )
        or changes.reason is not None
        and type(changes.reason) is not str
        or not changes.invalidate_all
        and changes.reason is not None
    ):
        raise ValueError("runtime_observation_unavailable")
    changes.affects(changes.changed_keys)
    after = changes.cursor
    if (
        (after.store_id, after.history_id) != (before.store_id, before.history_id)
        or type(after.sequence) is not int
        or not before.sequence <= after.sequence < 2**63
        or after.sequence == before.sequence
        and after != before
        or after.sequence > 0
        and any(
            type(value) is not str or not value
            for value in (
                after.event_id,
                after.event_type,
                after.event_source,
            )
        )
    ):
        raise ValueError("runtime_observation_unavailable")


def require_observed_namespace_changes(state, selected, *, strict, before, changes):
    """Apply namespace rules without advancing the owner's publication frontier."""
    from .mounted_currentness import (
        _MountedRuntimeNamespaceChanged,
        _MountedRuntimeParticipantChanged,
    )

    _require_publication_changes(before, changes)
    state._require_participant_state(selected, strict=strict)
    changed = {value for kind, value in changes.changed_keys if kind == "plugin_runtime"}
    if strict and (changes.invalidate_all or changed):
        raise _MountedRuntimeNamespaceChanged("mounted_runtime_namespace_requires_reload")
    if changes.invalidate_all or any(
        not changed.isdisjoint(state.dependencies[plugin_id]) for plugin_id in selected
    ):
        raise _MountedRuntimeParticipantChanged("mounted_runtime_participant_changed")


@contextmanager
def observe_runtime_publications(publications, *, storage_session=None, transaction_scope=None):
    """Acquire once for a callback-free phase; release native custody before use.

    All participants belong to one loaded generation. Reading from their oldest
    frontier covers every participant's unobserved suffix. Earlier overlapping
    changes are safe: invalidation is sticky for the lifetime of that generation.
    Unpublished preparation retains its original complete validation.
    """
    from .mounted_currentness import (
        _PublishedRuntimeParticipant,
        read_profile_preparation_changes,
    )

    if type(publications) is not tuple:
        raise ValueError("runtime_observation_unavailable")
    if not publications or any(value is None for value in publications):
        yield None
        return
    if any(type(value) is not _PublishedRuntimeParticipant for value in publications):
        raise ValueError("runtime_observation_unavailable")
    publications = tuple(dict.fromkeys(publications))
    first = publications[0]
    with _publication_locks(publications):
        for value in publications:
            if value._state.publication is not first._state.publication:
                raise ValueError("runtime_observation_owner_changed")
            value._require_local_identity(
                runtime_snapshot=first._state.runtime,
                home=first._home,
                plugin_source_roots=first._roots,
            )
        cursors = tuple(
            value._state.cursor if storage_session is None else value._state.publication.cursor
            for value in publications
        )
    cursor = min(cursors, key=lambda value: value.sequence)
    if storage_session is not None:
        storage_session.require_observed_history(first._state.publication.history)
        changes = storage_session.preparation_changes.read(
            cursor=cursor,
            runtime_only=True,
            scope=transaction_scope,
        )
    else:
        if transaction_scope is not None:
            raise ValueError("runtime_observation_owner_changed")
        reader = first._state.reader
        changes = (
            read_profile_preparation_changes(
                first._state.publication.storage_provider, cursor=cursor, runtime_only=True
            )
            if reader is None
            else reader.read(cursor=cursor, runtime_only=True)
        )
    observation = RuntimePublicationObservation(
        publications, cursors, (changes,) * len(publications)
    )
    try:
        yield observation
        observation.finish(publish=storage_session is None)
    finally:
        observation.close()


@contextmanager
def _publication_locks(publications):
    with ExitStack() as locks:
        for state in sorted({value._state for value in publications}, key=id):
            locks.enter_context(state.lock)
        yield


class RuntimePublicationObservation:
    """Raw changes for one synchronous host validation, checked against live publication state."""

    def __init__(self, publications, cursors, changes, *, refresh_host_changes=None):
        from .mounted_currentness import _PublishedRuntimeParticipant

        if (
            type(publications) is not tuple
            or not publications
            or type(cursors) is not tuple
            or type(changes) is not tuple
            or len(publications) != len(cursors)
            or len(cursors) != len(changes)
            or any(type(value) is not _PublishedRuntimeParticipant for value in publications)
        ):
            raise ValueError("runtime_observation_unavailable")
        self._entries = tuple(zip(publications, cursors, changes, strict=True))
        self._thread, self._closed = get_ident(), False
        self._refresh_host_changes = refresh_host_changes
        self._metadata = {}
        for _, before, observed in self._entries:
            _require_publication_changes(before, observed)

    def _require_open(self):
        if self._closed or self._thread != get_ident():
            raise ValueError("runtime_observation_unavailable")
        if self._refresh_host_changes is not None:
            changes = self._refresh_host_changes()
            if changes is not None:
                self._metadata.clear()
                if type(changes) is not tuple or len(changes) != len(self._entries):
                    raise ValueError("runtime_observation_unavailable")
                entries = tuple(
                    (publication, before, observed)
                    for (publication, before, _), observed in zip(
                        self._entries, changes, strict=True
                    )
                )
                for _, before, observed in entries:
                    _require_publication_changes(before, observed)
                self._entries = entries

    def checked_metadata(self, owner, inputs, read):
        """Lend fully checked inert values within this callback-free host stage.

        Entry runs the complete value witness, not an identity test. Reuse is
        confined to those exact private input graphs until this stage closes;
        a different input graph or any namespace refresh is checked again.
        Ordinary effect/disclosure observations always use the full check.
        """
        self._require_open()
        if self._refresh_host_changes is None:
            return read()
        key = id(owner), tuple(map(id, inputs))
        entry = self._metadata.get(key)
        if entry is None:
            value = read()
            self._require_open()
            self._metadata[key] = owner, inputs, value
            return value
        if entry[0] is not owner or any(
            left is not right for left, right in zip(entry[1], inputs, strict=True)
        ):
            raise ValueError("runtime_metadata_owner_changed")
        return entry[2]

    def require_current(self, publication, *, runtime_snapshot, home, plugin_source_roots):
        self._require_open()
        selected = tuple(entry for entry in self._entries if entry[0] is publication)
        if len(selected) != 1:
            raise ValueError("runtime_observation_unavailable")
        _, before, observed = selected[0]
        with publication._currentness_read_scope():
            _require_publication_changes(before, observed)
            shared = publication._state.cursor
            if (
                (shared.store_id, shared.history_id) != (before.store_id, before.history_id)
                or shared.sequence < before.sequence
                or shared.sequence == before.sequence
                and shared != before
                or observed.cursor.sequence == shared.sequence
                and observed.cursor != shared
            ):
                raise ValueError("runtime_observation_frontier_changed")
            publication._require_local_identity(
                runtime_snapshot=runtime_snapshot,
                home=home,
                plugin_source_roots=plugin_source_roots,
            )
            changed = {value for kind, value in observed.changed_keys if kind == "plugin_runtime"}
            if observed.invalidate_all or any(
                not changed.isdisjoint(publication._state.dependencies[plugin_id])
                for plugin_id in publication._selected
            ):
                raise ValueError("runtime_observation_participant_changed")

    def finish(self, *, publish=True):
        """Validate all consumers; publish only a completed read's frontier.

        An enclosing transaction owns provisional observations and cleanup. Its
        validators may share facts, but must not advance retained publication
        state before that owner commits and closes successfully.
        """
        self._require_open()
        if type(publish) is not bool:
            raise ValueError("runtime_observation_unavailable")
        if publish and self._refresh_host_changes is not None:
            raise ValueError("host_preparation_cannot_publish_runtime_frontier")
        with ExitStack() as locks:
            if publish:
                locks.enter_context(_publication_locks(value for value, _, _ in self._entries))
            for publication, _, _ in self._entries:
                self.require_current(
                    publication,
                    runtime_snapshot=publication._state.runtime,
                    home=publication._home,
                    plugin_source_roots=publication._roots,
                )
            if publish:
                for publication, _, observed in self._entries:
                    publication._state._apply_changes(observed)
        self.close()

    def close(self):
        self._closed = True
        self._entries = ()
        self._metadata.clear()


class _RuntimeNamespaceObservation:
    """One immediate consumer of an already acquired whole-runtime frontier.

    The enclosing host owns the fresh acquisition and the post-callback check.
    This value is consumed before provider code runs; it grants no effect and
    cannot be retained for another participant or invocation.
    """

    def __init__(self, borrowed, changes):
        from .mounted_currentness import _ObservedRuntimeSources

        if type(borrowed) is not _ObservedRuntimeSources:
            raise ValueError("runtime_observation_unavailable")
        borrowed.require_current()
        _require_publication_changes(borrowed.cursor, changes)
        self._borrowed, self._changes = borrowed, changes
        self._thread, self._closed, self._used = get_ident(), False, False

    def __enter__(self):
        self._require_open()
        return self

    def __exit__(self, *_):
        self._closed = True
        self._borrowed = self._changes = None

    def _require_open(self):
        if self._closed or self._used or self._thread != get_ident():
            raise ValueError("runtime_observation_unavailable")

    def consume(self, *, home, roots, mounted, selected, strict):
        from .mounted_currentness import _mounted_publication_state

        self._require_open()
        self._used = True
        borrowed = self._borrowed
        if home != borrowed._home or roots != borrowed._roots or mounted is not borrowed._mounted:
            raise ValueError("runtime_observation_owner_changed")
        borrowed.require_current()
        state = _mounted_publication_state(home, mounted, borrowed._runtime)
        state.require_observed_current(
            selected, strict=strict, before=borrowed.cursor, changes=self._changes
        )
        borrowed.require_current()
        return borrowed._runtime
