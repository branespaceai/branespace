"""Explicit operator-managed SQLite lifecycle; optional, same-host R&D profile."""

from __future__ import annotations

import hashlib
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from threading import get_ident

from branespace.data_layer.sqlite.database.manager import (
    Migration,
    applied_migrations,
    load_migrations,
    migration_compatibility_problem,
    split_sql_statements,
    validate_migration_statements,
)
from branespace.data_layer.sqlite.runtime.initialization import read_core_store_identity
from branespace.data_layer.sqlite.runtime.locks import FileLock, file_lock
from branespace.data_layer.sqlite.runtime.schema import SCHEMA, SCHEMA_CHECKSUM, runtime_authorizer
from branespace.data_layer.sqlite.transactions.native import _SQLiteRuntimeLease
from branespace.kernel.ports.substrate.namespace import (
    NamespaceAdmissionError,
    NamespaceStamp,
)
from branespace.kernel.services.runtime.namespace_lifecycle import (
    require_admission,
    require_transition,
)


class SQLiteManagedNamespace:
    """Operator authority is possession of this exact protected database path.

    This object contains maintenance authority and must not reach HTTP services.
    Runtime receives only a service handle and restricted connection factory.
    Lock files must remain in their protected directory and must never be deleted
    while any process is active. Copied databases need explicit history fencing.
    """

    def __init__(self, path: Path, *, expected_store_id: str) -> None:
        self.path = path.resolve(strict=True)
        if self.path.stat().st_nlink != 1:
            raise NamespaceAdmissionError("Managed SQLite requires a single-link database file.")
        self.expected_store_id = expected_store_id
        self._owner_path = self.path.with_name(self.path.name + ".managed-owner.lock")
        self._barrier_path = self.path.with_name(self.path.name + ".managed-barrier.lock")

    @contextmanager
    def _connection(self, *, runtime: bool = False) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path, isolation_level=None, timeout=1)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        if runtime:
            connection.set_authorizer(runtime_authorizer)
        try:
            yield connection
        finally:
            connection.close()

    def runtime_connection(self):
        return self._connection(runtime=True)

    def _require_file(self) -> None:
        if self.path.stat().st_nlink != 1:
            raise NamespaceAdmissionError("Managed SQLite requires a single-link database file.")

    @staticmethod
    def _require_core_history(connection) -> None:
        if migration_compatibility_problem(
            applied=applied_migrations(connection), expected=load_migrations()
        ):
            raise NamespaceAdmissionError("Core schema history is incompatible with this runtime.")

    def _core_identity(self, connection):
        try:
            identity = read_core_store_identity(connection)
            if identity.store_id != self.expected_store_id:
                raise ValueError
            return identity
        except Exception:
            raise NamespaceAdmissionError(
                "Selected canonical Core namespace identity differs."
            ) from None

    def provision(self) -> NamespaceStamp:
        self._require_file()
        with (
            file_lock(self._owner_path),
            file_lock(self._barrier_path),
            self._connection() as connection,
        ):
            self._require_core_history(connection)
            identity = self._core_identity(connection)
            existing = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE name = 'managed_namespace_history'"
            ).fetchone()
            if existing:
                return self._state(connection)[0]
            # All lifecycle DDL and its first identity commit atomically.
            connection.executescript("BEGIN IMMEDIATE;\n" + SCHEMA)
            try:
                stamp = NamespaceStamp(identity.store_id, identity.history_id, 0)
                self._append(connection, stamp, "ready")
                connection.execute("COMMIT")
            except BaseException:
                connection.rollback()
                raise
            return stamp

    def _state(self, connection) -> tuple[NamespaceStamp, str]:
        identity = self._core_identity(connection)
        row = connection.execute(
            "SELECT * FROM managed_namespace_history ORDER BY revision DESC LIMIT 1"
        ).fetchone()
        if row is None or (row["store_id"], row["history_id"]) != (
            identity.store_id,
            identity.history_id,
        ):
            raise NamespaceAdmissionError("Managed namespace identity is unavailable.")
        if row["schema_checksum"] != SCHEMA_CHECKSUM:
            raise NamespaceAdmissionError("Managed lifecycle schema is incompatible.")
        return NamespaceStamp(row["store_id"], row["history_id"], row["generation"]), row["phase"]

    @staticmethod
    def _append(connection, stamp, phase) -> None:
        connection.execute(
            "INSERT INTO managed_namespace_history "
            "(store_id, history_id, generation, phase, schema_checksum) VALUES (?, ?, ?, ?, ?)",
            (stamp.store_id, stamp.history_id, stamp.generation, phase, SCHEMA_CHECKSUM),
        )

    def start_service(self) -> SQLiteManagedService:
        self._require_file()
        owner = FileLock(self._owner_path)
        try:
            with file_lock(self._barrier_path), self._connection() as connection:
                connection.execute("BEGIN IMMEDIATE")
                self._require_core_history(connection)
                current, phase = self._state(connection)
                if phase != "ready":
                    raise NamespaceAdmissionError("Managed namespace requires maintenance.")
                stamp = NamespaceStamp(current.store_id, current.history_id, current.generation + 1)
                self._append(connection, stamp, phase)
                connection.execute("COMMIT")
            return SQLiteManagedService(self, stamp, owner)
        except BaseException:
            owner.close()
            raise

    def drain(self) -> NamespaceStamp:
        self._require_file()
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            stamp, phase = self._state(connection)
            if phase == "ready":
                require_transition(phase, "draining")
                self._append(connection, stamp, "draining")
            elif phase != "draining":
                raise NamespaceAdmissionError("Namespace is not ready to drain.")
            connection.execute("COMMIT")
            return stamp

    @contextmanager
    def maintenance(self, *, repair: bool = False):
        self._require_file()
        with file_lock(self._barrier_path), self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            stamp, phase = self._state(connection)
            if repair and phase == "migrating":
                self._append(connection, stamp, "recovery")
                phase = "recovery"
            if phase != ("recovery" if repair else "draining"):
                raise NamespaceAdmissionError("Explicit drain or recovery admission is required.")
            require_transition(phase, "migrating")
            self._append(connection, stamp, "migrating")
            connection.execute("COMMIT")
            migration = SQLiteMaintenanceSession(connection)
            try:
                yield migration
                migration.require_settled()
                self._require_core_history(connection)
            except BaseException:
                connection.rollback()
                self._append(connection, stamp, "recovery")
                raise
            else:
                next_stamp = NamespaceStamp(stamp.store_id, stamp.history_id, stamp.generation + 1)
                self._append(connection, next_stamp, "ready")

    def inspect(self) -> tuple[NamespaceStamp, str]:
        with self._connection() as connection:
            return self._state(connection)

    def operator_admission(self) -> SQLiteManagedOperator:
        self._require_file()
        with file_lock(self._barrier_path, shared=True), self._connection() as connection:
            self._require_core_history(connection)
            stamp, phase = self._state(connection)
            require_admission(current=stamp, expected=stamp, phase=phase)
        return SQLiteManagedOperator(self, stamp)


