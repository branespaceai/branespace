"""Bounded canonical configuration changes for process-local Profile compilation.

This reads invalidation evidence, never current eligibility or permission. The
cursor belongs to its caller; ordinary Run events advance the observed head
without invalidating prepared configuration. No projection or cursor is written.
"""

from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import replace
from pathlib import Path
from stat import S_ISREG
from threading import RLock

from branespace.data_layer.common.transactions.admission_rows import (
    read_current_preparation_frontier,
)
from branespace.data_layer.common.transactions.phase import (
    observed_preparation_cursor,
    read_observed_record,
)
from branespace.data_layer.sqlite.database.manager import connect_readonly_database
from branespace.data_layer.sqlite.runtime.history import read_current_admission
from branespace.data_layer.sqlite.serialization.json_codec import decode_json
from branespace.data_layer.sqlite.substrate.events.store import (
    read_distinct_plugin_runtime_fallback_events,
)
from branespace.data_layer.sqlite.transactions.resources import ordinary_connection
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.kernel.domain.extensions.preparation_changes import (
    MAX_PREPARATION_PAYLOAD_BYTES,
    ProfilePreparationChangeCursor,
    ProfilePreparationChanges,
    ProfilePreparationChangesUnavailable,
    preparation_change_keys,
    preparation_event_filter,
)

_HEAD_COLUMNS = "sequence, id, event_type, source"


class SQLiteProfilePreparationSessionReader:
    """Read only within the caller's coherent selected-storage transaction."""

    def __init__(
        self,
        connection,
        *,
        is_snapshot_active,
        transactions=None,
        expected_identity=None,
        expected_revision=None,
        expected_history=None,
    ):
        self._connection = connection
        self._is_snapshot_active = is_snapshot_active
        self._transactions = transactions
        self._expected_identity = expected_identity
        self._expected_revision = expected_revision
        self._expected_history = expected_history

    def require_runtime_current(self, cursor, *, scope):
        try:
            _validate_parameters(cursor, 512, True)
            if cursor is None or self._transactions is None:
                raise ValueError
            observation = self.read(cursor=cursor, max_events=512, runtime_only=True, scope=scope)
            if observation.invalidate_all or observation.changed_keys:
                raise ValueError
        except Exception:
            raise ProfilePreparationChangesUnavailable("runtime_publication_changed") from None

    def read(self, *, cursor=None, max_events=512, runtime_only=False, scope=None):
        try:
            _validate_parameters(cursor, max_events, runtime_only)
            if scope is None:
                if not self._is_snapshot_active():
                    raise ValueError
            else:
                if self._is_snapshot_active() or self._transactions is None:
                    raise ValueError
                self._transactions.require_active_for_connection(scope, connection=self._connection)
            if not self._connection.in_transaction:
                raise ValueError
            observation = observed_preparation_cursor(self)
            if cursor is not None and (
                scope is not None or observation is not None and observation.cursor != cursor
            ):
                observation, changes = read_current_preparation_frontier(
                    self._connection,
                    dialect="sqlite",
                    cursor=cursor,
                    runtime_only=runtime_only,
                    reader=self,
                    expected_identity=self._expected_identity,
                    expected_revision=self._expected_revision,
                    expected_history=self._expected_history,
                    observation=observation,
                )
                if changes is not None:
                    return changes
            return _read(
                self._connection,
                cursor,
                max_events,
                runtime_only,
                self._expected_identity,
                self._expected_revision,
                self._expected_history,
                observation=observation,
                cursor_head=lambda sequence: read_observed_record(
                    self,
                    participant="preparation_changes",
                    key=("cursor_head", sequence),
                    read=lambda: _cursor_head(self._connection, sequence),
                ),
            )
        except Exception:
            raise ProfilePreparationChangesUnavailable(
                "profile_preparation_changes_unavailable"
            ) from None


def read_profile_preparation_changes(
    path: Path,
    *,
    cursor: ProfilePreparationChangeCursor | None = None,
    max_events: int = 512,
    runtime_only: bool = False,
) -> ProfilePreparationChanges:
    """Read a committed head and its bounded configuration suffix together.

    The canonical event log is append-only. A missing/replaced cursor or
    database invalidates all entries; this is not a retrospective event audit.
    Configuration overflow also invalidates all and establishes a new head, so
    subsequent acquisition can rebuild without an unbounded history replay.
    Runtime owners may limit the suffix to lifecycle publications; unrelated
    Profile/settings traffic still advances the head without exhausting that
    owner's bound. The database and cursor identity checks remain unchanged.
    """
    try:
        path, identity = _read_parameters(path, cursor, max_events, runtime_only)
        with closing(connect_readonly_database(path)) as connection:
            connection.execute("PRAGMA query_only = ON")
            return _snapshot(connection, path, identity, cursor, max_events, runtime_only)
    except Exception:
        raise ProfilePreparationChangesUnavailable(
            "profile_preparation_changes_unavailable"
        ) from None


