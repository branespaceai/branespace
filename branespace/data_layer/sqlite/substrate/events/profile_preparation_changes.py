"""Bounded canonical configuration changes for process-local Profile compilation.

This reads invalidation evidence, never current eligibility or permission. The
cursor belongs to its caller; ordinary Run events advance the observed head
without invalidating prepared configuration. No projection or cursor is written.
"""

from __future__ import annotations

from collections.abc import Iterable
from contextlib import closing, suppress
from dataclasses import dataclass
from pathlib import Path
from stat import S_ISREG
from threading import RLock

from branespace.data_layer.sqlite.database.manager import connect_readonly_database
from branespace.data_layer.sqlite.serialization.json_codec import decode_json
from branespace.data_layer.sqlite.substrate.events.store import (
    read_distinct_plugin_runtime_fallback_events,
)
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DEFAULT_CLEARED_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DEFAULT_SET_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DELETED_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
)
from branespace.kernel.domain.extensions.plugin_settings import (
    PLUGIN_SETTINGS_EVENT_SOURCE,
    PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
)
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_DISABLED_EVENT_TYPE,
    PLUGIN_ENABLED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
    PLUGIN_INSTALLED_EVENT_TYPE,
    PLUGIN_MIGRATION_FAILED_EVENT_TYPE,
    PLUGIN_MIGRATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_RELEASE_REPLACED_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.connections import (
    CONNECTION_CREATED_EVENT_TYPE,
    CONNECTION_DEFAULT_SET_EVENT_TYPE,
    CONNECTION_DELETED_EVENT_TYPE,
    CONNECTION_DISABLED_EVENT_TYPE,
    CONNECTION_EVENT_SOURCE,
    CONNECTION_UPDATED_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.settings import SETTING_EVENT_SOURCE, SETTING_EVENT_TYPE

type ProfilePreparationDependencyKey = tuple[str, str]

_PROFILE_EVENTS = frozenset(
    (
        SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
        SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
        SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DELETED_EVENT_TYPE,
    )
)
_PROFILE_DEFAULT_EVENTS = frozenset(
    (
        SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DEFAULT_SET_EVENT_TYPE,
        SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DEFAULT_CLEARED_EVENT_TYPE,
    )
)
_PLUGIN_EVENTS = frozenset(
    (
        PLUGIN_INSTALLED_EVENT_TYPE,
        PLUGIN_RELEASE_REPLACED_EVENT_TYPE,
        PLUGIN_ENABLED_EVENT_TYPE,
        PLUGIN_DISABLED_EVENT_TYPE,
        PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
        PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
        PLUGIN_MIGRATION_SUCCEEDED_EVENT_TYPE,
        PLUGIN_MIGRATION_FAILED_EVENT_TYPE,
    )
)
_RUNTIME_EVENT_TYPES = tuple(sorted(_PLUGIN_EVENTS))
_CONNECTION_EVENTS = frozenset(
    (
        CONNECTION_CREATED_EVENT_TYPE,
        CONNECTION_UPDATED_EVENT_TYPE,
        CONNECTION_DISABLED_EVENT_TYPE,
        CONNECTION_DELETED_EVENT_TYPE,
    )
)
_EVENT_TYPES = tuple(
    sorted(
        _PROFILE_EVENTS
        | _PROFILE_DEFAULT_EVENTS
        | _PLUGIN_EVENTS
        | _CONNECTION_EVENTS
        | {
            PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
            CONNECTION_DEFAULT_SET_EVENT_TYPE,
            SETTING_EVENT_TYPE,
        }
    )
)
_SOURCES = (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
    PLUGIN_EVENT_SOURCE,
    PLUGIN_SETTINGS_EVENT_SOURCE,
    CONNECTION_EVENT_SOURCE,
    SETTING_EVENT_SOURCE,
)
_KINDS = frozenset(
    (
        "profile",
        "profile_default",
        "plugin",
        "plugin_runtime",
        "connection",
        "connection_type",
        "run_defaults",
    )
)
_MAX_PAYLOAD_BYTES = 4 * 1024 * 1024
_HEAD_COLUMNS = "sequence, id, event_type, source"


class ProfilePreparationChangesUnavailable(RuntimeError):
    """No invalidation observation is available; callers must not reuse a plan."""


@dataclass(frozen=True, slots=True, repr=False)
class ProfilePreparationChangeCursor:
    database_path: str
    database_device: int
    database_inode: int
    sequence: int
    event_id: str | None
    event_type: str | None
    event_source: str | None


@dataclass(frozen=True, slots=True)
class ProfilePreparationChanges:
    cursor: ProfilePreparationChangeCursor
    changed_keys: frozenset[ProfilePreparationDependencyKey]
    invalidate_all: bool
    reason: str | None

    def affects(self, dependencies: Iterable[ProfilePreparationDependencyKey]) -> bool:
        keys = tuple(dependencies)
        if any(
            type(key) is not tuple
            or len(key) != 2
            or type(key[0]) is not str
            or key[0] not in _KINDS
            or type(key[1]) is not str
            or not key[1]
            for key in keys
        ):
            raise ValueError("profile_preparation_dependency_invalid")
        return self.invalidate_all or not self.changed_keys.isdisjoint(keys)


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


class ProfilePreparationChangeReader:
    """One explicitly closed owner's serialized read-only transport.

    Only the connection is retained. Each call observes a new SQLite snapshot;
    cursors and invalidation decisions continue to belong to the caller.
    """

    def __init__(self, path: Path):
        if not isinstance(path, Path):
            raise ValueError("profile_preparation_reader_invalid")
        self._path = path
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
                if self._connection is not None and self._identity != (path, identity):
                    self._discard()
                if self._connection is None:
                    self._connection = connect_readonly_database(path, check_same_thread=False)
                    self._connection.execute("PRAGMA query_only = ON")
                    self._identity = (path, identity)
                return _snapshot(self._connection, path, identity, cursor, max_events, runtime_only)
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

    def read_runtime_history(self, path: Path, *, cursor, **selectors):
        """Reread complete bounded provenance; retain only the SQL transport."""
        with self._lock:
            try:
                if self._closed or type(cursor) is not ProfilePreparationChangeCursor:
                    raise ValueError
                path, identity = _read_parameters(path, cursor, 512, False)
                if (
                    path != self._path.expanduser().resolve()
                    or str(path) != cursor.database_path
                    or identity != (cursor.database_device, cursor.database_inode)
                    or type(selectors.get("limit")) is not int
                    or not 1 <= selectors["limit"] <= 4097
                ):
                    raise ValueError
                if self._connection is not None and self._identity != (path, identity):
                    self._discard()
                if self._connection is None:
                    self._connection = connect_readonly_database(path, check_same_thread=False)
                    self._connection.execute("PRAGMA query_only = ON")
                    self._identity = (path, identity)
                with sqlite_read_snapshot(self._connection):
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


def _read_parameters(path, cursor, max_events, runtime_only):
    if (
        not isinstance(path, Path)
        or type(max_events) is not int
        or not 1 <= max_events <= 4096
        or type(runtime_only) is not bool
        or cursor is not None
        and type(cursor) is not ProfilePreparationChangeCursor
    ):
        raise ValueError
    path = path.expanduser().resolve()
    return path, _database_identity(path)


def _snapshot(connection, path, identity, cursor, max_events, runtime_only):
    with sqlite_read_snapshot(connection):
        result = _read(connection, path, identity, cursor, max_events, runtime_only)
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


def _read(connection, path, identity, cursor, max_events, runtime_only):
    head = _head(
        connection.execute(
            f"SELECT {_HEAD_COLUMNS} FROM events ORDER BY sequence DESC LIMIT 1"
        ).fetchone()
    )
    current = ProfilePreparationChangeCursor(str(path), *identity, *head)

    def reset(reason):
        return ProfilePreparationChanges(current, frozenset(), True, reason)

    if cursor is None:
        return reset("initial_snapshot")
    if (cursor.database_path, cursor.database_device, cursor.database_inode) != (
        str(path),
        *identity,
    ):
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

    event_types = _RUNTIME_EVENT_TYPES if runtime_only else _EVENT_TYPES
    sources = (PLUGIN_EVENT_SOURCE,) if runtime_only else _SOURCES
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
    if sum(row["payload_bytes"] for row in rows) > _MAX_PAYLOAD_BYTES:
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
            changed.update(_changed_keys(row["event_type"], row["source"], payload))
        except ValueError, TypeError, KeyError:
            return reset("configuration_invalid")
    return ProfilePreparationChanges(current, frozenset(changed), False, None)


def _changed_keys(event_type, source, payload):
    if type(payload) is not dict:
        raise ValueError

    def key(kind, field):
        value = payload[field]
        if type(value) is not str or not value or len(value.encode("utf-8")) > 1024:
            raise ValueError
        return ((kind, value),)

    if (
        event_type in _PROFILE_EVENTS
        and source == SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE
    ):
        return key("profile", "preset_id")
    if (
        event_type in _PROFILE_DEFAULT_EVENTS
        and source == SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE
    ):
        return (("profile_default", "sequential"),)
    if event_type in _PLUGIN_EVENTS and source == PLUGIN_EVENT_SOURCE:
        return key("plugin", "plugin_id") + key("plugin_runtime", "plugin_id")
    if event_type == PLUGIN_SETTINGS_REPLACED_EVENT_TYPE and source == PLUGIN_SETTINGS_EVENT_SOURCE:
        return key("plugin", "plugin_id")
    if event_type in _CONNECTION_EVENTS and source == CONNECTION_EVENT_SOURCE:
        return key("connection", "connection_id")
    if event_type == CONNECTION_DEFAULT_SET_EVENT_TYPE and source == CONNECTION_EVENT_SOURCE:
        return key("connection_type", "connection_type_id")
    if event_type == SETTING_EVENT_TYPE and source == SETTING_EVENT_SOURCE:
        coordinate = tuple(payload[name] for name in ("scope_type", "scope_id", "key"))
        if any(type(value) is not str or not value for value in coordinate):
            raise ValueError
        if coordinate == ("app", "agentic_engine", "run_defaults.v1"):
            return (("run_defaults", "agentic_engine"),)
        return ()
    # A new event in a configuration namespace or a known event with the wrong
    # canonical source cannot silently leave positive preparation entries valid.
    raise ValueError
