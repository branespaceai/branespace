"""Oracle recovery custody; external admission and object publication stay with the host."""

import time
from contextlib import contextmanager
from dataclasses import replace
from threading import get_ident

import oracledb

from branespace.data_layer.oracle.agents.composition.session import OracleConversationSession
from branespace.data_layer.oracle.database.catalog import require_catalog
from branespace.data_layer.oracle.database.connection import open_connection
from branespace.data_layer.oracle.database.migrations import (
    forward_recovery_catalog,
    manifest_digest,
)
from branespace.data_layer.oracle.database.schema import _initialization_lock
from branespace.data_layer.oracle.database.snapshot import native_snapshot
from branespace.data_layer.oracle.database.statements import row
from branespace.data_layer.oracle.runtime.exclusions import current_exclusions, publish_exclusions
from branespace.data_layer.oracle.runtime.history import (
    OracleHistoryReader,
    OracleHistoryStore,
    inspect_current_history,
)
from branespace.data_layer.oracle.runtime.namespace import OracleManagedNamespace
from branespace.data_layer.oracle.runtime.personal import (
    _require_personal_namespace,
    prepare_recovery_archive,
    read_prepared_recovery,
    recovery_namespace,
    recovery_workspace,
)
from branespace.data_layer.oracle.runtime.privileges import require_maintenance_privileges
from branespace.data_layer.oracle.runtime.provider_selection import require_session_admission
from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
from branespace.kernel.domain.substrate.storage import (
    CoreHistoryTransition,
    CoreStorageFingerprint,
    CoreStorageRecovery,
    CoreStorageRevision,
    CoreStorageUnavailable,
)
from branespace.kernel.ports.substrate.namespace import (
    CapturedCoreBackup,
    NamespaceAdmissionError,
    NamespaceStamp,
)


def _inspect_replacement(lease, fingerprint, revision, timeout):
    from branespace.data_layer.oracle.runtime.archive import inspect_native_replacement

    deadline = time.monotonic() + timeout
    inspect_native_replacement(lease, fingerprint, deadline)
    settling_deadline = min(deadline, time.monotonic() + 5)
    refreshed = False
    while True:
        lease._require_open()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise CoreStorageUnavailable("Oracle replacement inspection deadline elapsed.")
        try:
            with native_snapshot(
                lease,
                lease._connection,
                fingerprint.history,
                revision,
                timeout=max(1, int(remaining)),
                admission_migration_digest=getattr(lease, "_source_migration", None),
            ) as snapshot:
                actual = snapshot.fingerprint()
            break
        except oracledb.DatabaseError as error:
            now = time.monotonic()
            if (
                error.args[0].code != 1466
                or now >= deadline
                or (refreshed and now >= settling_deadline)
            ):
                raise
            # ORA-01466 can expose an older snapshot just after our DDL.
            # A slow first fingerprint may discover this after the short
            # settling window. Permit its fresh rolled-back read within the
            # original overall deadline; never dispatch replacement again.
            refreshed = True
            time.sleep(min(0.05, deadline - now))
    if time.monotonic() >= deadline:
        raise CoreStorageUnavailable("Oracle replacement inspection deadline elapsed.")
    if actual != fingerprint:
        raise CoreStorageUnavailable("Oracle replacement differs from its exact backup.")
    return actual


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
        actual = _inspect_replacement(
            self, expected_fingerprint, self._namespace.expected_revision, timeout
        )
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