class SQLiteProfilePreparationChangeReader:
    """Logical reader; each observation borrows only for its fresh snapshot."""

    def __init__(
        self,
        path: Path,
        *,
        expected_identity=None,
        expected_revision=None,
        expected_history=None,
        connection_owner=None,
        confirmation=False,
    ):
        if not isinstance(path, Path):
            raise ValueError("profile_preparation_reader_invalid")
        self._path = path
        self._expected_identity = expected_identity
        self._expected_revision = expected_revision
        self._expected_history = expected_history
        self._connection_owner = connection_owner
        self._confirmation = confirmation
        self._lock = RLock()
        self._identity = None
        self._closed = False

    @contextmanager
    def _borrow(self, path, *, confirmation=True):
        # This reader observes an independent committed configuration frontier,
        # including when its caller already owns a writer and a metadata read.
        with ordinary_connection(
            self._path if self._connection_owner is not None else path,
            owner=self._connection_owner,
            readonly=True,
            confirmation=confirmation or self._confirmation,
            expected_identity=self._expected_identity,
            expected_revision=self._expected_revision,
            expected_history=self._expected_history,
        ) as connection:
            yield connection

    def read(self, *, cursor=None, max_events=512, runtime_only=False):
        return self._read_with_current_head(
            cursor=cursor, max_events=max_events, runtime_only=runtime_only
        )

    def _read_with_current_head(self, *, cursor=None, max_events=512, runtime_only=False):
        """Observe admission and relevant changes together before reusing metadata."""
        with self._lock:
            try:
                if self._closed:
                    raise ValueError
                path, identity = _read_parameters(self._path, cursor, max_events, runtime_only)
                replaced = self._identity is not None and self._identity != (path, identity)
                if (
                    cursor is None
                    and not replaced
                    and self._connection_owner is not None
                    and type(self) is SQLiteProfilePreparationChangeReader
                    and getattr(self.observe_current, "__func__", None) is _ORIGINAL_OBSERVE_CURRENT
                ):
                    # The initial observation has no suffix. This independent native
                    # reader already acquires and validates the complete current head.
                    head = self.observe_current().cursor
                    return ProfilePreparationChanges(head, frozenset(), True, "initial_snapshot")
                if cursor is not None and not replaced and self._connection_owner is not None:
                    if (
                        type(self) is SQLiteProfilePreparationChangeReader
                        and getattr(self.observe_current, "__func__", None)
                        is _ORIGINAL_OBSERVE_CURRENT
                        and type(cursor.sequence) is int
                        and 0 <= cursor.sequence < 2**63
                    ):
                        from branespace.data_layer.sqlite.transactions.fixed_reads import (
                            observe_preparation_current,
                        )

                        changes = observe_preparation_current(
                            self, cursor=cursor, frontier_runtime_only=runtime_only
                        )
                        if changes is not None:
                            return changes
                    else:
                        observation = self.observe_current()
                        if (
                            type(cursor.sequence) is int
                            and 0 <= cursor.sequence < 2**63
                            and observation.cursor == cursor
                        ):
                            return ProfilePreparationChanges(
                                observation.cursor, frozenset(), False, None
                            )
                return self._read_changes(
                    cursor=cursor, max_events=max_events, runtime_only=runtime_only
                )
            except Exception:
                raise ProfilePreparationChangesUnavailable(
                    "profile_preparation_changes_unavailable"
                ) from None

    def _read_changes(self, *, cursor=None, max_events=512, runtime_only=False):
        with self._lock:
            try:
                if self._closed:
                    raise ValueError
                path, identity = _read_parameters(self._path, cursor, max_events, runtime_only)
                replaced = self._identity is not None and self._identity != (path, identity)
                with self._borrow(path) as connection:
                    result = _snapshot(
                        connection,
                        path,
                        identity,
                        cursor,
                        max_events,
                        runtime_only,
                        self._expected_identity,
                        self._expected_revision,
                        self._expected_history,
                    )
                self._identity = (path, identity)
                if replaced and cursor is not None:
                    result = replace(
                        result,
                        changed_keys=frozenset(),
                        invalidate_all=True,
                        reason="database_changed",
                    )
                return result
            except Exception:
                raise ProfilePreparationChangesUnavailable(
                    "profile_preparation_changes_unavailable"
                ) from None

    def observe_current(self, *, cursor=None):
        """Fresh committed admission/runtime fence for a trusted observation phase."""
        if (
            type(self) is SQLiteProfilePreparationChangeReader
            and self._connection_owner is not None
        ):
            from branespace.data_layer.sqlite.transactions.fixed_reads import (
                observe_preparation_current,
            )

            return observe_preparation_current(self, cursor=cursor)

        def acquire(connection, *, dialect, **pins):
            observation = read_current_admission(connection, **pins)
            return observation, observation

        return self._observe_phase(acquire, cursor=cursor, require_pins=False)

    def observe_phase(self, acquire, *, cursor=None):
        """Validate one closed host query on independent committed transport."""
        return self._observe_phase(acquire, cursor=cursor, require_pins=True)

    def _observe_phase(self, acquire, *, cursor, require_pins):
        from branespace.data_layer.common.transactions.phase import require_observation

        with self._lock:
            try:
                expected = self._expected_identity
                if expected is None and self._expected_revision is not None:
                    expected = self._expected_revision.identity
                if expected is None and self._expected_history is not None:
                    expected = self._expected_history.identity
                if self._closed or not callable(acquire) or (require_pins and expected is None):
                    raise ValueError
                path, identity = _read_parameters(self._path, cursor, 512, True)
                if self._identity is not None and self._identity != (path, identity):
                    raise ValueError
                with (
                    self._borrow(path, confirmation=True) as connection,
                    sqlite_read_snapshot(connection),
                ):
                    observation, result = acquire(
                        connection,
                        dialect="sqlite",
                        expected_identity=expected,
                        expected_revision=self._expected_revision,
                        expected_history=self._expected_history,
                        cursor=cursor,
                    )
                    if expected is not None:
                        require_observation(
                            observation,
                            identity=expected,
                            revision=self._expected_revision,
                            history=self._expected_history,
                        )
                    if cursor is not None and (
                        observation.cursor.sequence < cursor.sequence
                        or (observation.cursor.store_id, observation.cursor.history_id)
                        != (cursor.store_id, cursor.history_id)
                    ):
                        raise ValueError
                    if _database_identity(path) != identity:
                        raise ValueError
                self._identity = (path, identity)
                return result
            except Exception:
                raise ProfilePreparationChangesUnavailable(
                    "profile_preparation_changes_unavailable"
                ) from None

    def read_runtime_history(self, *, cursor, **selectors):
        """Reread complete bounded provenance within one short borrower."""
        with self._lock:
            try:
                if self._closed or type(cursor) is not ProfilePreparationChangeCursor:
                    raise ValueError
                path, identity = _read_parameters(self._path, cursor, 512, False)
                if type(selectors.get("limit")) is not int or not 1 <= selectors["limit"] <= 4097:
                    raise ValueError
                with self._borrow(path) as connection, sqlite_read_snapshot(connection):
                    observation = _read(
                        connection,
                        cursor,
                        512,
                        True,
                        self._expected_identity,
                        self._expected_revision,
                        self._expected_history,
                    )
                    if observation.invalidate_all:
                        raise ValueError
                    result = read_distinct_plugin_runtime_fallback_events(
                        path, connection=connection, **selectors
                    )
                    if _database_identity(path) != identity:
                        raise ValueError
                self._identity = (path, identity)
                return result
            except Exception:
                raise ProfilePreparationChangesUnavailable(
                    "profile_preparation_changes_unavailable"
                ) from None

    def close(self):
        with self._lock:
            self._closed = True


