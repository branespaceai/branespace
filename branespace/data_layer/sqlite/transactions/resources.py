"""SQLite transport custody for one selected runtime, independent of its UOWs.

Physical objects remain exact sqlite3.Connection instances. Repositories receive
a fresh revocable logical facade; native validation uses the exact live facade.
Ordinary code cannot introduce attached databases, temporary schema or mutable
connection pragmas. Operator/schema maintenance remains outside this owner.
"""

import os
import sqlite3
import sys
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from stat import S_ISREG
from threading import Lock, get_ident

from branespace.data_layer.common.transactions.connections import ConnectionOwner
from branespace.data_layer.sqlite.database.manager import (
    DATABASE_BUSY_TIMEOUT_MS,
    SQLiteDatabaseSessionFactory,
    connect_existing_database,
    connect_readonly_database,
)
from branespace.data_layer.sqlite.runtime.schema import _DDL, runtime_authorizer
from branespace.data_layer.sqlite.transactions.native import _SQLiteRuntimeLease
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


def _deny(*_arguments):
    return sqlite3.SQLITE_DENY


@dataclass(slots=True)
class SQLiteCleanupReceipt:
    """Scope/transport cleanup, separate from the transaction's commit result."""

    confirmed: bool = False


@dataclass(frozen=True, slots=True)
class _SQLiteConnectionProfile:
    readonly: bool
    # Confirmation is a live reservation role, not different native settings.
    # Idle read transports can serve either role; an active lease still forces
    # confirmation onto a distinct physical connection through ConnectionOwner.
    confirmation: bool = field(compare=False)
    # Opening must obey this request's lock budget. The per-lease reset makes
    # otherwise identical healthy transports reusable across timeout budgets.
    opening_timeout_ms: int = field(compare=False, repr=False)
    closed_read: bool = False
    fixed_writer_timeout_ms: int | None = None