def _require_sqlite_session(namespace, session):
    from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
        SQLiteConversationSession,
    )

    if not isinstance(session, SQLiteConversationSession):
        raise NamespaceAdmissionError("Managed namespace requires its exact adapter session.")
    connection = session._connection
    if connection.in_transaction:
        raise NamespaceAdmissionError("Managed admission must precede the data transaction.")
    paths = connection.execute("PRAGMA database_list").fetchall()
    main = next((Path(row[2]) for row in paths if row[1] == "main"), None)
    if main is None or not main.samefile(namespace.path) or namespace.path.stat().st_nlink != 1:
        raise NamespaceAdmissionError("Managed session belongs to a different namespace.")
    return connection


def _require_runtime_guard(connection, *, transactions=None):
    from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork

    if transactions is not None:
        if (
            type(transactions) is not SQLiteUnitOfWork
            or transactions._connection is not connection
            or transactions._retired
        ):
            raise NamespaceAdmissionError(
                "Managed admission requires its native transaction owner."
            )
        if transactions._phase_guard is not None:
            if (
                not transactions._phase_guard_active
                or transactions._phase_guard_thread != get_ident()
            ):
                raise NamespaceAdmissionError("Managed admission lost its native phase guard.")
            if type(connection) is _SQLiteRuntimeLease:
                connection.require_runtime_profile()
            return
    if type(connection) is _SQLiteRuntimeLease:
        # Keep the selected owner's stronger lease/thread/settings guard intact.
        # Replacing it is a native escape and deliberately retires the transport.
        connection.require_runtime_profile()
    elif type(connection) is sqlite3.Connection:
        connection.set_authorizer(runtime_authorizer)
    else:
        raise NamespaceAdmissionError("Managed admission requires its exact runtime connection.")


class SQLiteManagedOperator:
    """Explicit same-user captain custody; never claims the service owner lock."""

    def __init__(self, namespace, stamp):
        self._namespace = namespace
        self.stamp = stamp
        self._closed = False
        self._admitted_connections: set[int] = set()

    def _require_open(self):
        if self._closed:
            raise NamespaceAdmissionError("Managed operator handle is closed.")

    @contextmanager
    def admission(self, session):
        self._require_open()
        connection = _require_sqlite_session(self._namespace, session)
        with file_lock(self._namespace._barrier_path, shared=True):
            self._require_open()
            _require_runtime_guard(connection, transactions=session.transactions)
            current, phase = self._namespace._state(connection)
            require_admission(current=current, expected=self.stamp, phase=phase)
            identity = id(connection)
            if identity in self._admitted_connections:
                raise NamespaceAdmissionError("Nested managed operator admission is unsupported.")
            self._admitted_connections.add(identity)
            try:
                yield
            finally:
                self._admitted_connections.discard(identity)

    def validate_transaction(self, session, scope):
        self._require_open()
        if id(session._connection) not in self._admitted_connections:
            raise NamespaceAdmissionError("Current authority requires active operator admission.")
        session.require_participants(scope)
        current, phase = self._namespace._state(session._connection)
        require_admission(current=current, expected=self.stamp, phase=phase)

    def close(self):
        self._closed = True


