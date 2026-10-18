"""Oracle recovery custody; external admission and object publication stay with the host."""

import time
from contextlib import contextmanager

import oracledb

from branespace.data_layer.oracle.database.connection import open_connection
from branespace.data_layer.oracle.database.snapshot import native_snapshot
from branespace.data_layer.oracle.database.statements import row
from branespace.data_layer.oracle.runtime.exclusions import current_exclusions, publish_exclusions
from branespace.data_layer.oracle.runtime.history import (
    OracleHistoryReader,
    OracleHistoryStore,
    inspect_current_history,
)
from branespace.data_layer.oracle.runtime.namespace import OracleManagedNamespace
from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
from branespace.kernel.domain.substrate.storage import (
    CoreHistoryTransition,
    CoreStorageFingerprint,
    CoreStorageUnavailable,
)
from branespace.kernel.ports.substrate.namespace import (
    CapturedCoreBackup,
    NamespaceAdmissionError,
    NamespaceStamp,
)


class OracleCaptureLease:
    """Lifetime-bound native exclusion, including lock survival across Oracle DDL."""

    def __init__(self, namespace, connection, history, departed, *, locks):
        self._namespace, self._connection, self._locks = namespace, connection, locks
        self.history, self.departed, self._closed = history, departed, False

    def _require_open(self):
        self._namespace._require_custody()
        if self._closed:
            raise NamespaceAdmissionError("Oracle recovery custody is closed.")
        for lock in self._locks:
            lock.require_held()

    def snapshot(self, *, timeout=60):
        self._require_open()
        return native_snapshot(
            self, self._connection, self.history, self._namespace.expected_revision, timeout=timeout
        )

    def close(self):
        self._closed = True


class OracleRestoreLease:
    """One owned connection; no automatic replacement or READY publication."""

    def __init__(self, namespace, connection, candidate_history, departed, *, locks):
        from branespace.data_layer.oracle.agents.composition.session import (
            OracleConversationSession,
        )

        self._namespace, self._connection, self._locks = namespace, connection, locks
        self._candidate_history, self.departed = candidate_history, departed
        self._session = OracleConversationSession(
            connection,
            namespace.expected_store_id,
            expected_revision=namespace.expected_revision,
            expected_history=candidate_history,
        )
        self._scope, self._closed, self._unknown = None, False, False

    def _require_open(self):
        self._namespace._require_custody()
        if self._closed or self._unknown:
            raise NamespaceAdmissionError("Oracle restore custody is unavailable.")
        for lock in self._locks:
            lock.require_held()

    def snapshot(self, *, timeout=60):
        self._require_open()
        return native_snapshot(
            self,
            self._connection,
            self._candidate_history,
            self._namespace.expected_revision,
            timeout=timeout,
        )

    def inspect_history(self):
        self._require_open()
        return inspect_current_history(
            self._connection,
            self._session.transactions,
            expected_store_id=self._namespace.expected_store_id,
        )

    def confirm_replacement(self, expected_fingerprint, *, timeout=60):
        self._require_open()
        if (
            self._scope is not None
            or type(expected_fingerprint) is not CoreStorageFingerprint
            or type(timeout) is not int
            or not 1 <= timeout <= 300
        ):
            raise CoreStorageUnavailable("Oracle replacement requires exact backup custody.")
        expected, current = expected_fingerprint.history, self._candidate_history
        if (expected.identity, expected.anchor_id, expected.anchor_digest) != (
            current.identity,
            current.anchor_id,
            current.anchor_digest,
        ):
            raise CoreStorageUnavailable("Oracle backup belongs to another deployment.")
        deadline = time.monotonic() + timeout
        from branespace.data_layer.oracle.runtime.archive import inspect_native_replacement

        inspect_native_replacement(self, expected_fingerprint, deadline)
        settling_deadline = min(deadline, time.monotonic() + 5)
        while True:
            self._require_open()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise CoreStorageUnavailable("Oracle replacement inspection deadline elapsed.")
            try:
                with native_snapshot(
                    self,
                    self._connection,
                    expected,
                    self._namespace.expected_revision,
                    timeout=max(1, int(remaining)),
                ) as snapshot:
                    actual = snapshot.fingerprint()
                break
            except oracledb.DatabaseError as error:
                if error.args[0].code != 1466 or time.monotonic() >= settling_deadline:
                    raise
                # ORA-01466 can expose an older snapshot just after our DDL.
                # The read-only scope has rolled back. Only restart inspection;
                # replacement and its external effects are never dispatched here.
                time.sleep(min(0.05, max(0, settling_deadline - time.monotonic())))
        if time.monotonic() >= deadline:
            raise CoreStorageUnavailable("Oracle replacement inspection deadline elapsed.")
        if actual != expected_fingerprint:
            raise CoreStorageUnavailable("Oracle replacement differs from its exact backup.")
        self._candidate_history = expected
        self._session._expected_history = expected
        return actual

    @contextmanager
    def transaction(self):
        self._require_open()
        if self._scope is not None:
            raise NamespaceAdmissionError("Nested Oracle restore transaction is unsupported.")
        before, scope = self._candidate_history, None
        try:
            with self._session.transactions.transaction() as scope:
                self._scope = scope
                self._session.history.require_current(before, scope=scope)
                self._session.require_participants(scope)
                yield self._session, scope
                self._require_open()
                self._session.require_participants(scope)
        finally:
            self._scope = None
            if scope is not None and scope.outcome == "committed":
                self._candidate_history = self._session._expected_history
            else:
                self._session._expected_history = before
                if scope is not None and scope.outcome not in {"rolled_back", "active"}:
                    self._unknown = True

    def publish_history(self, transition, *, scope):
        self._require_open()
        transactions = self._session.transactions
        transactions.require_active_for_connection(scope, connection=self._connection)
        if scope is not self._scope or type(transition) is not CoreHistoryTransition:
            raise CoreStorageUnavailable("Oracle history publication requires its owned writer.")
        if (
            transition.departed_history_id != self.departed.history_id
            or transition.departed_generation != self.departed.generation
            or transition.identity != self._candidate_history.identity
            or (transition.anchor_id, transition.anchor_digest)
            != (self._candidate_history.anchor_id, self._candidate_history.anchor_digest)
        ):
            raise CoreStorageUnavailable(
                "Oracle restore publication differs from retained custody."
            )
        current = OracleHistoryStore(self._connection, transactions).publish(
            transition, scope=scope
        )
        stamp = NamespaceStamp(
            transition.identity.store_id, transition.history_id, self.departed.generation + 1
        )
        latest = row(
            self._connection,
            "SELECT * FROM managed_namespace_history ORDER BY revision DESC FETCH FIRST 1 ROW ONLY",
        )
        if latest is None:
            raise NamespaceAdmissionError("Oracle restore namespace receipt is missing.")
        if latest["history_id"] == stamp.history_id and (
            latest["generation"] != stamp.generation
            or latest["phase"] not in {"migrating", "recovery"}
        ):
            raise NamespaceAdmissionError("Oracle restore generation conflicts with its receipts.")
        if (latest["history_id"], latest["generation"], latest["phase"]) != (
            stamp.history_id,
            stamp.generation,
            "recovery",
        ):
            self._namespace._append(self._connection, transactions, stamp, "recovery")
        self._session._expected_history = current
        return current

    def close(self):
        self._closed = True


