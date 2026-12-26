"""Shared profile preparation checks for the native readers.

Bind matching methods directly so each reader still captures its own dispatch.
Connections, snapshots and provider-specific cleanup stay in the adapters.
"""

from branespace.kernel.domain.extensions.preparation_changes import (
    ProfilePreparationChangeCursor,
    ProfilePreparationChangesUnavailable,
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
