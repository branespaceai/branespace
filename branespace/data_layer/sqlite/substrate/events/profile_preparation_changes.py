"""Bounded canonical configuration changes for process-local Profile compilation.

This reads invalidation evidence, never current eligibility or permission. The
cursor belongs to its caller; ordinary Run events advance the observed head
without invalidating prepared configuration. No projection or cursor is written.
"""

from __future__ import annotations

from contextlib import closing, suppress
from dataclasses import replace
from pathlib import Path
from stat import S_ISREG
from threading import RLock

from branespace.data_layer.sqlite.database.manager import connect_readonly_database
from branespace.data_layer.sqlite.runtime.history import SQLiteHistoryReader
from branespace.data_layer.sqlite.runtime.initialization import require_core_store_identity
from branespace.data_layer.sqlite.runtime.provider_selection import require_selected_revision
from branespace.data_layer.sqlite.serialization.json_codec import decode_json
from branespace.data_layer.sqlite.substrate.events.store import (
    read_distinct_plugin_runtime_fallback_events,
)
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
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
            self._transactions.require_active_for_connection(scope, connection=self._connection)
            observation = _read(
                self._connection,
                cursor,
                512,
                True,
                self._expected_identity,
                self._expected_revision,
                self._expected_history,
            )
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
            return _read(
                self._connection,
                cursor,
                max_events,
                runtime_only,
                self._expected_identity,
                self._expected_revision,
                self._expected_history,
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
    """One explicitly closed owner's serialized read-only transport.

    Only the connection is retained. Each call observes a new SQLite snapshot;
    cursors and invalidation decisions continue to belong to the caller.
    """

    def __init__(
        self, path: Path, *, expected_identity=None, expected_revision=None, expected_history=None
    ):
        if not isinstance(path, Path):
            raise ValueError("profile_preparation_reader_invalid")
        self._path = path
        self._expected_identity = expected_identity
        self._expected_revision = expected_revision
        self._expected_history = expected_history
        self._lock = RLock()
        self._connection = None
        self._identity = None
        self._closed = False

    def read(self, *, cursor=None, max_events=512, runtime_only=False):
        with self._lock:
            try:
                if self._closed:
                    raise ValueError
                path, identity = _read_parameters(self._path, cursor, max_events, runtime_only)
                replaced = self._identity is not None and self._identity != (path, identity)
                if self._connection is not None and replaced:
                    self._discard()
                if self._connection is None:
                    self._connection = connect_readonly_database(path, check_same_thread=False)
                    self._connection.execute("PRAGMA query_only = ON")
                    self._identity = (path, identity)
                result = _snapshot(
                    self._connection,
                    path,
                    identity,
                    cursor,
                    max_events,
                    runtime_only,
                    self._expected_identity,
                    self._expected_revision,
                    self._expected_history,
                )
                if replaced and cursor is not None:
                    result = replace(
                        result,
                        changed_keys=frozenset(),
                        invalidate_all=True,
                        reason="database_changed",
                    )
                return result
            except BaseException as error:
                # A failed query or unconfirmed rollback cannot leave a reusable
                # snapshot/handle. Transient failures may reopen on the next call.
                with suppress(BaseException):
                    self._discard()
                if not isinstance(error, Exception):
                    raise
                raise ProfilePreparationChangesUnavailable(
                    "profile_preparation_changes_unavailable"
                ) from None

    def _discard(self):
        connection = self._connection
        self._connection = self._identity = None
        if connection is not None:
            connection.close()

    def read_runtime_history(self, *, cursor, **selectors):
        """Reread complete bounded provenance; retain only the SQL transport."""
        with self._lock:
            try:
                if self._closed or type(cursor) is not ProfilePreparationChangeCursor:
                    raise ValueError
                path, identity = _read_parameters(self._path, cursor, 512, False)
                if type(selectors.get("limit")) is not int or not 1 <= selectors["limit"] <= 4097:
                    raise ValueError
                if self._connection is not None and self._identity != (path, identity):
                    self._discard()
                if self._connection is None:
                    self._connection = connect_readonly_database(path, check_same_thread=False)
                    self._connection.execute("PRAGMA query_only = ON")
                    self._identity = (path, identity)
                with sqlite_read_snapshot(self._connection):
                    observation = _read(
                        self._connection,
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
                        path, connection=self._connection, **selectors
                    )
                    if _database_identity(path) != identity:
                        raise ValueError
                return result
            except BaseException as error:
                with suppress(BaseException):
                    self._discard()
                if not isinstance(error, Exception):
                    raise
                raise ProfilePreparationChangesUnavailable(
                    "profile_preparation_changes_unavailable"
                ) from None

    def close(self):
        with self._lock:
            self._closed = True
            self._discard()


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
):
    history = SQLiteHistoryReader(connection, SQLiteUnitOfWork(connection)).require_current(
        expected_history
    )
    identity = history.identity
    if expected_identity is not None:
        require_core_store_identity(connection, expected_identity)
    if expected_revision is not None:
        require_selected_revision(connection, expected_revision, expected_history=expected_history)
    head = _head(
        connection.execute(
            f"SELECT {_HEAD_COLUMNS} FROM events ORDER BY sequence DESC LIMIT 1"
        ).fetchone()
    )
    current = ProfilePreparationChangeCursor(identity.store_id, history.history_id, *head)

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
    elif (
        _head(
            connection.execute(
                f"SELECT {_HEAD_COLUMNS} FROM events WHERE sequence = ?", (cursor.sequence,)
            ).fetchone()
        )
        != previous
    ):
        return reset("history_changed")

    event_types, sources = preparation_event_filter(runtime_only)
    types_sql = ",".join("?" for _ in event_types)
    sources_sql = ",".join("?" for _ in sources)
    rows = connection.execute(
        f"SELECT {_HEAD_COLUMNS}, length(CAST(payload_json AS BLOB)) AS payload_bytes "
        "FROM events WHERE sequence > ? AND sequence <= ? "
        f"AND (event_type IN ({types_sql}) OR source IN ({sources_sql})) "
        "ORDER BY sequence LIMIT ?",
        (cursor.sequence, head[0], *event_types, *sources, max_events + 1),
    ).fetchall()
    if len(rows) > max_events:
        return reset("configuration_batch_overflow")
    if any(type(row["payload_bytes"]) is not int or row["payload_bytes"] < 0 for row in rows):
        return reset("configuration_invalid")
    if sum(row["payload_bytes"] for row in rows) > MAX_PREPARATION_PAYLOAD_BYTES:
        return reset("configuration_batch_overflow")
    changed = set()
    for row in rows:
        _head(row)
        payload_row = connection.execute(
            "SELECT payload_json FROM events WHERE sequence = ?", (row["sequence"],)
        ).fetchone()
        try:
            if payload_row is None or type(payload_row["payload_json"]) is not str:
                raise ValueError
            payload = decode_json(payload_row["payload_json"])
            changed.update(preparation_change_keys(row["event_type"], row["source"], payload))
        except ValueError, TypeError, KeyError:
            return reset("configuration_invalid")
    return ProfilePreparationChanges(current, frozenset(changed), False, None)