class OracleManagedStorageRestoration:
    def __init__(self, operator, runtime, revision, *, expected_history=None):
        self._operator, self._revision = operator, revision
        self._namespace = OracleManagedNamespace(
            operator,
            runtime,
            expected_store_id=revision.identity.store_id,
            expected_identity=revision.identity,
            expected_revision=revision,
            expected_history=expected_history,
        )

    def inspect(self):
        return self._namespace.inspect()

    def enroll_anchor(self, enrollment, *, departed):
        return self._namespace.enroll_anchor(enrollment, departed=departed)

    @contextmanager
    def capture(
        self, *, expected_history, departed, native_tool_directory, archive_path, boundary=None
    ):
        from branespace.data_layer.oracle.runtime.archive import export_core
        from branespace.data_layer.oracle.runtime.objects import capture_object_roster
        from branespace.data_layer.oracle.runtime.retained import capture_retained_tail

        if native_tool_directory is not None:
            raise CoreStorageUnavailable(
                "Oracle Data Pump uses its configured server directory, not a local tool directory."
            )
        with (
            self._namespace.capture(expected_history=expected_history, departed=departed) as lease,
            lease.snapshot(timeout=300) as snapshot,
        ):
            artifact = export_core(snapshot, archive_path)
            fingerprint = artifact.fingerprint
            history, event, sequence = boundary or (
                fingerprint.history.history_id,
                fingerprint.event_id,
                fingerprint.event_sequence,
            )
            retention = capture_retained_tail(
                snapshot,
                backup_history_id=history,
                backup_event_id=event,
                backup_event_sequence=sequence,
            )
            yield CapturedCoreBackup(
                fingerprint,
                artifact.archive_digest,
                artifact.tool_version,
                retention,
                capture_object_roster(snapshot),
            )

    def current_history(self):
        with open_connection(self._operator) as connection:
            transactions = OracleUnitOfWork(connection, readonly=True)
            with transactions.read_snapshot():
                return inspect_current_history(
                    connection, transactions, expected_store_id=self._revision.identity.store_id
                )

    @contextmanager
    def restoration(self, *, expected_history, departed, recovery=False):
        with self._namespace.restoration(
            expected_history=expected_history, departed=departed, recovery=recovery
        ) as lease:
            yield OracleManagedRestoreLease(self, lease)

    def verify_publication(self, admission, retention):
        with open_connection(self._operator) as connection:
            transactions = OracleUnitOfWork(connection, readonly=True)
            with transactions.read_snapshot():
                OracleHistoryReader(connection, transactions).require_current(admission)
                if current_exclusions(connection, transactions) != retention.exclusions:
                    raise CoreStorageUnavailable(
                        "Oracle restore exclusions differ from retained evidence."
                    )

    def finish_restoration(self, transition, admission):
        return self._namespace.finish_restoration(transition, admission)


class OracleManagedRestoreLease:
    def __init__(self, owner, lease):
        self._owner, self._lease = owner, lease

    def prepare_replacement(
        self, *, native_tool_directory, archive_path, archive_digest, fingerprint, tool_version
    ):
        from branespace.data_layer.oracle.runtime.archive import TOOL_VERSION, prepare_replacement

        if native_tool_directory is not None or tool_version != TOOL_VERSION:
            raise CoreStorageUnavailable("Oracle archive tool profile is unsupported.")
        return prepare_replacement(
            self._lease,
            archive_path=archive_path,
            expected_archive_digest=archive_digest,
            expected_fingerprint=fingerprint,
        )

    def confirm_replacement(self, fingerprint):
        self._lease.confirm_replacement(fingerprint)

    def publish_history(self, transition, retention):
        with self._lease.transaction() as (session, scope):
            admission = self._lease.publish_history(transition, scope=scope)
            publish_exclusions(session, scope, transition=transition, retention=retention)
        return admission