class SQLiteManagedService:
    def __init__(self, namespace, stamp, owner) -> None:
        self._namespace = namespace
        self.stamp = stamp
        self._owner = owner
        self._admitted_connections: set[int] = set()

    def admission(self, session):
        return self._admission(session)

    def _fixed_admission(self, session, acquisition):
        return self._admission(session, acquisition)

    def _admission_state(self, session, acquisition):
        if acquisition is not None:
            from branespace.data_layer.common.agent_custody.managed.namespace import (
                fixed_namespace_state,
            )

            return fixed_namespace_state(acquisition, self, session)
        return self._namespace._state(session._connection)

    @contextmanager
    def _admission(self, session, acquisition=None):
        connection = _require_sqlite_session(self._namespace, session)
        self._owner.require_active()
        with file_lock(self._namespace._barrier_path, shared=True):
            self._owner.require_active()
            if acquisition is None:
                _require_runtime_guard(connection, transactions=session.transactions)
            else:
                acquisition.require_runtime_guard(self, session)
            current, phase = self._admission_state(session, acquisition)
            require_admission(current=current, expected=self.stamp, phase=phase)
            identity = id(connection)
            if identity in self._admitted_connections:
                raise NamespaceAdmissionError("Nested managed admission is not supported.")
            self._admitted_connections.add(identity)
            try:
                yield
            finally:
                self._admitted_connections.discard(identity)

    def validate_transaction(self, session, scope):
        self._validate_transaction(session, scope)

    def _fixed_validate_transaction(self, session, scope, acquisition):
        self._validate_transaction(session, scope, acquisition)

    def _validate_transaction(self, session, scope, acquisition=None):
        if id(session._connection) not in self._admitted_connections:
            raise NamespaceAdmissionError("Current authority requires active managed admission.")
        if acquisition is None:
            session.require_participants(scope)
        else:
            session._require_read_participants()
            session.transactions.require_active_for_connection(
                scope, connection=session._connection
            )
        self._owner.require_active()
        current, phase = self._admission_state(session, acquisition)
        require_admission(current=current, expected=self.stamp, phase=phase)

    def close(self) -> None:
        self._owner.close()


class SQLiteMaintenanceSession:
    def __init__(self, connection) -> None:
        self._connection = connection

    def apply_sql(self, step_id: str, sql: str) -> None:
        migration = Migration(version=step_id, name=step_id, sql=sql)
        statements = split_sql_statements(migration)
        validate_migration_statements(migration, statements)
        checksum = hashlib.sha256(sql.encode()).hexdigest()
        previous = self._connection.execute(
            "SELECT checksum, outcome FROM managed_migration_steps "
            "WHERE step_id = ? ORDER BY revision DESC LIMIT 1",
            (step_id,),
        ).fetchone()
        if previous is not None:
            if previous["checksum"] != checksum or previous["outcome"] != "applied":
                raise NamespaceAdmissionError("Migration step needs explicit verified repair.")
            return
        self._connection.execute(
            "INSERT INTO managed_migration_steps (step_id, checksum, outcome) VALUES (?, ?, 'started')",
            (step_id, checksum),
        )
        # SQLite keeps each script atomic. Completed earlier steps remain
        # committed; a failed step stays visibly unresolved until operator repair.
        try:
            self._connection.execute("BEGIN IMMEDIATE")
            for statement in statements:
                self._connection.execute(statement)
            self._connection.execute("COMMIT")
        except BaseException:
            self._connection.rollback()
            raise
        self._connection.execute(
            "INSERT INTO managed_migration_steps (step_id, checksum, outcome) VALUES (?, ?, 'applied')",
            (step_id, checksum),
        )

    def confirm_repair(self, step_id: str, checksum: str, verify: Callable[[], bool]) -> None:
        row = self._connection.execute(
            "SELECT checksum, outcome FROM managed_migration_steps "
            "WHERE step_id = ? ORDER BY revision DESC LIMIT 1",
            (step_id,),
        ).fetchone()
        if (
            row is None
            or row["checksum"] != checksum
            or row["outcome"] != "started"
            or verify() is not True
        ):
            raise NamespaceAdmissionError("Migration repair has not been proved.")
        self._connection.execute(
            "INSERT INTO managed_migration_steps (step_id, checksum, outcome) VALUES (?, ?, 'applied')",
            (step_id, checksum),
        )

    def require_settled(self) -> None:
        row = self._connection.execute(
            "SELECT 1 FROM managed_migration_steps s WHERE outcome = 'started' AND NOT EXISTS "
            "(SELECT 1 FROM managed_migration_steps a WHERE a.step_id = s.step_id "
            "AND a.checksum = s.checksum AND a.outcome = 'applied' AND a.revision > s.revision) LIMIT 1"
        ).fetchone()
        if row is not None:
            raise NamespaceAdmissionError("Migration history has an unresolved step.")