class OraclePersonalCoreRestoration:
    """Personal native recovery under independent host-held history admission."""

    def __init__(self, operator, runtime, revision):
        self._operator, self._runtime, self._revision = operator, runtime, revision

    def _selection(
        self, connection, history, transactions, *, revision=None, admission_migration_digest=None
    ):
        revision = self._revision if revision is None else revision
        _require_personal_namespace(connection)
        require_session_admission(
            connection,
            expected_store_id=self._revision.identity.store_id,
            expected_revision=revision,
            expected_history=history,
            transactions=transactions,
            admission_migration_digest=admission_migration_digest,
        )

    def recovery_plan(self, *, source_revision, fingerprint):
        if (
            type(source_revision) is not CoreStorageRevision
            or type(fingerprint) is not CoreStorageFingerprint
            or source_revision.identity != self._revision.identity
            or fingerprint.history.identity != self._revision.identity
        ):
            raise CoreStorageUnavailable("Oracle recovery source identity is invalid.")
        current_digest = manifest_digest()
        if fingerprint.migration_digest == current_digest:
            if source_revision == self._revision:
                return None
            return CoreStorageRecovery(
                source_revision, self._revision, fingerprint.digest, current_digest
            )
        if source_revision.revision >= self._revision.revision:
            raise CoreStorageUnavailable(
                "Oracle schema recovery requires an earlier admitted revision."
            )
        catalog = forward_recovery_catalog(fingerprint.migration_digest)
        if catalog.target_digest != current_digest:
            raise CoreStorageUnavailable("Oracle recovery target differs from the selected schema.")
        return CoreStorageRecovery(
            source_revision,
            self._revision,
            fingerprint.digest,
            current_digest,
            route="forward_schema.v1",
            source_migration_digest=catalog.source_digest,
            transformation_digest=catalog.transformation_digest,
        )

    def _recovery(self, recovery, fingerprint=None):
        if recovery is None:
            return self._revision
        if (
            type(recovery) is not CoreStorageRecovery
            or recovery.target != self._revision
            or recovery.migration_digest != manifest_digest()
            or fingerprint is not None
            and self.recovery_plan(source_revision=recovery.source, fingerprint=fingerprint)
            != recovery.plan
        ):
            raise CoreStorageUnavailable("Oracle forward recovery differs from its fixed route.")
        if recovery.requires_preparation:
            catalog = forward_recovery_catalog(recovery.source_migration_digest)
            if (
                catalog.target_digest != recovery.migration_digest
                or catalog.transformation_digest != recovery.transformation_digest
            ):
                raise CoreStorageUnavailable(
                    "Oracle recovery transformations differ from the fixed route."
                )
        return recovery.source

    def verify_backup(
        self,
        *,
        native_tool_directory,
        archive_path,
        archive_digest,
        fingerprint,
        tool_version,
        recovery=None,
    ):
        self._recovery(recovery, fingerprint)
        from branespace.data_layer.oracle.runtime.archive import TOOL_VERSION, verify_core_archive

        if (
            native_tool_directory is not None
            or tool_version != TOOL_VERSION
            or type(fingerprint) is not CoreStorageFingerprint
            or fingerprint.history.identity != self._revision.identity
        ):
            raise CoreStorageUnavailable("Oracle backup identity or tool profile is unsupported.")
        plan = (
            forward_recovery_catalog(recovery.source_migration_digest)
            if recovery is not None and recovery.requires_preparation
            else None
        )
        if plan is not None:
            with recovery_workspace(self._operator, self._runtime):
                pass
        with open_connection(self._operator, maintenance=True) as connection:
            transactions = OracleUnitOfWork(connection, readonly=True)
            with transactions.read_snapshot():
                if plan is None:
                    current = inspect_current_history(connection, transactions)
                    self._selection(connection, current, transactions)
                    catalog = require_catalog(connection, transactions=transactions)
                else:
                    # Verify retained source bytes against their trusted declaration,
                    # including while the selected schema is awaiting maintenance.
                    _require_personal_namespace(connection)
                    require_maintenance_privileges(connection, self._runtime)
                    catalog = None
                return verify_core_archive(
                    connection,
                    archive_path=archive_path,
                    archive_digest=archive_digest,
                    fingerprint=fingerprint,
                    catalog=catalog,
                    runtime_user=self._runtime.user,
                    expected_profile=None if plan is None else plan.declaration.catalog_profile,
                    migrations=None if plan is None else plan.source,
                )

    def prepare_recovery(
        self,
        *,
        native_tool_directory,
        archive_path,
        archive_digest,
        fingerprint,
        tool_version,
        recovery,
        prepared_archive_path,
    ):
        from branespace.data_layer.oracle.runtime.archive import TOOL_VERSION

        self._recovery(recovery, fingerprint)
        if (
            recovery is None
            or not recovery.requires_preparation
            or recovery.prepared
            or tool_version != TOOL_VERSION
            or native_tool_directory is not None
        ):
            raise CoreStorageUnavailable("Oracle preparation requires an exact declared plan.")
        prepared = prepare_recovery_archive(
            self,
            archive_path=archive_path,
            archive_digest=archive_digest,
            fingerprint=fingerprint,
            recovery=recovery,
            prepared_archive_path=prepared_archive_path,
        )
        return replace(
            recovery,
            prepared_fingerprint_digest=prepared.fingerprint.digest,
            prepared_archive_digest=prepared.archive_digest,
            prepared_tool_version=prepared.tool_version,
        )

    def verify_recovery_preparation(
        self,
        *,
        native_tool_directory,
        archive_path,
        fingerprint,
        recovery,
    ):
        from branespace.data_layer.oracle.runtime.archive import TOOL_VERSION

        self._recovery(recovery, fingerprint)
        if (
            recovery is None
            or not recovery.requires_preparation
            or not recovery.prepared
            or recovery.prepared_tool_version != TOOL_VERSION
            or native_tool_directory is not None
        ):
            raise CoreStorageUnavailable("Oracle prepared recovery is incomplete.")
        actual = read_prepared_recovery(
            self,
            archive_path=archive_path,
            archive_digest=recovery.prepared_archive_digest,
        )
        if (
            actual.digest != recovery.prepared_fingerprint_digest
            or actual.migration_digest != recovery.migration_digest
            or (actual.history, actual.event_id, actual.event_sequence)
            != (fingerprint.history, fingerprint.event_id, fingerprint.event_sequence)
        ):
            raise CoreStorageUnavailable("Prepared Oracle facts differ from fixed recovery.")
        return actual

    def current_history(self, *, transition=None):
        with open_connection(self._operator, maintenance=True) as connection:
            transactions = OracleUnitOfWork(connection, readonly=True)
            with transactions.read_snapshot():
                current = inspect_current_history(connection, transactions)
                revision = self._revision
                if transition is not None and current.transition_digest != transition.digest:
                    revision = self._recovery(transition.recovery)
                self._selection(
                    connection,
                    current,
                    transactions,
                    revision=revision,
                    admission_migration_digest=transition.recovery.source_migration_digest
                    if transition is not None
                    and transition.recovery is not None
                    and current.transition_digest != transition.digest
                    else None,
                )
                return current

    def verify_publication(self, admission, retention):
        with open_connection(self._operator, maintenance=True) as connection:
            transactions = OracleUnitOfWork(connection, readonly=True)
            with transactions.read_snapshot():
                self._selection(connection, admission, transactions)
                if current_exclusions(connection, transactions) != retention.exclusions:
                    raise CoreStorageUnavailable(
                        "Personal restoration exclusions differ from review."
                    )

    @contextmanager
    def restoration(self, *, expected_fingerprint, transition):
        if type(expected_fingerprint) is not CoreStorageFingerprint:
            raise CoreStorageUnavailable("Personal restoration requires an exact current snapshot.")
        expected = expected_fingerprint.history
        if (
            type(transition) is not CoreHistoryTransition
            or transition.identity != self._revision.identity
            or expected.identity != transition.identity
            or expected.history_id
            not in {transition.departed_history_id, transition.backup_history_id}
            or (expected.anchor_id, expected.anchor_digest)
            != (transition.anchor_id, transition.anchor_digest)
            or transition.departed_generation != 0
        ):
            raise CoreStorageUnavailable("Personal restoration requires its exact fixed intent.")
        source_revision = self._recovery(transition.recovery)
        replacement = (
            transition.recovery.prepared_fingerprint_digest
            if transition.recovery is not None and transition.recovery.requires_preparation
            else transition.fingerprint_digest
        )
        revision = source_revision if expected_fingerprint.digest == replacement else self._revision
        source_migration = (
            transition.recovery.source_migration_digest
            if transition.recovery is not None and revision == source_revision
            else None
        )
        with (
            open_connection(self._operator, maintenance=True) as connection,
            _initialization_lock(connection, self._operator.namespace) as lock,
        ):
            transactions = OracleUnitOfWork(connection)
            with transactions.transaction(defer_unstarted=True):
                self._selection(
                    connection,
                    expected,
                    transactions,
                    revision=revision,
                    admission_migration_digest=source_migration,
                )
                require_maintenance_privileges(connection, self._runtime)
            lease = OraclePersonalRestoreLease(self, connection, lock, expected, transition)
            try:
                if expected_fingerprint.digest == replacement:
                    # An imported backup may still have invalidated views when
                    # acknowledgement was lost before native readback. Inspect
                    # the exact job and use the same bounded fresh-snapshot
                    # handling as confirmation; never repeat replacement.
                    _inspect_replacement(lease, expected_fingerprint, revision, 300)
                else:
                    with lease.snapshot(expected, revision=revision) as snapshot:
                        if snapshot.fingerprint() != expected_fingerprint:
                            raise CoreStorageUnavailable(
                                "Personal database changed after restore preparation."
                            )
                yield lease
                lease._require_open()
            finally:
                lease._closed = True


