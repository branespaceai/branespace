"""SQLServer committed-prefix observations for runtime publication/preparation."""

import json
from contextlib import contextmanager, suppress
from threading import RLock

from branespace.data_layer.common.transactions.admission_rows import (
    read_current_preparation_frontier,
)
from branespace.data_layer.common.transactions.phase import (
    observed_preparation_cursor,
    read_observed_record,
)
from branespace.data_layer.sqlserver.database.connection import SQLServerCleanupReceipt
from branespace.data_layer.sqlserver.database.statements import (
    numbered_bindings as native_bindings,
)
from branespace.data_layer.sqlserver.database.statements import (
    row as native_row,
)
from branespace.data_layer.sqlserver.database.statements import (
    rows as native_rows,
)
from branespace.data_layer.sqlserver.runtime.history import read_current_admission
from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
from branespace.kernel.domain.extensions.preparation_changes import (
    MAX_PREPARATION_PAYLOAD_BYTES,
    ProfilePreparationChangeCursor,
    ProfilePreparationChanges,
    ProfilePreparationChangesUnavailable,
    preparation_change_keys,
    preparation_event_filter,
)
from branespace.kernel.domain.substrate.json_values import (
    json_object_without_duplicate_keys,
    to_json_compatible,
)

_HEAD_COLUMNS = "sequence, id, event_type, source"


class SQLServerProfilePreparationSessionReader:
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

    def read(self, *, cursor=None, max_events=512, runtime_only=False, scope=None):
        try:
            if scope is None:
                if not self._is_snapshot_active():
                    raise ValueError
            else:
                if self._is_snapshot_active() or self._transactions is None:
                    raise ValueError
                self._transactions.require_active_for_connection(scope, connection=self._connection)
            if (
                self._transactions is None
                or (cursor is not None and type(cursor) is not ProfilePreparationChangeCursor)
                or type(max_events) is not int
                or (not 1 <= max_events <= 4096)
                or (type(runtime_only) is not bool)
            ):
                raise ValueError
            observation = observed_preparation_cursor(self)
            if cursor is not None and (
                scope is not None or observation is not None and observation.cursor != cursor
            ):
                observation, changes = read_current_preparation_frontier(
                    self._connection,
                    dialect="sqlserver",
                    cursor=cursor,
                    runtime_only=runtime_only,
                    expected_store_id=self._expected_store_id,
                    expected_revision=self._expected_revision,
                    expected_history=self._expected_history,
                    observation=observation,
                )
                if changes is not None:
                    return changes
            return _read(
                self._connection,
                self._expected_store_id,
                cursor,
                max_events,
                runtime_only,
                self._expected_history,
                expected_revision=self._expected_revision,
                observation=observation,
                cursor_head=lambda sequence: read_observed_record(
                    self,
                    participant="preparation_changes",
                    key=("cursor_head", sequence),
                    read=lambda: _cursor_head(self._connection, sequence),
                ),
                transactions=self._transactions,
            )
        except Exception:
            raise ProfilePreparationChangesUnavailable(
                "profile_preparation_changes_unavailable"
            ) from None