def _validate_parameters(cursor, max_events, runtime_only):
    if (
        type(max_events) is not int
        or not 1 <= max_events <= 4096
        or type(runtime_only) is not bool
        or cursor is not None
        and type(cursor) is not ProfilePreparationChangeCursor
    ):
        raise ValueError


def _read_parameters(path, cursor, max_events, runtime_only):
    if not isinstance(path, Path):
        raise ValueError
    _validate_parameters(cursor, max_events, runtime_only)
    path = path.expanduser().resolve()
    return path, _database_identity(path)


def _snapshot(
    connection,
    path,
    identity,
    cursor,
    max_events,
    runtime_only,
    expected_identity=None,
    expected_revision=None,
    expected_history=None,
):
    with sqlite_read_snapshot(connection):
        result = _read(
            connection,
            cursor,
            max_events,
            runtime_only,
            expected_identity,
            expected_revision,
            expected_history,
        )
        if _database_identity(path) != identity:
            raise ValueError
    return result


def _database_identity(path):
    value = path.stat()
    if not S_ISREG(value.st_mode):
        raise ValueError
    return value.st_dev, value.st_ino


def _head(row):
    if row is None:
        return 0, None, None, None
    values = tuple(row[name] for name in ("sequence", "id", "event_type", "source"))
    if (
        type(values[0]) is not int
        or not 1 <= values[0] < 2**63
        or any(type(value) is not str or not value for value in values[1:])
    ):
        raise ValueError
    return values


