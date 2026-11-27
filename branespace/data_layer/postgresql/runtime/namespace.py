"""Operator-controlled PostgreSQL generation and session-lock migration barrier."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from contextlib import contextmanager

from branespace.data_layer.postgresql.database.connection import (
    PostgreSQLDestination,
    _discard_after_custody_failure,
    open_connection,
)
from branespace.data_layer.postgresql.database.schema import (
    inspect_conversation_proof,
    inspect_core_identity,
)
from branespace.data_layer.postgresql.runtime.history import (
    PostgreSQLHistoryReader,
    history_snapshot,
)
from branespace.data_layer.postgresql.runtime.schema import SCHEMA, SCHEMA_CHECKSUM
from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.namespace import NamespaceAdmissionError, NamespaceStamp
from branespace.kernel.services.runtime.namespace_lifecycle import (
    require_admission,
    require_transition,
)

from .privileges import CORE_PROTECTED_TABLES


class _RuntimeNamespace:
    def __init__(
        self,
        runtime: PostgreSQLDestination,
        expected_store_id: str,
        *,
        expected_identity=None,
        expected_revision=None,
        expected_history=None,
    ):
        self._runtime = runtime
        self._custody_failed = False
        self.expected_store_id = expected_store_id
        self.expected_identity = expected_identity
        self.expected_revision = expected_revision
        self.expected_history = expected_history
        # Collisions only deny unrelated availability; they never admit overlap.
        self._prefix = "branespace.managed:" + runtime.namespace + ":"

    def _require_custody(self):
        if self._custody_failed:
            raise NamespaceAdmissionError("Managed namespace custody is no longer usable.")

    @contextmanager
    def _lock(self, connection, name: str, *, shared: bool = False):
        self._require_custody()
        suffix = "_shared" if shared else ""
        key = self._prefix + name
        acquired = connection.execute(
            f"SELECT pg_try_advisory_lock{suffix}(hashtextextended(%s, 0)) AS acquired", (key,)
        ).fetchone()["acquired"]
        if not acquired:
            raise NamespaceAdmissionError("Managed namespace is already in use.")
        try:
            yield
        except BaseException as primary:
            try:
                self._unlock(connection, suffix, key)
            except BaseException:
                self._custody_failed = True
                _discard_after_custody_failure(connection, primary=primary)
            raise
        else:
            try:
                self._unlock(connection, suffix, key)
            except BaseException as error:
                # Invalidate before close, even when native discard also fails.
                self._custody_failed = True
                _discard_after_custody_failure(
                    connection, primary=error if not isinstance(error, Exception) else None
                )
                if not isinstance(error, Exception):
                    raise

    @staticmethod
    def _unlock(connection, suffix, key):
        if not connection.closed:
            result = connection.execute(
                f"SELECT pg_advisory_unlock{suffix}(hashtextextended(%s, 0)) AS released", (key,)
            ).fetchone()
            if not result["released"]:
                raise NamespaceAdmissionError("Managed barrier ownership was lost.")

    def _state(self, connection):
        self._require_custody()
        with history_snapshot(connection):
            history = PostgreSQLHistoryReader(
                connection,
                PostgreSQLUnitOfWork(connection),
                expected_store_id=self.expected_store_id,
            ).require_current(self.expected_history)
            identity = history.identity
            if self.expected_identity is not None and identity != self.expected_identity:
                raise NamespaceAdmissionError(
                    "Managed canonical identity differs from its binding."
                )
            row = connection.execute(
                "SELECT * FROM managed_namespace_history ORDER BY revision DESC LIMIT 1"
            ).fetchone()
            if row is None or (row["store_id"], row["history_id"]) != (
                identity.store_id,
                history.history_id,
            ):
                raise NamespaceAdmissionError("Managed namespace identity is unavailable.")
            if row["schema_checksum"] != SCHEMA_CHECKSUM:
                raise NamespaceAdmissionError("Managed lifecycle schema is incompatible.")
            return NamespaceStamp(row["store_id"], row["history_id"], row["generation"]), row[
                "phase"
            ]

    def _require_current_core(self, connection):
        inspect_conversation_proof(connection, expected_store_id=self.expected_store_id)
        if self.expected_revision is not None:
            from branespace.data_layer.postgresql.runtime.provider_selection import (
                require_selected_revision,
            )

            require_selected_revision(connection, self.expected_revision)

    def _require_runtime_privileges(self, connection):
        from .privileges import require_runtime_privileges

        try:
            require_runtime_privileges(
                connection, self._runtime, protected_tables=_PROTECTED_TABLES
            )
        except CoreStorageUnavailable:
            raise NamespaceAdmissionError(
                "Managed runtime role has maintenance authority."
            ) from None

    @staticmethod
    def _append(connection, stamp, phase):
        connection.execute(
            "INSERT INTO managed_namespace_history "
            "(store_id, history_id, generation, phase, schema_checksum) VALUES (%s, %s, %s, %s, %s)",
            (stamp.store_id, stamp.history_id, stamp.generation, phase, SCHEMA_CHECKSUM),
        )


class PostgreSQLManagedNamespace(_RuntimeNamespace):
    """Separate operator/runtime credentials; no automatic takeover or DDL at boot.

    Session advisory locks are tied to live database connections. A shared
    admission survives loss of the owner's connection until that bounded action
    settles; exclusive generation replacement cannot overtake it. No heartbeat
    can claim to abort SQL or an already dispatched external effect.
    """

    def __init__(
        self,
        operator: PostgreSQLDestination,
        runtime: PostgreSQLDestination,
        *,
        expected_store_id: str,
        expected_identity=None,
        expected_revision=None,
        expected_history=None,
    ) -> None:
        if (operator.host, operator.port, operator.database, operator.namespace) != (
            runtime.host,
            runtime.port,
            runtime.database,
            runtime.namespace,
        ) or operator.user == runtime.user:
            raise ValueError("Managed runtime requires a separate role on the exact destination.")
        self._operator = operator
        super().__init__(
            runtime,
            expected_store_id,
            expected_identity=expected_identity,
            expected_revision=expected_revision,
            expected_history=expected_history,
        )

    def provision(self) -> NamespaceStamp:
        with (
            open_connection(self._operator) as connection,
            self._lock(connection, "owner"),
            self._lock(connection, "barrier"),
            connection.transaction(),
        ):
            identity = inspect_core_identity(connection, expected_store_id=self.expected_store_id)
            existing = connection.execute(
                "SELECT to_regclass('managed_namespace_history') AS name"
            ).fetchone()["name"]
            if existing:
                return self._state(connection)[0]
            connection.execute(SCHEMA)
            stamp = NamespaceStamp(identity.store_id, identity.history_id, 0)
            self._append(connection, stamp, "ready")
            return stamp

    def provision_runtime_access(self) -> None:
        """Explicit operator setup for the existing runtime role on this namespace.

        No credentials or roles are created. Header/schema/lifecycle custody is
        read-only; DML is granted only on this selected Core namespace's tables.
        Inherited or external maintenance authority still fails admission.
        """
        with (
            open_connection(self._operator) as connection,
            self._lock(connection, "barrier"),
        ):
            self._require_current_core(connection)
            self._state(connection)
            _grant_runtime_access(connection, self._runtime)

    def start_service(self) -> PostgreSQLManagedService:
        context = open_connection(self._runtime)
        connection = context.__enter__()
        owner = self._lock(connection, "owner")
        try:
            self._require_runtime_privileges(connection)
            owner.__enter__()
            with (
                open_connection(self._operator) as control,
                self._lock(control, "barrier"),
                self._lock(control, "control"),
                control.transaction(),
            ):
                self._require_current_core(control)
                current, phase = self._state(control)
                if phase != "ready":
                    raise NamespaceAdmissionError("Managed namespace requires maintenance.")
                stamp = NamespaceStamp(current.store_id, current.history_id, current.generation + 1)
                self._append(control, stamp, phase)
            self._require_custody()
            access = _RuntimeNamespace(
                self._runtime,
                self.expected_store_id,
                expected_identity=self.expected_identity,
                expected_revision=self.expected_revision,
                expected_history=self.expected_history,
            )
            return PostgreSQLManagedService(access, stamp, connection, context, owner)
        except BaseException:
            context.__exit__(None, None, None)
            raise

    def drain(self) -> NamespaceStamp:
        with (
            open_connection(self._operator) as connection,
            self._lock(connection, "control"),
            connection.transaction(),
        ):
            row = connection.execute(
                "SELECT singleton FROM core_write_serialization WHERE singleton = 1 FOR UPDATE"
            ).fetchone()
            if row is None:
                raise NamespaceAdmissionError("Core transaction exclusion is unavailable.")
            stamp, phase = self._state(connection)
            if phase == "ready":
                require_transition(phase, "draining")
                self._append(connection, stamp, "draining")
            elif phase != "draining":
                raise NamespaceAdmissionError("Namespace is not ready to drain.")
            return stamp

    def resume_after_drain(self) -> NamespaceStamp:
        """Explicitly resume the unchanged admitted store after a completed drain.

        The owner exclusion prevents takeover of a live service. The existing
        maintenance owner supplies the barrier, settled-step check and newer
        READY generation; this path performs no DDL or history transition.
        """
        with (
            open_connection(self._operator) as connection,
            self._lock(connection, "owner"),
        ):
            with self._lock(connection, "barrier"):
                self._require_current_core(connection)
                stamp, phase = self._state(connection)
                with open_connection(self._runtime) as runtime:
                    self._require_runtime_privileges(runtime)
                if phase == "ready":
                    return stamp
                if phase != "draining":
                    raise NamespaceAdmissionError("Only a settled drain can explicitly resume.")
            with self.maintenance() as maintenance:
                self._require_current_core(maintenance._connection)
                current, phase = self._state(maintenance._connection)
                if current != stamp or phase != "migrating":
                    raise NamespaceAdmissionError("Drained namespace changed before resume.")
            return NamespaceStamp(stamp.store_id, stamp.history_id, stamp.generation + 1)

    @contextmanager
    def maintenance(self, *, repair: bool = False):
        with (
            open_connection(self._operator, migration_statements=True) as connection,
            self._lock(connection, "barrier"),
            self._lock(connection, "control"),
        ):
            with connection.transaction():
                stamp, phase = self._state(connection)
                if repair and phase == "migrating":
                    self._append(connection, stamp, "recovery")
                    phase = "recovery"
                if phase != ("recovery" if repair else "draining"):
                    raise NamespaceAdmissionError(
                        "Explicit drain or recovery admission is required."
                    )
                require_transition(phase, "migrating")
                self._append(connection, stamp, "migrating")
            session = PostgreSQLMaintenanceSession(
                connection, self._runtime, lambda: self._require_current_core(connection)
            )
            try:
                yield session
                session.require_settled()
                inspect_conversation_proof(connection, expected_store_id=self.expected_store_id)
            except BaseException:
                # If the connection is lost, 'migrating' itself remains a
                # closed recovery state; it never reopens automatically.
                if not connection.closed:
                    self._append(connection, stamp, "recovery")
                raise
            else:
                next_stamp = NamespaceStamp(stamp.store_id, stamp.history_id, stamp.generation + 1)
                self._append(connection, next_stamp, "ready")

    def enroll_anchor(self, enrollment, *, departed):
        """Commit first-backup anchor binding under exact drained native exclusion.

        An unknown COMMIT remains unknown. Calling again inspects the same
        enrollment and never changes an already enrolled anchor or history.
        """
        from branespace.data_layer.postgresql.runtime.history import PostgreSQLHistoryStore
        from branespace.kernel.domain.substrate.storage import CoreAnchorEnrollment

        if type(enrollment) is not CoreAnchorEnrollment or (
            enrollment.identity.store_id,
            enrollment.identity.history_id,
        ) != (departed.store_id, departed.history_id):
            raise NamespaceAdmissionError("Anchor enrollment target is invalid.")
        with (
            open_connection(self._operator) as connection,
            self._lock(connection, "owner"),
            self._lock(connection, "barrier"),
            self._lock(connection, "control"),
        ):
            self._require_current_core(connection)
            transactions = PostgreSQLUnitOfWork(connection)
            with transactions.transaction() as scope:
                row = connection.execute(
                    "SELECT * FROM managed_namespace_history ORDER BY revision DESC LIMIT 1"
                ).fetchone()
                if row is None or (
                    row["store_id"],
                    row["history_id"],
                    row["generation"],
                    row["phase"],
                    row["schema_checksum"],
                ) != (
                    departed.store_id,
                    departed.history_id,
                    departed.generation,
                    "draining",
                    SCHEMA_CHECKSUM,
                ):
                    raise NamespaceAdmissionError(
                        "Anchor enrollment requires exact drained custody."
                    )
                return PostgreSQLHistoryStore(connection, transactions).enroll_anchor(
                    enrollment, scope=scope
                )

    @contextmanager
    def capture(self, *, expected_history, departed):
        """Retain native exclusion around one exact drained deployment's snapshots."""
        from branespace.data_layer.postgresql.runtime.restore import PostgreSQLCaptureLease

        if expected_history.anchor_id is None or (
            expected_history.identity.store_id,
            expected_history.history_id,
        ) != (departed.store_id, departed.history_id):
            raise NamespaceAdmissionError("Capture requires exact enrolled history.")
        with (
            open_connection(self._operator) as connection,
            self._lock(connection, "owner"),
            self._lock(connection, "barrier"),
            self._lock(connection, "control"),
        ):
            self._require_current_core(connection)
            with history_snapshot(connection):
                PostgreSQLHistoryReader(
                    connection,
                    PostgreSQLUnitOfWork(connection),
                    expected_store_id=self.expected_store_id,
                ).require_current(expected_history)
                row = connection.execute(
                    "SELECT * FROM managed_namespace_history ORDER BY revision DESC LIMIT 1"
                ).fetchone()
                if row is None or (
                    row["store_id"],
                    row["history_id"],
                    row["generation"],
                    row["phase"],
                    row["schema_checksum"],
                ) != (
                    departed.store_id,
                    departed.history_id,
                    departed.generation,
                    "draining",
                    SCHEMA_CHECKSUM,
                ):
                    raise NamespaceAdmissionError("Capture requires the exact drained generation.")
            lease = PostgreSQLCaptureLease(self, connection, expected_history, departed)
            try:
                yield lease
            finally:
                lease.close()

    @contextmanager
    def restoration(self, *, expected_history, departed, recovery=False):
        """Own native exclusion without implicitly publishing any READY state.

        The application must already hold its exact closed external-anchor intent.
        Recovery inspects the candidate's supplied history; it never repeats a
        native replacement or derives a different departed generation.
        """
        from branespace.data_layer.postgresql.runtime.restore import PostgreSQLRestoreLease

        if (
            expected_history.anchor_id is None
            or expected_history.identity.store_id != self.expected_store_id
            or departed.store_id != self.expected_store_id
            or not recovery
            and departed.history_id != expected_history.history_id
            or type(recovery) is not bool
        ):
            raise NamespaceAdmissionError("Restore exclusion target is invalid.")
        with (
            open_connection(self._operator) as connection,
            self._lock(connection, "owner"),
            self._lock(connection, "barrier"),
            self._lock(connection, "control"),
        ):
            self._require_current_core(connection)
            with connection.transaction():
                connection.execute(
                    "SELECT singleton FROM core_write_serialization WHERE singleton = 1 FOR UPDATE"
                ).fetchone()
                current_history = PostgreSQLHistoryReader(
                    connection,
                    PostgreSQLUnitOfWork(connection),
                    expected_store_id=self.expected_store_id,
                ).require_current(expected_history)
                row = connection.execute(
                    "SELECT * FROM managed_namespace_history ORDER BY revision DESC LIMIT 1"
                ).fetchone()
                if (
                    row is None
                    or row["schema_checksum"] != SCHEMA_CHECKSUM
                    or (row["store_id"], row["history_id"])
                    != (self.expected_store_id, current_history.history_id)
                ):
                    raise NamespaceAdmissionError("Restore namespace provenance differs.")
                stamp = NamespaceStamp(row["store_id"], row["history_id"], row["generation"])
                if not recovery and (stamp != departed or row["phase"] != "draining"):
                    raise NamespaceAdmissionError("Restore requires the exact drained generation.")
                if recovery and row["phase"] not in {"draining", "migrating", "recovery"}:
                    raise NamespaceAdmissionError("Restore recovery is not closed.")
                # A restored backup must remain byte-for-byte comparable with
                # its archived snapshot until explicit fingerprint settlement.
                if not recovery:
                    self._append(connection, stamp, "migrating")
            lease = PostgreSQLRestoreLease(self, connection, expected_history, departed)
            try:
                yield lease
            finally:
                lease.close()

    def inspect(self):
        with open_connection(self._operator) as connection:
            return self._state(connection)

    def finish_restoration(self, transition, admission):
        """Explicit READY after the application settles its external anchor and home.

        This does not infer external publication. The caller must retain its
        exclusive external admission guard through this native finalization.
        Exact repeated readback is allowed; a different receipt is never adopted.
        """
        from branespace.kernel.domain.substrate.storage import (
            CoreHistoryAdmission,
            CoreHistoryTransition,
        )

        if (
            type(transition) is not CoreHistoryTransition
            or type(admission) is not CoreHistoryAdmission
            or admission.transition_event_id is None
            or admission
            != transition.admission(admission.transition_event_id, admission.transition_sequence)
            or admission.identity.store_id != self.expected_store_id
        ):
            raise NamespaceAdmissionError("Restore finalization requires its exact receipt.")
        stamp = NamespaceStamp(
            self.expected_store_id, admission.history_id, transition.departed_generation + 1
        )
        with (
            open_connection(self._operator) as connection,
            self._lock(connection, "owner"),
            self._lock(connection, "barrier"),
            self._lock(connection, "control"),
        ):
            self._require_current_core(connection)
            transactions = PostgreSQLUnitOfWork(connection)
            reader = PostgreSQLHistoryReader(connection, transactions)
            reader.require_current(admission)
            owners = connection.execute(
                "SELECT n.nspowner = (SELECT oid FROM pg_roles WHERE rolname=current_user) "
                "AND NOT EXISTS(SELECT 1 FROM pg_class c WHERE c.relnamespace=n.oid "
                "AND c.relowner<>n.nspowner) "
                "AND NOT EXISTS(SELECT 1 FROM pg_proc p WHERE p.pronamespace=n.oid "
                "AND p.proowner<>n.nspowner) AS exact "
                "FROM pg_namespace n WHERE n.nspname=current_schema()"
            ).fetchone()
            if owners is None or not owners["exact"]:
                raise NamespaceAdmissionError(
                    "Restored schema ownership differs from operator custody."
                )
            # Native restore excludes ACLs and owners from the archive. Restore
            # only this deployment's already configured runtime role privileges.
            _grant_runtime_access(connection, self._runtime)
            with transactions.transaction() as scope:
                reader.require_current(admission, scope=scope)
                row = connection.execute(
                    "SELECT * FROM managed_namespace_history ORDER BY revision DESC LIMIT 1"
                ).fetchone()
                if row is None or (
                    row["store_id"],
                    row["history_id"],
                    row["generation"],
                    row["schema_checksum"],
                ) != (stamp.store_id, stamp.history_id, stamp.generation, SCHEMA_CHECKSUM):
                    raise NamespaceAdmissionError("Restore finalization generation differs.")
                if row["phase"] == "ready":
                    return stamp
                if row["phase"] != "recovery":
                    raise NamespaceAdmissionError("Restore publication is not settled.")
                self._append(connection, stamp, "ready")
                return stamp

    def operator_admission(self) -> PostgreSQLManagedOperator:
        with (
            open_connection(self._operator) as connection,
            self._lock(connection, "barrier", shared=True),
        ):
            self._require_current_core(connection)
            stamp, phase = self._state(connection)
            require_admission(current=stamp, expected=stamp, phase=phase)
        self._require_custody()
        return PostgreSQLManagedOperator(
            _RuntimeNamespace(
                self._operator,
                self.expected_store_id,
                expected_identity=self.expected_identity,
                expected_revision=self.expected_revision,
                expected_history=self.expected_history,
            ),
            stamp,
        )


