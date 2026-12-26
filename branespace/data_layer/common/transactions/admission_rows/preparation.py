"""Shared profile preparation checks for the native readers.

Bind matching methods directly so each reader still captures its own dispatch.
Connections, snapshots and provider-specific cleanup stay in the adapters.
"""

import json

from branespace.kernel.domain.extensions.preparation_changes import (
    ProfilePreparationChangeCursor,
    ProfilePreparationChanges,
    ProfilePreparationChangesUnavailable,
    preparation_change_keys,
)
from branespace.kernel.domain.substrate.json_values import (
    json_object_without_duplicate_keys,
    to_json_compatible,
)


def __init__(
    self,
    connection,
    expected_store_id,
    *,
    is_snapshot_active,
    transactions=None,
    expected_revision=None,
    expected_history=None,
):
    self._connection = connection
    self._is_snapshot_active = is_snapshot_active
    self._expected_store_id = expected_store_id
    self._transactions = transactions
    self._expected_revision = expected_revision
    self._expected_history = expected_history


def require_runtime_current(self, cursor, *, scope):
    try:
        if type(cursor) is not ProfilePreparationChangeCursor or self._transactions is None:
            raise ValueError
        observation = self.read(cursor=cursor, max_events=512, runtime_only=True, scope=scope)
        if observation.invalidate_all or observation.changed_keys:
            raise ValueError
    except Exception:
        raise ProfilePreparationChangesUnavailable("runtime_publication_changed") from None


def restrict_to_oauth_confirmation(self):
    with self._lock:
        if (
            self._closed
            or self._used
            or self._connection is not None
            or self._current_admission_only
        ):
            raise ValueError
        self._oauth_confirmation_only = True


def restrict_to_current_admission(self):
    """Withhold callbacks before this transport is opened or exposed."""
    with self._lock:
        if (
            self._closed
            or self._used
            or self._connection is not None
            or self._oauth_confirmation_only
        ):
            raise ValueError
        self._current_admission_only = True


def read(self, *, cursor=None, max_events=512, runtime_only=False):
    return self._read_with_current_head(
        cursor=cursor, max_events=max_events, runtime_only=runtime_only
    )


def require_session_read(reader, cursor, max_events, runtime_only, scope):
    if scope is None:
        if not reader._is_snapshot_active():
            raise ValueError
    else:
        if reader._is_snapshot_active() or reader._transactions is None:
            raise ValueError
        reader._transactions.require_active_for_connection(scope, connection=reader._connection)
    if (
        reader._transactions is None
        or (cursor is not None and type(cursor) is not ProfilePreparationChangeCursor)
        or type(max_events) is not int
        or (not 1 <= max_events <= 4096)
        or (type(runtime_only) is not bool)
    ):
        raise ValueError


def require_logical_read(cursor, max_events, runtime_only):
    if (
        type(max_events) is not int
        or not 1 <= max_events <= 4096
        or type(runtime_only) is not bool
        or cursor is not None
        and type(cursor) is not ProfilePreparationChangeCursor
    ):
        raise ValueError


def _head(row):
    if row is None:
        return (0, None, None, None)
    values = tuple(row[name] for name in ("sequence", "id", "event_type", "source"))
    if (
        type(values[0]) is not int
        or not 1 <= values[0] < 2**63
        or any(type(value) is not str or not value for value in values[1:])
    ):
        raise ValueError
    return values


def character_payload_changes(current, rows, payload_rows, *, byte_limit):
    """Character counts bound the native query. Check actual UTF-8 bytes before decoding."""

    def reset(reason):
        return ProfilePreparationChanges(current, frozenset(), True, reason)

    if len(payload_rows) != len(rows) or any(
        type(payload_row["sequence"]) is not int or payload_row["sequence"] != row["sequence"]
        for row, payload_row in zip(rows, payload_rows, strict=True)
    ):
        return reset("configuration_invalid")
    changed = set()
    payload_bytes = 0
    for row, payload_row in zip(rows, payload_rows, strict=True):
        _head(row)
        try:
            if payload_row is None or type(payload_row["payload_json"]) is not str:
                raise ValueError
            payload_bytes += len(payload_row["payload_json"].encode("utf-8"))
            if payload_bytes > byte_limit:
                return reset("configuration_batch_overflow")
            payload = to_json_compatible(
                json.loads(
                    payload_row["payload_json"],
                    object_pairs_hook=json_object_without_duplicate_keys,
                )
            )
            changed.update(preparation_change_keys(row["event_type"], row["source"], payload))
        except ValueError, TypeError, KeyError:
            return reset("configuration_invalid")
    return ProfilePreparationChanges(current, frozenset(changed), False, None)


def phase_pins(reader, cursor, require_pins, cursor_type, identity_type):
    """Keep the caller’s exact native types and check pins before opening its snapshot."""
    revision, history = reader._expected_revision, reader._expected_history
    identity = (
        revision.identity
        if revision is not None
        else (history.identity if history is not None else None)
    )
    if (
        cursor is not None
        and type(cursor) is not cursor_type
        or require_pins
        and type(identity) is not identity_type
        or identity is not None
        and identity.store_id != reader._expected_store_id
        or history is not None
        and history.identity != identity
    ):
        raise ValueError
    return revision, history, identity


def require_phase_cursor(reader, observation, cursor):
    if (
        observation.history.identity.store_id != reader._expected_store_id
        or cursor is not None
        and (
            observation.cursor.sequence < cursor.sequence
            or (observation.cursor.store_id, observation.cursor.history_id)
            != (cursor.store_id, cursor.history_id)
        )
    ):
        raise ValueError