class SQLServerProfilePreparationChangeReader:
    """Serialized logical reader; each observation borrows its own transport.

    No observed history, cursor or authorization result is retained. A failed observation
    discards the connection; only a later explicit call may open another one.
    """

    def __init__(
        self,
        destination,
        expected_store_id,
        *,
        connections,
        expected_revision=None,
        expected_history=None,
    ):
        self._destination = destination
        self._connections = connections
        self._expected_revision = expected_revision
        self._expected_history = expected_history
        self._expected_store_id = expected_store_id
        self._lock = RLock()
        self._connection = None
        self._closed = False
        self._oauth_confirmation_only = self._current_admission_only = self._used = False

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

    def observe_oauth_confirmation(self, request, *, cursor=None):
        from branespace.data_layer.sqlserver.transactions.refresh_reads import confirm_current

        return confirm_current(self, request, cursor=cursor)

    @contextmanager
    def _open(self, *, require_cleanup=False):
        if self._closed or self._connection is not None:
            raise ValueError
        cleanup = SQLServerCleanupReceipt() if require_cleanup else None
        with self._connections.borrow(
            self._destination,
            readonly=True,
            confirmation=True,
            expected_revision=self._expected_revision,
            expected_history=self._expected_history,
            cleanup_receipt=cleanup,
        ) as connection:
            self._connection = connection
            try:
                yield
                if self._closed or self._connection is not connection:
                    raise ValueError
            finally:
                self._connection = None
        if require_cleanup and not cleanup.confirmed:
            raise ProfilePreparationChangesUnavailable("profile_preparation_changes_unavailable")

    @contextmanager
    def _snapshot(self, *, protected=False):
        if self._oauth_confirmation_only or self._current_admission_only:
            raise ValueError
        self._used = True
        with self._open():
            transactions = SQLServerUnitOfWork(self._connection, readonly=True)
            with (
                transactions.observed_read_snapshot() if protected else transactions.read_snapshot()
            ):
                yield SQLServerProfilePreparationSessionReader(
                    self._connection,
                    self._expected_store_id,
                    is_snapshot_active=lambda: True,
                    transactions=transactions,
                    expected_revision=self._expected_revision,
                    expected_history=self._expected_history,
                )

    def _discard(self):
        self._connection = None

    def observe_current(self, *, cursor=None):
        """Acquire a fresh committed current-admission fence; retain no facts."""
        from branespace.data_layer.sqlserver.transactions.fixed_reads import confirm_admission

        return confirm_admission(self, cursor=cursor)

    def observe_phase(self, acquire, *, cursor=None):
        """Release a supplied frontier only after independent committed admission."""
        return self._observe_phase(
            lambda reader, identity: acquire(
                self._connection,
                dialect="sqlserver",
                expected_identity=identity,
                expected_revision=self._expected_revision,
                expected_history=self._expected_history,
                cursor=cursor,
            ),
            cursor=cursor,
            require_pins=True,
        )

    def _observe_phase(self, acquire, *, cursor, require_pins):
        from branespace.data_layer.common.transactions.admission import CurrentStorageObservation
        from branespace.data_layer.common.transactions.phase import require_observation
        from branespace.kernel.domain.substrate.storage import CoreStoreIdentity

        with self._lock:
            try:
                revision, history = self._expected_revision, self._expected_history
                identity = (
                    revision.identity
                    if revision is not None
                    else (history.identity if history is not None else None)
                )
                if (
                    cursor is not None
                    and type(cursor) is not ProfilePreparationChangeCursor
                    or require_pins
                    and type(identity) is not CoreStoreIdentity
                    or identity is not None
                    and identity.store_id != self._expected_store_id
                    or history is not None
                    and history.identity != identity
                ):
                    raise ValueError
                with self._snapshot(protected=require_pins) as reader:
                    # SQLServer has no transaction READ ONLY mode. The closed
                    # supplied acquisition must preserve its verified DML witness.
                    witness = reader._transactions._observation_witness() if require_pins else None
                    if require_pins and witness is None:
                        raise ValueError
                    observation, frontier = acquire(reader, identity)
                    if require_pins and reader._transactions._observation_witness() != witness:
                        raise ValueError
                    if type(observation) is not CurrentStorageObservation:
                        raise ValueError
                    if identity is not None:
                        require_observation(
                            observation, identity=identity, revision=revision, history=history
                        )
                    if (
                        observation.history.identity.store_id != self._expected_store_id
                        or cursor is not None
                        and (
                            observation.cursor.sequence < cursor.sequence
                            or (observation.cursor.store_id, observation.cursor.history_id)
                            != (cursor.store_id, cursor.history_id)
                        )
                    ):
                        raise ValueError
                return frontier
            except BaseException as error:
                with suppress(BaseException):
                    self._discard()
                if not isinstance(error, Exception):
                    raise
                raise ProfilePreparationChangesUnavailable(
                    "profile_preparation_changes_unavailable"
                ) from None

    def read(self, *, cursor=None, max_events=512, runtime_only=False):
        return self._read_with_current_head(
            cursor=cursor, max_events=max_events, runtime_only=runtime_only
        )

    def _read_with_current_head(self, *, cursor=None, max_events=512, runtime_only=False):
        """Observe admission and relevant changes together before reusing metadata."""
        with self._lock:
            try:
                if self._closed or self._oauth_confirmation_only or self._current_admission_only:
                    raise ValueError
                if (
                    type(max_events) is not int
                    or not 1 <= max_events <= 4096
                    or type(runtime_only) is not bool
                    or cursor is not None
                    and type(cursor) is not ProfilePreparationChangeCursor
                ):
                    raise ValueError
                if (
                    cursor is None
                    and self._connections is not None
                    and type(self) is SQLServerProfilePreparationChangeReader
                    and getattr(self.observe_current, "__func__", None) is _ORIGINAL_OBSERVE_CURRENT
                ):
                    # The initial observation has no suffix. This independent native
                    # reader already acquires and validates the complete current head.
                    head = self.observe_current().cursor
                    return ProfilePreparationChanges(head, frozenset(), True, "initial_snapshot")
                if cursor is not None:
                    if (
                        type(self) is SQLServerProfilePreparationChangeReader
                        and getattr(self.observe_current, "__func__", None)
                        is _ORIGINAL_OBSERVE_CURRENT
                        and type(cursor.sequence) is int
                        and 0 <= cursor.sequence < 2**63
                    ):
                        from branespace.data_layer.sqlserver.transactions.fixed_reads import (
                            confirm_admission,
                        )

                        changes = confirm_admission(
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
            except BaseException as error:
                if not isinstance(error, Exception):
                    raise
                raise ProfilePreparationChangesUnavailable(
                    "profile_preparation_changes_unavailable"
                ) from None

    def _read_changes(self, *, cursor=None, max_events=512, runtime_only=False):
        with self._lock:
            try:
                with self._snapshot() as reader:
                    return reader.read(
                        cursor=cursor, max_events=max_events, runtime_only=runtime_only
                    )
            except BaseException as error:
                with suppress(BaseException):
                    self._discard()
                if not isinstance(error, Exception):
                    raise
                raise ProfilePreparationChangesUnavailable(
                    "profile_preparation_changes_unavailable"
                ) from None

    def read_runtime_history(self, *, cursor, **selectors):
        from .runtime_history import read_runtime_history

        with self._lock:
            try:
                if type(cursor) is not ProfilePreparationChangeCursor:
                    raise ValueError
                with self._snapshot() as reader:
                    observation = reader.read(cursor=cursor, runtime_only=True)
                    if observation.invalidate_all:
                        raise ValueError
                    return read_runtime_history(self._connection, **selectors)
            except BaseException as error:
                with suppress(BaseException):
                    self._discard()
                if not isinstance(error, Exception):
                    raise
                raise ProfilePreparationChangesUnavailable(
                    "profile_preparation_history_unavailable"
                ) from None

    def close(self):
        with self._lock:
            self._closed = True
            self._discard()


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


def _read(
    connection,
    expected_store_id,
    cursor,
    max_events,
    runtime_only,
    expected_history,
    *,
    expected_revision=None,
    transactions,
    observation=None,
    cursor_head=None,
):
    transactions.require_readable(connection)
    if observation is None:
        observation = read_current_admission(
            connection,
            transactions,
            expected_store_id=expected_store_id,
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
    suffix = (
        "FROM events WHERE sequence > %(start_sequence)s AND sequence <= %(end_sequence)s "
        "AND (event_type IN (SELECT value FROM (SELECT j.[value] AS value FROM "
        "OPENJSON(%(event_types)s) j) AS derived_0) OR source IN (SELECT value FROM "
        "(SELECT j.[value] AS value FROM OPENJSON(%(sources)s) j) AS derived_1)) "
        "ORDER BY sequence OFFSET 0 ROWS FETCH NEXT %(maximum)s ROWS ONLY"
    )
    parameters = {
        "start_sequence": cursor.sequence,
        "end_sequence": head[0],
        "event_types": json.dumps(event_types),
        "sources": json.dumps(sources),
        "maximum": max_events + 1,
    }
    rows = native_rows(
        connection,
        f"SELECT {_HEAD_COLUMNS}, (LEN((payload_json)+N'#')-1) AS payload_characters " + suffix,
        parameters,
    )
    if len(rows) > max_events:
        return reset("configuration_batch_overflow")
    if any(
        type(row["payload_characters"]) is not int or row["payload_characters"] < 0 for row in rows
    ):
        return reset("configuration_invalid")
    if sum(row["payload_characters"] for row in rows) > MAX_PREPARATION_PAYLOAD_BYTES:
        return reset("configuration_batch_overflow")
    if not rows:
        return ProfilePreparationChanges(current, frozenset(), False, None)
    # Repeat the bounded suffix in the same snapshot, avoiding one payload
    # round trip per event and a variable-size list of sequence parameters.
    payload_rows = native_rows(
        connection,
        "SELECT sequence, payload_json " + suffix,
        parameters,
    )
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
            if payload_bytes > MAX_PREPARATION_PAYLOAD_BYTES:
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


def _cursor_head(connection, sequence):
    return _head(
        native_row(
            connection,
            f"SELECT {_HEAD_COLUMNS} FROM events WHERE sequence = %(1)s",
            native_bindings((sequence,)),
        )
    )


_ORIGINAL_OBSERVE_CURRENT = SQLServerProfilePreparationChangeReader.observe_current

_OAUTH_SOURCE_CONFIRMATION_DISPATCH = (
    SQLServerProfilePreparationChangeReader,
    tuple(vars(SQLServerProfilePreparationChangeReader).items()),
)