_PROTECTED_TABLES = (*CORE_PROTECTED_TABLES, "managed_namespace_history", "managed_migration_steps")


def _grant_runtime_access(connection, runtime):
    from .privileges import grant_runtime_access

    grant_runtime_access(connection, runtime, protected_tables=_PROTECTED_TABLES)


def _require_postgresql_session(session, destination):
    from psycopg.pq import TransactionStatus

    from branespace.data_layer.postgresql.agents.composition.session import (
        PostgreSQLConversationSession,
    )

    if not isinstance(session, PostgreSQLConversationSession):
        raise NamespaceAdmissionError("Managed namespace requires its exact adapter session.")
    connection = session._connection
    info = connection.info
    if info.transaction_status != TransactionStatus.IDLE:
        raise NamespaceAdmissionError("Managed admission must precede the data transaction.")
    if (info.host, info.port, info.dbname, info.user) != (
        destination.host,
        destination.port,
        destination.database,
        destination.user,
    ):
        raise NamespaceAdmissionError("Managed session belongs to a different destination.")
    if connection.execute("SELECT current_schemas(true) AS namespaces").fetchone()["namespaces"][
        :2
    ] != [
        destination.namespace,
        "pg_catalog",
    ]:
        raise NamespaceAdmissionError("Managed session belongs to a different namespace.")
    return connection