class SQLiteConnectionOwner:
    """One lazy physical owner shared by every ordinary selected-storage facet."""

    def __init__(
        self, path: Path, *, expected_identity=None, expected_revision=None, expected_history=None
    ):
        self._path = path
        self._pins = expected_identity, expected_revision, expected_history
        self._binding_lock = Lock()
        self._bound = None
        self._changed = False
        self._physical_revisions = {}
        self._owner = ConnectionOwner(
            binding=self._binding,
            opener=self._open,
            writer_root_limit=2,
            storage_identity=expected_identity
            or getattr(expected_revision, "identity", None)
            or getattr(expected_history, "identity", None),
        )
        self.fact_retention = self._owner.fact_retention
        self.changes = self._owner.changes
        self._owner._physical_profile_owner = self

    def _binding(self):
        try:
            path = self._path.expanduser().resolve(strict=True)
            status = path.stat()
            if not S_ISREG(status.st_mode):
                raise ValueError
            current = (path, status.st_dev, status.st_ino)
            with self._binding_lock:
                if self._bound is None:
                    self._bound = current
                elif self._bound != current:
                    self._changed = True
                if self._changed:
                    raise ValueError
            return current
        except OSError, ValueError:
            raise CoreStorageUnavailable(
                "Selected SQLite physical binding is unavailable."
            ) from None

    def require_binding(
        self, path, *, expected_identity=None, expected_revision=None, expected_history=None
    ):
        if Path(path) != self._path:
            raise CoreStorageUnavailable("SQLite facet belongs to another physical owner.")
        identity = expected_identity
        if identity is None and expected_revision is not None:
            identity = expected_revision.identity
        if identity is None and expected_history is not None:
            identity = expected_history.identity
        if any(
            configured is not None and requested != configured
            for configured, requested in zip(
                self._pins,
                (identity, expected_revision, expected_history),
                strict=True,
            )
        ):
            raise CoreStorageUnavailable("SQLite facet changed its selected admission pins.")

    @contextmanager
    def _open(self, profile, binding):
        readonly = profile.readonly
        opener = connect_readonly_database if readonly else connect_existing_database
        connection = opener(
            binding[0],
            check_same_thread=False,
            statement_cache=False,
            busy_timeout_ms=profile.opening_timeout_ms,
        )
        try:
            # Keep the bounded prompt graph working set in SQLite's page cache.
            # This is demand-allocated per reused transport, not retained facts
            # or authority. The existing physical-owner limit remains unchanged.
            connection.execute("PRAGMA cache_size=-16384").close()
            if self._binding() != binding:
                raise CoreStorageUnavailable(
                    "Selected SQLite physical binding changed while opening."
                )
            if readonly:
                connection.execute("PRAGMA query_only=ON").close()
            if self._pins[1] is not None:
                from branespace.data_layer.common.transactions.schema_current.maintenance import (
                    _head,
                )
                from branespace.data_layer.sqlite.runtime.history import read_current_admission
                from branespace.data_layer.sqlite.transactions.change_tracking import (
                    change_tracking_eligible,
                )
                from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot

                generation = self.changes.structure_generation
                with sqlite_read_snapshot(connection):
                    schema_revision = None
                    if _head(connection, "sqlite")["complete"] == 1:
                        observation = read_current_admission(
                            connection,
                            expected_identity=self._pins[0],
                            expected_revision=self._pins[1],
                            expected_history=self._pins[2],
                        )
                        if not change_tracking_eligible(connection):
                            raise CoreStorageUnavailable(
                                "SQLite committed-change structure is unavailable."
                            )
                        schema_revision = observation.schema_revision
                if generation != self.changes.structure_generation:
                    raise CoreStorageUnavailable(
                        "SQLite structure changed while opening a transport."
                    )
                self._physical_revisions[id(connection)] = connection, generation, schema_revision
            connection.set_authorizer(_deny)
            yield connection
        finally:
            self._physical_revisions.pop(id(connection), None)
            connection.close()

    def require_structure_revision(self, connection, revision):
        if self._pins[1] is None:
            return
        connection._require_live()
        native = connection._lease.connection
        profile = self._physical_revisions.get(id(native))
        if (
            profile is None
            or profile[0] is not native
            or profile[1] != self.changes.structure_generation
            or profile[2] is None
            or profile[2] != revision
        ):
            connection._lease.discard()
            self.changes.invalidate_structure()
            raise TransactionScopeError(
                "SQLite structural admission changed; reopen the physical connection."
            )

    def connection(
        self,
        *,
        readonly=False,
        wait_for_locks=True,
        confirmation=False,
        busy_timeout_ms=None,
        retirement=(),
        cleanup_receipt=None,
    ):
        return self._connection(
            readonly=readonly,
            wait_for_locks=wait_for_locks,
            confirmation=confirmation,
            busy_timeout_ms=busy_timeout_ms,
            retirement=retirement,
            cleanup_receipt=cleanup_receipt,
            closed_read=False,
        )

    def _closed_read_connection(self, *, retirement, confirmation=False):
        """Private fixed host acquisitions use this immutable profile."""
        return self._connection(
            readonly=True, retirement=retirement, closed_read=True, confirmation=confirmation
        )

    def _closed_write_connection(self, *, wait_for_locks, retirement):
        return self._connection(
            wait_for_locks=wait_for_locks,
            retirement=retirement,
            closed_read=False,
            closed_write=True,
        )

    @contextmanager
    def _connection(
        self,
        *,
        readonly=False,
        wait_for_locks=True,
        confirmation=False,
        busy_timeout_ms=None,
        retirement=(),
        closed_read,
        closed_write=False,
        cleanup_receipt=None,
    ):
        if os.environ.get("BRANESPACE_RND_SQLITE_ACQUISITIONS") == "1":
            sys.audit("branespace.sqlite.acquire", self._path, readonly, confirmation)
        timeout = (
            (DATABASE_BUSY_TIMEOUT_MS if wait_for_locks else 0)
            if busy_timeout_ms is None
            else busy_timeout_ms
        )
        if type(timeout) is not int or not 0 <= timeout <= DATABASE_BUSY_TIMEOUT_MS:
            raise ValueError("database busy timeout is invalid")
        with self._owner.lease(
            _SQLiteConnectionProfile(
                readonly, confirmation, timeout, closed_read, timeout if closed_write else None
            ),
            readonly=readonly,
            confirmation=confirmation,
            nonblocking=not wait_for_locks,
        ) as lease:
            connection = lease.connection
            facade = _SQLiteRuntimeLease(
                lease,
                resettable_attributes=("row_factory", "text_factory"),
                escape_methods=(
                    "blobopen",
                    "backup",
                    "deserialize",
                    "setlimit",
                    "setconfig",
                    "enable_load_extension",
                    "load_extension",
                    "create_function",
                    "create_aggregate",
                    "create_window_function",
                    "create_collation",
                    "set_progress_handler",
                    "set_trace_callback",
                    "set_authorizer",
                ),
            )
            thread, active = get_ident(), True

            def authorize(action, first, second, database, source):
                if not active or get_ident() != thread or action in _DDL:
                    return sqlite3.SQLITE_DENY
                if (
                    action == sqlite3.SQLITE_PRAGMA
                    and isinstance(first, str)
                    and first.lower() == "busy_timeout"
                    and second is not None
                ):
                    facade._invalidate_writer_settings()
                if closed_read and action in (
                    sqlite3.SQLITE_PRAGMA,
                    sqlite3.SQLITE_TRANSACTION,
                    sqlite3.SQLITE_SAVEPOINT,
                ):
                    return sqlite3.SQLITE_DENY
                if action == sqlite3.SQLITE_PRAGMA and first not in (
                    "busy_timeout",
                    "database_list",
                    "schema_version",
                    "data_version",
                    "foreign_key_check",
                ):
                    return sqlite3.SQLITE_DENY
                if (
                    action == sqlite3.SQLITE_PRAGMA
                    and second is not None
                    and first
                    not in (
                        "busy_timeout",
                        "foreign_key_check",
                    )
                ):
                    return sqlite3.SQLITE_DENY
                if action != sqlite3.SQLITE_PRAGMA:
                    return runtime_authorizer(action, first, second, database, source)
                return sqlite3.SQLITE_OK

            failed = False
            try:
                connection.set_authorizer(authorize)
                if not closed_read and not closed_write:
                    connection.execute(f"PRAGMA busy_timeout={timeout}").close()
                    if not readonly:
                        facade._offer_writer_settings(self._binding()[0], timeout)
                yield facade
            except BaseException:
                failed = True
                lease.discard()
                raise
            finally:
                active = False
                leaked = False
                clean = True
                cleanup_failed = False
                acknowledged = any(manager.acknowledged_commit for manager in retirement)
                try:
                    leaked = connection.in_transaction
                    for manager in retirement:
                        try:
                            clean = manager.retire() and clean
                        except BaseException:
                            clean = False
                            cleanup_failed = True
                            lease.cleanup_failed()
                    if not clean:
                        lease.discard()
                    if not failed and clean and not leaked and not facade.discarded:
                        if (
                            connection.isolation_level is not None
                            or connection.autocommit != sqlite3.LEGACY_TRANSACTION_CONTROL
                        ):
                            raise TransactionScopeError(
                                "SQLite lease changed native transaction mode."
                            )
                        connection.row_factory = sqlite3.Row
                        connection.text_factory = str
                        # The borrowing phase has retired its own guard by now.
                        connection.set_authorizer(_deny)
                except BaseException:
                    # Do not rewrite an acknowledged commit as a failure.
                    clean = False
                    cleanup_failed = True
                    lease.cleanup_failed()
                finally:
                    try:
                        facade.retire()
                    except BaseException:
                        clean = False
                        cleanup_failed = True
                        lease.cleanup_failed()
                if leaked:
                    lease.cleanup_failed()
                    if not failed:
                        raise TransactionScopeError(
                            "SQLite lease ended with an active transaction."
                        )
                elif not failed and clean and not facade.discarded:
                    lease.mark_reusable()
                if cleanup_failed and not failed and not acknowledged:
                    raise CoreStorageUnavailable("SQLite read cleanup could not be confirmed.")
        if self._owner.state().cleanup_failures and not acknowledged:
            # The owner may have discovered failure while closing a discarded
            # transport after logical cleanup. Reads must not release success.
            raise CoreStorageUnavailable("SQLite read cleanup could not be confirmed.")
        if cleanup_receipt is not None:
            cleanup_receipt.confirmed = (
                clean and not failed and not leaked and not self._owner.state().cleanup_failures
            )

    def close(self):
        self._owner.close()

    def state(self):
        return self._owner.state()