def _read(
    connection,
    cursor,
    max_events,
    runtime_only,
    expected_identity=None,
    expected_revision=None,
    expected_history=None,
    *,
    observation=None,
    cursor_head=None,
):
    if observation is None:
        observation = read_current_admission(
            connection,
            expected_identity=expected_identity,
            expected_revision=expected_revision,
            expected_history=expected_history,
        )
    history, current = observation.history, observation.cursor
    identity = history.identity
    head = (current.sequence, current.event_id, current.event_type, current.event_source)

    def reset(reason):
        return ProfilePreparationChanges(current, frozenset(), True, reason)

    if cursor is None:
        return reset("initial_snapshot")
    if (cursor.store_id, cursor.history_id) != (identity.store_id, history.history_id):
        return reset("database_changed")
    if type(cursor.sequence) is not int or not 0 <= cursor.sequence < 2**63:
        raise ValueError
    previous = (cursor.sequence, cursor.event_id, cursor.event_type, cursor.event_source)
    if previous == head:
        # The head query already checked this exact cursor row. There can be
        # no suffix when all four columns match in this same snapshot.
        return ProfilePreparationChanges(current, frozenset(), False, None)
    if cursor.sequence > head[0]:
        return reset("history_changed")
    if cursor.sequence == 0:
        if previous != (0, None, None, None):
            raise ValueError
    elif (cursor_head or (lambda sequence: _cursor_head(connection, sequence)))(
        cursor.sequence
    ) != previous:
        return reset("history_changed")

    event_types, sources = preparation_event_filter(runtime_only)
    types_sql = ",".join("?" for _ in event_types)
    sources_sql = ",".join("?" for _ in sources)
    suffix = (
        "FROM events WHERE sequence > ? AND sequence <= ? "
        f"AND (event_type IN ({types_sql}) OR source IN ({sources_sql})) "
        "ORDER BY sequence LIMIT ?"
    )
    parameters = (cursor.sequence, head[0], *event_types, *sources, max_events + 1)
    rows = connection.execute(
        f"SELECT {_HEAD_COLUMNS}, length(CAST(payload_json AS BLOB)) AS payload_bytes " + suffix,
        parameters,
    ).fetchall()
    if len(rows) > max_events:
        return reset("configuration_batch_overflow")
    if any(type(row["payload_bytes"]) is not int or row["payload_bytes"] < 0 for row in rows):
        return reset("configuration_invalid")
    if sum(row["payload_bytes"] for row in rows) > MAX_PREPARATION_PAYLOAD_BYTES:
        return reset("configuration_batch_overflow")
    if not rows:
        return ProfilePreparationChanges(current, frozenset(), False, None)
    # Repeat the bounded suffix in the same snapshot, avoiding one payload
    # round trip per event and a variable-size list of sequence parameters.
    payload_rows = connection.execute(
        "SELECT sequence, payload_json " + suffix, parameters
    ).fetchall()
    if len(payload_rows) != len(rows) or any(
        type(payload_row["sequence"]) is not int or payload_row["sequence"] != row["sequence"]
        for row, payload_row in zip(rows, payload_rows, strict=True)
    ):
        return reset("configuration_invalid")
    changed = set()
    for row, payload_row in zip(rows, payload_rows, strict=True):
        _head(row)
        try:
            if payload_row is None or type(payload_row["payload_json"]) is not str:
                raise ValueError
            payload = decode_json(payload_row["payload_json"])
            changed.update(preparation_change_keys(row["event_type"], row["source"], payload))
        except ValueError, TypeError, KeyError:
            return reset("configuration_invalid")
    return ProfilePreparationChanges(current, frozenset(changed), False, None)


def _cursor_head(connection, sequence):
    return _head(
        connection.execute(
            f"SELECT {_HEAD_COLUMNS} FROM events WHERE sequence = ?", (sequence,)
        ).fetchone()
    )


_ORIGINAL_OBSERVE_CURRENT = SQLiteProfilePreparationChangeReader.observe_current

_OAUTH_SOURCE_CONFIRMATION_DISPATCH = (
    SQLiteProfilePreparationChangeReader,
    tuple(vars(SQLiteProfilePreparationChangeReader).items()),
)