class PostgreSQLManagedOperator:
    """Exact operator-role transaction permits without service takeover or DDL."""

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
        connection = _require_postgresql_session(session, self._namespace._runtime)
        with self._namespace._lock(connection, "barrier", shared=True):
            self._require_open()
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


class PostgreSQLManagedService:
    def __init__(self, namespace, stamp, connection, context, owner):
        self._namespace = namespace
        self.stamp = stamp
        self._connection = connection
        self._context = context
        self._owner = owner
        self._closed = False
        self._admitted_connections: set[int] = set()

    def _require_owner(self):
        if self._closed or self._connection.closed:
            raise NamespaceAdmissionError("Managed owner handle is no longer active.")
        self._connection.execute("SELECT 1")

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
        connection = _require_postgresql_session(session, self._namespace._runtime)
        self._require_owner()
        with self._namespace._lock(connection, "barrier", shared=True):
            self._require_owner()
            self._namespace._require_runtime_privileges(connection)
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
        self._require_owner()
        current, phase = self._admission_state(session, acquisition)
        require_admission(current=current, expected=self.stamp, phase=phase)

    def close(self):
        if not self._closed:
            self._closed = True
            try:
                self._owner.__exit__(None, None, None)
            finally:
                self._context.__exit__(None, None, None)


class PostgreSQLMaintenanceSession:
    def __init__(self, connection, runtime, require_current):
        self._connection, self._runtime, self._require_current = (
            connection,
            runtime,
            require_current,
        )

    def prepare_record_schema(self, request):
        from branespace.data_layer.postgresql.extensions.record_preparation import (
            prepare_under_custody,
        )

        self.require_settled()
        return prepare_under_custody(
            self._connection, self._runtime, request, self._require_current
        )

    def grant_runtime_access(self, runtime):
        _grant_runtime_access(self._connection, runtime)

    def apply_sql(self, step_id: str, source: str):
        checksum = hashlib.sha256(source.encode()).hexdigest()
        previous = self._connection.execute(
            "SELECT checksum, outcome FROM managed_migration_steps "
            "WHERE step_id = %s ORDER BY revision DESC LIMIT 1",
            (step_id,),
        ).fetchone()
        if previous is not None:
            if previous["checksum"] != checksum or previous["outcome"] != "applied":
                raise NamespaceAdmissionError("Migration step needs explicit verified repair.")
            return
        self._connection.execute(
            "INSERT INTO managed_migration_steps (step_id, checksum, outcome) VALUES (%s, %s, 'started')",
            (step_id, checksum),
        )
        with self._connection.transaction():
            self._connection.execute(source)
            self._connection.execute(
                "INSERT INTO managed_migration_steps (step_id, checksum, outcome) VALUES (%s, %s, 'applied')",
                (step_id, checksum),
            )

    def confirm_repair(self, step_id: str, checksum: str, verify: Callable[[], bool]):
        row = self._connection.execute(
            "SELECT checksum, outcome FROM managed_migration_steps "
            "WHERE step_id = %s ORDER BY revision DESC LIMIT 1",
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
            "INSERT INTO managed_migration_steps (step_id, checksum, outcome) VALUES (%s, %s, 'applied')",
            (step_id, checksum),
        )

    def require_settled(self):
        row = self._connection.execute(
            "SELECT 1 FROM managed_migration_steps s WHERE outcome = 'started' AND NOT EXISTS "
            "(SELECT 1 FROM managed_migration_steps a WHERE a.step_id = s.step_id "
            "AND a.checksum = s.checksum AND a.outcome = 'applied' AND a.revision > s.revision) LIMIT 1"
        ).fetchone()
        if row is not None:
            raise NamespaceAdmissionError("Migration history has an unresolved step.")