@contextmanager
def ordinary_connection(
    path,
    *,
    owner=None,
    readonly=False,
    wait_for_locks=True,
    confirmation=False,
    statement_cache=True,
    busy_timeout_ms=None,
    retirement=(),
    cleanup_receipt=None,
    expected_identity=None,
    expected_revision=None,
    expected_history=None,
):
    """Borrow from composition; standalone utility constructors remain one-shot."""
    if owner is not None:
        owner.require_binding(
            path,
            expected_identity=expected_identity,
            expected_revision=expected_revision,
            expected_history=expected_history,
        )
        with owner.connection(
            readonly=readonly,
            wait_for_locks=wait_for_locks,
            confirmation=confirmation,
            busy_timeout_ms=busy_timeout_ms,
            retirement=retirement,
            cleanup_receipt=cleanup_receipt,
        ) as connection:
            yield connection
        return
    if os.environ.get("BRANESPACE_RND_SQLITE_ACQUISITIONS") == "1":
        sys.audit("branespace.sqlite.acquire", path, readonly, confirmation)
    if busy_timeout_ms is not None:
        opener = connect_readonly_database if readonly else connect_existing_database
        opener = closing(opener(path, busy_timeout_ms=busy_timeout_ms))
    else:
        sessions = SQLiteDatabaseSessionFactory(path, statement_cache=statement_cache)
        opener = (
            sessions.readonly(wait_for_locks=wait_for_locks)
            if readonly
            else sessions.existing()
            if wait_for_locks
            else sessions.nonblocking_existing()
        )
    clean = True
    with opener as connection:
        try:
            yield connection
        finally:
            for manager in retirement:
                clean = manager.retire() and clean
    if cleanup_receipt is not None:
        cleanup_receipt.confirmed = clean