class OraclePersonalRestoreLease:
    def __init__(self, owner, connection, lock, history, transition):
        self._namespace, self._connection, self._lock = owner, connection, lock
        self._candidate_history, self._transition = history, transition
        self._source_revision = owner._recovery(transition.recovery)
        recovery = transition.recovery
        self._source_migration = None if recovery is None else recovery.source_migration_digest
        prepared = recovery is not None and recovery.requires_preparation
        self._replacement_fingerprint = (
            recovery.prepared_fingerprint_digest if prepared else transition.fingerprint_digest
        )
        self._replacement_archive = (
            recovery.prepared_archive_digest if prepared else transition.backup_digest
        )
        self._archive_namespace = (
            recovery_namespace(owner._operator.namespace) if prepared else None
        )
        self._thread, self._deadline = get_ident(), time.monotonic() + 300
        self._closed, self._unknown, self._confirmed = False, False, None

    def _require_open(self):
        if (
            self._closed
            or self._unknown
            or self._thread != get_ident()
            or time.monotonic() >= self._deadline
        ):
            raise CoreStorageUnavailable("Personal Oracle restoration custody is unavailable.")
        self._lock.require_held()

    def snapshot(self, history, *, timeout=300, revision=None):
        self._require_open()
        return native_snapshot(
            self,
            self._connection,
            history,
            self._namespace._revision if revision is None else revision,
            timeout=min(timeout, int(self._deadline - time.monotonic())),
            admission_migration_digest=self._source_migration
            if revision == self._source_revision
            else None,
        )

    def _require_fingerprint(self, expected):
        if (
            type(expected) is not CoreStorageFingerprint
            or expected.digest != self._replacement_fingerprint
            or expected.history.identity != self._transition.identity
            or expected.history.history_id != self._transition.backup_history_id
            or (expected.event_id, expected.event_sequence)
            != (self._transition.backup_event_id, self._transition.backup_event_sequence)
        ):
            raise CoreStorageUnavailable("Oracle replacement differs from its exact backup intent.")

    def prepare_replacement(
        self, *, native_tool_directory, archive_path, archive_digest, fingerprint, tool_version
    ):
        from branespace.data_layer.oracle.runtime.archive import TOOL_VERSION, prepare_replacement

        self._require_open()
        self._require_fingerprint(fingerprint)
        if (
            native_tool_directory is not None
            or tool_version != TOOL_VERSION
            or archive_digest != self._replacement_archive
        ):
            raise CoreStorageUnavailable("Oracle replacement archive identity is unsupported.")
        return prepare_replacement(
            self,
            archive_path=archive_path,
            expected_archive_digest=archive_digest,
            expected_fingerprint=fingerprint,
            timeout=min(300, int(self._deadline - time.monotonic())),
        )

    def confirm_replacement(self, expected, *, timeout=300):
        self._require_open()
        self._require_fingerprint(expected)
        if type(timeout) is not int or not 1 <= timeout <= 300:
            raise CoreStorageUnavailable("Oracle replacement inspection deadline is invalid.")
        actual = _inspect_replacement(self, expected, self._source_revision, timeout)
        self._candidate_history, self._confirmed = expected.history, expected
        return actual

    def publish_history(self, transition, retention):
        self._require_open()
        if transition != self._transition or self._confirmed is None:
            raise CoreStorageUnavailable("Oracle history publication lacks confirmed replacement.")
        session = OracleConversationSession(
            self._connection,
            self._namespace._revision.identity.store_id,
            expected_revision=self._source_revision,
            expected_history=self._candidate_history,
        )
        try:
            with session.transactions.transaction() as scope:
                session.require_participants(scope)
                admission = OracleHistoryStore(self._connection, session.transactions).publish(
                    transition, scope=scope
                )
                session._expected_history = admission
                session._expected_revision = self._namespace._revision
                publish_exclusions(session, scope, transition=transition, retention=retention)
                session.require_participants(scope)
                self._namespace._selection(self._connection, admission, session.transactions)
                self._require_open()
            self._candidate_history = admission
            return admission
        except BaseException:
            self._unknown = True
            raise
