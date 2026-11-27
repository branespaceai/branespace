"""Oracle managed generation, service custody and the transaction/DDL barrier."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from hashlib import sha256
from threading import Lock

import oracledb

from branespace.data_layer.oracle.database.connection import open_connection
from branespace.data_layer.oracle.database.locks import session_lock
from branespace.data_layer.oracle.database.migrations import require_valid_objects
from branespace.data_layer.oracle.database.schema import inspect_conversation_proof
from branespace.data_layer.oracle.database.statements import execute, row
from branespace.data_layer.oracle.runtime.history import OracleHistoryReader
from branespace.data_layer.oracle.runtime.identity import inspect_core_identity
from branespace.data_layer.oracle.runtime.privileges import (
    grant_runtime_access,
    require_runtime_privileges,
)
from branespace.data_layer.oracle.runtime.provider_selection import require_selected_revision
from branespace.data_layer.oracle.runtime.schema import SCHEMA_CHECKSUM
from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.namespace import NamespaceAdmissionError, NamespaceStamp
from branespace.kernel.services.runtime.namespace_lifecycle import (
    require_admission,
    require_transition,
)


class _RuntimeNamespace:
    def __init__(
        self,
        runtime,
        expected_store_id,
        *,
        expected_identity=None,
        expected_revision=None,
        expected_history=None,
    ):
        self._runtime = runtime
        self.expected_store_id = expected_store_id
        self.expected_identity = expected_identity
        self.expected_revision = expected_revision
        self.expected_history = expected_history
        self._custody_failed = False

    def _require_custody(self):
        if self._custody_failed:
            raise NamespaceAdmissionError("Managed Oracle custody is no longer usable.")

    @contextmanager
    def _lock(self, connection, name, *, shared=False):
        self._require_custody()
        lease = None
        entered = False
        try:
            with session_lock(
                connection, self._runtime.namespace, "managed:" + name, shared=shared
            ) as lease:
                entered = True
                yield lease
        except CoreStorageUnavailable:
            if not entered or lease is not None and lease.failed:
                raise NamespaceAdmissionError("Managed Oracle exclusion is unavailable.") from None
            raise
        finally:
            if lease is not None and lease.failed:
                self._custody_failed = True

    def _state(self, connection, *, transactions=None):
        self._require_custody()
        owner = transactions if transactions is not None else OracleUnitOfWork(connection)
        with owner.coherent_read():
            owner.require_readable(connection)
            history = OracleHistoryReader(
                connection, owner, expected_store_id=self.expected_store_id
            ).require_current(self.expected_history)
            if self.expected_identity is not None and history.identity != self.expected_identity:
                raise NamespaceAdmissionError(
                    "Managed canonical identity differs from its binding."
                )
            current = row(
                connection,
                "SELECT * FROM managed_namespace_history ORDER BY revision DESC FETCH FIRST 1 ROW ONLY",
            )
            if (
                current is None
                or (current["store_id"], current["history_id"])
                != (history.identity.store_id, history.history_id)
                or current["schema_checksum"] != SCHEMA_CHECKSUM
            ):
                raise NamespaceAdmissionError(
                    "Managed namespace identity or schema is unavailable."
                )
            return NamespaceStamp(
                current["store_id"], current["history_id"], current["generation"]
            ), current["phase"]

    def _require_current_core(self, connection, *, transactions=None):
        owner = transactions if transactions is not None else OracleUnitOfWork(connection)
        with owner.coherent_read():
            inspect_conversation_proof(
                connection, expected_store_id=self.expected_store_id, transactions=owner
            )
            if self.expected_revision is not None:
                require_selected_revision(connection, self.expected_revision, transactions=owner)

    def _require_runtime_privileges(self, connection):
        try:
            require_runtime_privileges(connection, self._runtime)
        except CoreStorageUnavailable:
            raise NamespaceAdmissionError(
                "Managed Oracle runtime has incompatible privileges."
            ) from None

    @staticmethod
    def _append(connection, transactions, stamp, phase):
        transactions.require_writable(connection)
        execute(
            connection,
            "INSERT INTO managed_namespace_history "
            "(store_id,history_id,generation,phase,schema_checksum) "
            "VALUES (:store,:history,:generation,:phase,:checksum)",
            {
                "store": stamp.store_id,
                "history": stamp.history_id,
                "generation": stamp.generation,
                "phase": phase,
                "checksum": SCHEMA_CHECKSUM,
            },
        )


class OracleManagedNamespace(_RuntimeNamespace):
    def __init__(
        self,
        operator,
        runtime,
        *,
        expected_store_id,
        expected_identity=None,
        expected_revision=None,
        expected_history=None,
    ):
        if (
            (operator.host, operator.port, operator.service_name, operator.sid, operator.namespace)
            != (runtime.host, runtime.port, runtime.service_name, runtime.sid, runtime.namespace)
            or operator.user == runtime.user
            or operator.user != operator.namespace
        ):
            raise ValueError(
                "Managed Oracle requires a separate runtime user on the exact namespace."
            )
        self._operator = operator
        super().__init__(
            runtime,
            expected_store_id,
            expected_identity=expected_identity,
            expected_revision=expected_revision,
            expected_history=expected_history,
        )

    def provision(self):
        with (
            open_connection(self._operator) as connection,
            self._lock(connection, "owner"),
            self._lock(connection, "barrier"),
        ):
            transactions = OracleUnitOfWork(connection)
            with transactions.transaction():
                identity = inspect_core_identity(
                    connection, transactions, expected_store_id=self.expected_store_id
                )
                if self.expected_identity is not None and identity != self.expected_identity:
                    raise NamespaceAdmissionError("Managed initialization identity differs.")
                if (
                    row(
                        connection, "SELECT 1 FROM managed_namespace_history FETCH FIRST 1 ROW ONLY"
                    )
                    is not None
                ):
                    return self._state(connection, transactions=transactions)[0]
                # DDL was installed and receipted during schema initialization.
                # Provisioning changes the profile atomically, with no DDL gap.
                inspect_conversation_proof(
                    connection, expected_store_id=self.expected_store_id, transactions=transactions
                )
                stamp = NamespaceStamp(identity.store_id, identity.history_id, 0)
                self._append(connection, transactions, stamp, "ready")
                return stamp

    def provision_runtime_access(self):
        with open_connection(self._operator) as connection, self._lock(connection, "barrier"):
            self._require_current_core(connection)
            self._state(connection)
            grant_runtime_access(connection, self._runtime)
        with open_connection(self._runtime) as connection:
            self._require_runtime_privileges(connection)

    def start_service(self):
        # Session-lock custody stays on one thread across HTTP worker requests.
        worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="oracle-owner")
        prepared = worker.submit(self._start_service, worker)
        try:
            return prepared.result()
        except BaseException as primary:
            if not prepared.cancel():
                try:
                    prepared.result().close()
                except BaseException as cleanup:
                    if cleanup is not primary:
                        primary.add_note("Oracle service startup cleanup is unconfirmed.")
            worker.shutdown(wait=True)
            raise

    def _start_service(self, worker):
        custody = ExitStack()
        try:
            connection = custody.enter_context(open_connection(self._runtime))
            self._require_runtime_privileges(connection)
            lease = custody.enter_context(self._lock(connection, "owner"))
            with (
                open_connection(self._operator) as control,
                self._lock(control, "barrier"),
                self._lock(control, "control"),
            ):
                transactions = OracleUnitOfWork(control)
                with transactions.transaction():
                    self._require_current_core(control, transactions=transactions)
                    current, phase = self._state(control, transactions=transactions)
                    if phase != "ready":
                        raise NamespaceAdmissionError("Managed namespace requires maintenance.")
                    stamp = NamespaceStamp(
                        current.store_id, current.history_id, current.generation + 1
                    )
                    self._append(control, transactions, stamp, phase)
            self._require_custody()
            access = _RuntimeNamespace(
                self._runtime,
                self.expected_store_id,
                expected_identity=self.expected_identity,
                expected_revision=self.expected_revision,
                expected_history=self.expected_history,
            )
            return OracleManagedService(access, stamp, connection, custody, lease, worker)
        except BaseException:
            custody.close()
            raise

    def drain(self):
        with open_connection(self._operator) as connection, self._lock(connection, "control"):
            transactions = OracleUnitOfWork(connection)
            with transactions.transaction():
                # The native writer gate is acquired before authoritative reads.
                stamp, phase = self._state(connection, transactions=transactions)
                if phase == "ready":
                    require_transition(phase, "draining")
                    self._append(connection, transactions, stamp, "draining")
                elif phase != "draining":
                    raise NamespaceAdmissionError("Namespace is not ready to drain.")
                return stamp

    def resume_after_drain(self):
        with open_connection(self._operator) as connection, self._lock(connection, "owner"):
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
    def maintenance(self, *, repair=False):
        if type(repair) is not bool:
            raise NamespaceAdmissionError("Maintenance repair selection is invalid.")
        with (
            open_connection(self._operator, migration_statements=True) as connection,
            self._lock(connection, "barrier") as barrier,
            self._lock(connection, "control") as control,
        ):
            transactions = OracleUnitOfWork(connection)
            with transactions.transaction():
                stamp, phase = self._state(connection, transactions=transactions)
                if repair and phase == "migrating":
                    self._append(connection, transactions, stamp, "recovery")
                    phase = "recovery"
                if phase != ("recovery" if repair else "draining"):
                    raise NamespaceAdmissionError(
                        "Explicit drain or recovery admission is required."
                    )
                require_transition(phase, "migrating")
                self._append(connection, transactions, stamp, "migrating")

            def require_custody():
                self._require_custody()
                barrier.require_held()
                control.require_held()

            def record_current(transactions):
                require_custody()
                current, phase = self._state(connection, transactions=transactions)
                if current != stamp or phase != "migrating":
                    raise NamespaceAdmissionError("Oracle record maintenance custody changed.")

            session = OracleMaintenanceSession(
                connection, require_custody, self._runtime, record_current
            )
            try:
                yield session
                session.require_settled()
                inspect_conversation_proof(connection, expected_store_id=self.expected_store_id)
            except BaseException as primary:
                # Lost connection/acknowledgement leaves 'migrating' closed.
                # Failure to publish recovery must not erase the primary error.
                try:
                    require_custody()
                    with transactions.transaction():
                        self._append(connection, transactions, stamp, "recovery")
                except BaseException:
                    primary.add_note("Managed Oracle recovery publication could not be confirmed.")
                raise
            else:
                require_custody()
                with transactions.transaction():
                    self._append(
                        connection,
                        transactions,
                        NamespaceStamp(stamp.store_id, stamp.history_id, stamp.generation + 1),
                        "ready",
                    )
            finally:
                session._closed = True

    def inspect(self):
        with open_connection(self._operator) as connection:
            return self._state(connection)

    def enroll_anchor(self, enrollment, *, departed):
        from branespace.data_layer.oracle.runtime.history import OracleHistoryStore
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
            transactions = OracleUnitOfWork(connection)
            with transactions.transaction() as scope:
                self._require_restore_stamp(connection, departed, {"draining"})
                return OracleHistoryStore(connection, transactions).enroll_anchor(
                    enrollment, scope=scope
                )

    @staticmethod
    def _require_restore_stamp(connection, expected, phases):
        current = row(
            connection,
            "SELECT * FROM managed_namespace_history ORDER BY revision DESC FETCH FIRST 1 ROW ONLY",
        )
        if (
            current is None
            or (
                current["store_id"],
                current["history_id"],
                current["generation"],
                current["schema_checksum"],
            )
            != (expected.store_id, expected.history_id, expected.generation, SCHEMA_CHECKSUM)
            or current["phase"] not in phases
        ):
            raise NamespaceAdmissionError("Oracle recovery requires its exact closed generation.")
        return current

    @contextmanager
    def capture(self, *, expected_history, departed):
        from branespace.data_layer.oracle.runtime.restoration import OracleCaptureLease

        if expected_history.anchor_id is None or (
            expected_history.identity.store_id,
            expected_history.history_id,
        ) != (departed.store_id, departed.history_id):
            raise NamespaceAdmissionError("Capture requires exact enrolled history.")
        with (
            open_connection(self._operator) as connection,
            self._lock(connection, "owner") as owner,
            self._lock(connection, "barrier") as barrier,
            self._lock(connection, "control") as control,
        ):
            transactions = OracleUnitOfWork(connection)
            with transactions.read_snapshot():
                self._require_current_core(connection, transactions=transactions)
                OracleHistoryReader(
                    connection, transactions, expected_store_id=self.expected_store_id
                ).require_current(expected_history)
                self._require_restore_stamp(connection, departed, {"draining"})
            lease = OracleCaptureLease(
                self, connection, expected_history, departed, locks=(owner, barrier, control)
            )
            try:
                yield lease
            finally:
                lease.close()

    @contextmanager
    def restoration(self, *, expected_history, departed, recovery=False):
        from branespace.data_layer.oracle.runtime.restoration import OracleRestoreLease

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
            self._lock(connection, "owner") as owner,
            self._lock(connection, "barrier") as barrier,
            self._lock(connection, "control") as control,
        ):
            transactions = OracleUnitOfWork(connection)
            self._require_current_core(connection, transactions=transactions)
            with transactions.transaction():
                history = OracleHistoryReader(
                    connection, transactions, expected_store_id=self.expected_store_id
                ).require_current(expected_history)
                current = row(
                    connection,
                    "SELECT * FROM managed_namespace_history ORDER BY revision DESC FETCH FIRST 1 ROW ONLY",
                )
                if (
                    current is None
                    or current["schema_checksum"] != SCHEMA_CHECKSUM
                    or (current["store_id"], current["history_id"])
                    != (self.expected_store_id, history.history_id)
                ):
                    raise NamespaceAdmissionError("Restore namespace provenance differs.")
                stamp = NamespaceStamp(
                    current["store_id"], current["history_id"], current["generation"]
                )
                if not recovery and (stamp != departed or current["phase"] != "draining"):
                    raise NamespaceAdmissionError("Restore requires the exact drained generation.")
                if recovery and current["phase"] not in {"draining", "migrating", "recovery"}:
                    raise NamespaceAdmissionError("Restore recovery is not closed.")
                if not recovery:
                    self._append(connection, transactions, stamp, "migrating")
            lease = OracleRestoreLease(
                self, connection, expected_history, departed, locks=(owner, barrier, control)
            )
            try:
                yield lease
            finally:
                lease.close()

    def finish_restoration(self, transition, admission):
        from branespace.data_layer.oracle.database.catalog import require_catalog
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
            transactions = OracleUnitOfWork(connection)
            self._require_current_core(connection, transactions=transactions)
            reader = OracleHistoryReader(connection, transactions)
            reader.require_current(admission)
            require_catalog(connection)
            # Refresh static privileges from the trusted deployment binding.
            # Dynamic grants were restored exactly from authenticated custody;
            # grant_runtime_access inspects them without broadening them.
            grant_runtime_access(connection, self._runtime)
            with open_connection(self._runtime) as runtime:
                self._require_runtime_privileges(runtime)
            with transactions.transaction() as scope:
                reader.require_current(admission, scope=scope)
                current = self._require_restore_stamp(connection, stamp, {"ready", "recovery"})
                if current["phase"] == "recovery":
                    self._append(connection, transactions, stamp, "ready")
                return stamp

    def operator_admission(self):
        with (
            open_connection(self._operator) as connection,
            self._lock(connection, "barrier", shared=True),
        ):
            self._require_current_core(connection)
            stamp, phase = self._state(connection)
            require_admission(current=stamp, expected=stamp, phase=phase)
        self._require_custody()
        return OracleManagedOperator(
            _RuntimeNamespace(
                self._operator,
                self.expected_store_id,
                expected_identity=self.expected_identity,
                expected_revision=self.expected_revision,
                expected_history=self.expected_history,
            ),
            stamp,
        )


def _require_oracle_session(session, destination):
    from branespace.data_layer.oracle.agents.composition.session import OracleConversationSession

    if type(session) is not OracleConversationSession:
        raise NamespaceAdmissionError("Managed namespace requires its exact Oracle session.")
    connection = session._connection
    session.transactions._require_idle()
    actual = oracledb.ConnectParams()
    actual.parse_connect_string(connection.dsn)
    if (
        actual.host,
        actual.port,
        actual.service_name or "",
        actual.sid or "",
        connection.username,
    ) != (
        destination.host,
        destination.port,
        destination.service_name,
        destination.sid,
        destination.user,
    ):
        raise NamespaceAdmissionError("Managed session belongs to a different Oracle destination.")
    if (
        row(connection, "SELECT SYS_CONTEXT('USERENV','CURRENT_SCHEMA') AS namespace FROM dual")[
            "namespace"
        ]
        != destination.namespace
    ):
        raise NamespaceAdmissionError("Managed session belongs to a different Oracle namespace.")
    return connection


class OracleManagedOperator:
    def __init__(self, namespace, stamp):
        self._namespace, self.stamp = namespace, stamp
        self._closed = False
        self._admitted_connections = set()

    def _require_open(self):
        if self._closed:
            raise NamespaceAdmissionError("Managed operator handle is closed.")

    @contextmanager
    def admission(self, session):
        self._require_open()
        connection = _require_oracle_session(session, self._namespace._runtime)
        if id(connection) in self._admitted_connections:
            raise NamespaceAdmissionError("Nested managed operator admission is unsupported.")
        with self._namespace._lock(connection, "barrier", shared=True):
            self._require_open()
            current, phase = self._namespace._state(connection, transactions=session.transactions)
            require_admission(current=current, expected=self.stamp, phase=phase)
            self._admitted_connections.add(id(connection))
            try:
                yield
            finally:
                self._admitted_connections.discard(id(connection))

    def validate_transaction(self, session, scope):
        self._require_open()
        if id(session._connection) not in self._admitted_connections:
            raise NamespaceAdmissionError("Current authority requires active operator admission.")
        session.require_participants(scope)
        current, phase = self._namespace._state(
            session._connection, transactions=session.transactions
        )
        require_admission(current=current, expected=self.stamp, phase=phase)

    def close(self):
        self._closed = True


class OracleManagedService:
    def __init__(self, namespace, stamp, connection, custody, lease, worker):
        self._namespace, self.stamp = namespace, stamp
        self._connection, self._custody, self._lease = connection, custody, lease
        self._closed = False
        self._worker, self._owner_guard = worker, Lock()
        self._admitted_connections = set()

    def _require_owner(self):
        with self._owner_guard:
            if self._closed:
                raise NamespaceAdmissionError("Managed owner handle is no longer active.")
            self._worker.submit(self._lease.require_held).result()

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
        return self._namespace._state(session._connection, transactions=session.transactions)

    @contextmanager
    def _admission(self, session, acquisition=None):
        connection = _require_oracle_session(session, self._namespace._runtime)
        self._require_owner()
        if id(connection) in self._admitted_connections:
            raise NamespaceAdmissionError("Nested managed admission is unsupported.")
        with self._namespace._lock(connection, "barrier", shared=True):
            self._require_owner()
            self._namespace._require_runtime_privileges(connection)
            current, phase = self._admission_state(session, acquisition)
            require_admission(current=current, expected=self.stamp, phase=phase)
            self._admitted_connections.add(id(connection))
            try:
                yield
            finally:
                self._admitted_connections.discard(id(connection))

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
        with self._owner_guard:
            if not self._closed:
                self._closed = True
                try:
                    self._worker.submit(self._custody.close).result()
                finally:
                    self._worker.shutdown(wait=True)


class OracleMaintenanceSession:
    def __init__(self, connection, require_custody, runtime, record_current):
        self._runtime, self._record_current = runtime, record_current
        self._connection, self._require_custody = connection, require_custody
        self._closed = False

    def _require_open(self, *, idle=True):
        if self._closed:
            raise NamespaceAdmissionError("Oracle maintenance session is closed.")
        self._require_custody()
        if idle and self._connection.transaction_in_progress:
            raise NamespaceAdmissionError("Oracle DDL cannot enter an application transaction.")

    def prepare_record_schema(self, request):
        from branespace.data_layer.oracle.extensions.record_preparation import prepare_under_custody

        self._require_open()
        return prepare_under_custody(self._connection, self._runtime, request, self._record_current)

    def grant_runtime_access(self, runtime):
        self._require_open()
        grant_runtime_access(self._connection, runtime)
        self._require_open()

    def _previous(self, step_id):
        return row(
            self._connection,
            "SELECT checksum,outcome FROM managed_migration_steps "
            "WHERE DBMS_LOB.COMPARE(step_id,:step)=0 ORDER BY revision DESC FETCH FIRST 1 ROW ONLY",
            {"step": step_id},
            clob_parameters=("step",),
        )

    def _receipt(self, step_id, checksum, outcome):
        execute(
            self._connection,
            "INSERT INTO managed_migration_steps(step_id,checksum,outcome) "
            "VALUES(:step,:checksum,:outcome)",
            {"step": step_id, "checksum": checksum, "outcome": outcome},
            clob_parameters=("step",),
        )
        self._connection.commit()

    def apply_sql(self, step_id, source):
        self._require_open()
        if type(step_id) is not str or not step_id or type(source) is not str or not source:
            raise NamespaceAdmissionError("Oracle maintenance step is invalid.")
        checksum = sha256(source.encode()).hexdigest()
        previous = self._previous(step_id)
        if previous is not None:
            if previous != {"checksum": checksum, "outcome": "applied"}:
                raise NamespaceAdmissionError("Migration step needs explicit verified repair.")
            return
        self._receipt(step_id, checksum, "started")
        # Exactly one native SQL/PLSQL statement. The driver neither splits a
        # body nor retries any part after an implicit DDL commit.
        execute(self._connection, source)
        self._connection.commit()
        require_valid_objects(self._connection)
        self._require_open()
        self._receipt(step_id, checksum, "applied")

    def confirm_repair(self, step_id, checksum, verify):
        self._require_open()
        if type(step_id) is str and step_id.startswith("core-schema:"):
            from branespace.data_layer.oracle.database.migrations import confirm_migration_repair

            return confirm_migration_repair(
                self._connection,
                step_id.removeprefix("core-schema:"),
                checksum,
                verify,
                require_custody=self._require_open,
            )
        if (
            self._previous(step_id) != {"checksum": checksum, "outcome": "started"}
            or verify() is not True
        ):
            raise NamespaceAdmissionError("Migration repair has not been proved.")
        require_valid_objects(self._connection)
        self._require_open()
        self._receipt(step_id, checksum, "applied")

    def require_settled(self):
        self._require_open()
        unresolved = row(
            self._connection,
            "SELECT 1 FROM managed_migration_steps s WHERE outcome='started' "
            "AND NOT EXISTS(SELECT 1 FROM managed_migration_steps a "
            "WHERE DBMS_LOB.COMPARE(a.step_id,s.step_id)=0 AND a.checksum=s.checksum "
            "AND a.outcome='applied' AND a.revision>s.revision) FETCH FIRST 1 ROW ONLY",
        )
        if unresolved is not None:
            raise NamespaceAdmissionError("Migration history has an unresolved step.")
