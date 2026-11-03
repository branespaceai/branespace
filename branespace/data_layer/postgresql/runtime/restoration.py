"""Selected PostgreSQL capture and replacement; independent host custody stays outside."""

import time
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from threading import get_ident

from branespace.data_layer.postgresql.agents.composition.session import (
    PostgreSQLConversationSession,
)
from branespace.data_layer.postgresql.database.connection import open_connection
from branespace.data_layer.postgresql.database.migrations import (
    forward_recovery_catalog,
    manifest_digest,
)
from branespace.data_layer.postgresql.database.native_tools import (
    TOOL_VERSION,
    PostgreSQLTools,
    export_core,
    prepare_archive,
    prepare_replacement,
    read_prepared_archive,
    verify_core_archive,
)
from branespace.data_layer.postgresql.database.object_manifest import capture_object_roster
from branespace.data_layer.postgresql.database.schema import _initialization_lock
from branespace.data_layer.postgresql.database.snapshot import native_snapshot
from branespace.data_layer.postgresql.runtime.exclusions import (
    current_exclusions,
    publish_exclusions,
)
from branespace.data_layer.postgresql.runtime.history import (
    PostgreSQLHistoryReader,
    PostgreSQLHistoryStore,
    inspect_current_history,
)
from branespace.data_layer.postgresql.runtime.namespace import PostgreSQLManagedNamespace
from branespace.data_layer.postgresql.runtime.personal import (
    PostgreSQLPersonalCoreBackup,
    _require_personal_namespace,
)
from branespace.data_layer.postgresql.runtime.privileges import (
    grant_runtime_access,
    require_maintenance_privileges,
)
from branespace.data_layer.postgresql.runtime.provider_selection import require_session_admission
from branespace.data_layer.postgresql.runtime.retained import capture_retained_tail
from branespace.data_layer.postgresql.transactions.unit_of_work import (
    PostgreSQLUnitOfWork,
    postgresql_read_snapshot,
)
from branespace.kernel.domain.substrate.storage import (
    CoreHistoryTransition,
    CoreStorageFingerprint,
    CoreStorageRecovery,
    CoreStorageRevision,
    CoreStorageUnavailable,
)
from branespace.kernel.ports.substrate.namespace import CapturedCoreBackup


class PostgreSQLManagedStorageRestoration:
    def __init__(self, operator, runtime, revision, *, expected_history=None):
        self._operator = operator
        self._revision = revision
        self._namespace = PostgreSQLManagedNamespace(
            operator,
            runtime,
            expected_store_id=revision.identity.store_id,
            expected_identity=revision.identity,
            expected_revision=revision,
            expected_history=expected_history,
        )

    @staticmethod
    def _tools(directory):
        if not isinstance(directory, Path) or not directory.is_absolute():
            raise CoreStorageUnavailable(
                "PostgreSQL restoration requires its native tool directory."
            )
        return PostgreSQLTools(directory / "pg_dump", directory / "pg_restore")

    def inspect(self):
        return self._namespace.inspect()

    def enroll_anchor(self, enrollment, *, departed):
        return self._namespace.enroll_anchor(enrollment, departed=departed)

    @contextmanager
    def capture(
        self,
        *,
        expected_history,
        departed,
        native_tool_directory,
        archive_path,
        boundary=None,
    ):
        tools = self._tools(native_tool_directory)
        with (
            self._namespace.capture(expected_history=expected_history, departed=departed) as lease,
            lease.snapshot(timeout=300) as snapshot,
        ):
            artifact = export_core(snapshot, tools, self._operator, archive_path)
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
        with (
            open_connection(self._operator, readonly=True) as connection,
            postgresql_read_snapshot(connection),
        ):
            return inspect_current_history(
                connection, expected_store_id=self._revision.identity.store_id
            )

    @contextmanager
    def restoration(self, *, expected_history, departed, recovery=False):
        with self._namespace.restoration(
            expected_history=expected_history, departed=departed, recovery=recovery
        ) as lease:
            yield PostgreSQLManagedRestoreLease(self, lease)

    def verify_publication(self, admission, retention):
        with (
            open_connection(self._operator, readonly=True) as connection,
            postgresql_read_snapshot(connection),
        ):
            transactions = PostgreSQLUnitOfWork(connection)
            PostgreSQLHistoryReader(connection, transactions).require_current(admission)
            if current_exclusions(connection, transactions) != retention.exclusions:
                raise CoreStorageUnavailable(
                    "Published restore exclusions differ from retained evidence."
                )

    def finish_restoration(self, transition, admission):
        return self._namespace.finish_restoration(transition, admission)


class PostgreSQLManagedRestoreLease:
    """Native writer and immutable archive custody never escape the adapter."""

    def __init__(self, owner, lease):
        self._owner, self._lease = owner, lease

    def prepare_replacement(
        self, *, native_tool_directory, archive_path, archive_digest, fingerprint, tool_version
    ):
        if tool_version != TOOL_VERSION:
            raise CoreStorageUnavailable("Native PostgreSQL archive version is unsupported.")
        return prepare_replacement(
            self._lease,
            tools=self._owner._tools(native_tool_directory),
            destination=self._owner._operator,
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


class PostgreSQLPersonalCoreRestoration:
    """Same-instance native recovery; no managed namespace or automatic replacement."""

    def __init__(self, operator, runtime, revision):
        self._operator, self._runtime, self._revision = operator, runtime, revision

    _tools = staticmethod(PostgreSQLPersonalCoreBackup._tools)

    def _selection(self, connection, history, *, revision=None, admission_migration_digest=None):
        revision = self._revision if revision is None else revision
        _require_personal_namespace(connection)
        require_session_admission(
            connection,
            expected_store_id=self._revision.identity.store_id,
            expected_revision=revision,
            expected_history=history,
            admission_migration_digest=admission_migration_digest,
        )

    def recovery_plan(self, *, source_revision, fingerprint):
        if (
            type(source_revision) is not CoreStorageRevision
            or type(fingerprint) is not CoreStorageFingerprint
            or source_revision.identity != self._revision.identity
            or fingerprint.history.identity != self._revision.identity
        ):
            raise CoreStorageUnavailable("PostgreSQL recovery source identity is invalid.")
        current_digest = manifest_digest()
        if fingerprint.migration_digest == current_digest:
            if source_revision == self._revision:
                return None
            return CoreStorageRecovery(
                source_revision, self._revision, fingerprint.digest, current_digest
            )
        if source_revision.revision >= self._revision.revision:
            raise CoreStorageUnavailable(
                "PostgreSQL schema recovery requires an earlier admitted revision."
            )
        catalog = forward_recovery_catalog(fingerprint.migration_digest)
        if catalog.target_digest != current_digest:
            raise CoreStorageUnavailable(
                "PostgreSQL recovery target differs from the selected schema."
            )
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
            raise CoreStorageUnavailable(
                "PostgreSQL forward recovery differs from its fixed route."
            )
        if recovery.requires_preparation:
            catalog = forward_recovery_catalog(recovery.source_migration_digest)
            if (
                catalog.target_digest != recovery.migration_digest
                or catalog.transformation_digest != recovery.transformation_digest
            ):
                raise CoreStorageUnavailable(
                    "PostgreSQL recovery transformations differ from the fixed route."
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
        if (
            tool_version != TOOL_VERSION
            or type(fingerprint) is not CoreStorageFingerprint
            or fingerprint.history.identity != self._revision.identity
        ):
            raise CoreStorageUnavailable("PostgreSQL backup identity is unsupported.")
        return verify_core_archive(
            self._tools(native_tool_directory),
            self._operator,
            archive_path,
            archive_digest,
            fingerprint,
            runtime_user=self._runtime.user,
            profile="personal",
            expected_profile=(
                forward_recovery_catalog(
                    recovery.source_migration_digest
                ).declaration.archive_profile
                if recovery is not None and recovery.requires_preparation
                else None
            ),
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
        self._recovery(recovery, fingerprint)
        if (
            recovery is None
            or not recovery.requires_preparation
            or recovery.prepared
            or tool_version != TOOL_VERSION
        ):
            raise CoreStorageUnavailable("PostgreSQL preparation requires an exact declared plan.")
        prepared = prepare_archive(
            self,
            self._tools(native_tool_directory),
            archive_path,
            archive_digest,
            fingerprint,
            recovery,
            prepared_archive_path,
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
        self._recovery(recovery, fingerprint)
        if (
            recovery is None
            or not recovery.requires_preparation
            or not recovery.prepared
            or recovery.prepared_tool_version != TOOL_VERSION
        ):
            raise CoreStorageUnavailable("PostgreSQL prepared recovery is incomplete.")
        actual = read_prepared_archive(
            self._tools(native_tool_directory),
            self._operator,
            archive_path,
            recovery.prepared_archive_digest,
            self._runtime.user,
        )
        if (
            actual.digest != recovery.prepared_fingerprint_digest
            or actual.migration_digest != recovery.migration_digest
            or (actual.history, actual.event_id, actual.event_sequence)
            != (fingerprint.history, fingerprint.event_id, fingerprint.event_sequence)
        ):
            raise CoreStorageUnavailable("Prepared PostgreSQL facts differ from fixed recovery.")
        return actual

    def current_history(self, *, transition=None):
        with (
            open_connection(self._operator, readonly=True) as connection,
            postgresql_read_snapshot(connection),
        ):
            history = inspect_current_history(
                connection, expected_store_id=self._revision.identity.store_id
            )
            revision = self._revision
            if transition is not None and history.transition_digest != transition.digest:
                revision = self._recovery(transition.recovery)
            self._selection(
                connection,
                history,
                revision=revision,
                admission_migration_digest=(
                    transition.recovery.source_migration_digest
                    if transition is not None
                    and transition.recovery is not None
                    and history.transition_digest != transition.digest
                    else None
                ),
            )
            return history

    def verify_publication(self, admission, retention):
        with (
            open_connection(self._operator, readonly=True) as connection,
            postgresql_read_snapshot(connection),
        ):
            self._selection(connection, admission)
            if (
                current_exclusions(connection, PostgreSQLUnitOfWork(connection))
                != retention.exclusions
            ):
                raise CoreStorageUnavailable("Personal restoration exclusions differ from review.")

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
            open_connection(self._operator) as connection,
            _initialization_lock(connection, self._operator.namespace),
        ):
            # Ordinary transactions take the shared side of this same lock.
            # Session custody survives pg_restore's replacement of every table.
            self._selection(
                connection, expected, revision=revision, admission_migration_digest=source_migration
            )
            require_maintenance_privileges(connection, self._runtime)
            lease = PostgreSQLPersonalRestoreLease(self, connection, expected, transition)
            try:
                with lease.snapshot(expected, revision=revision) as snapshot:
                    if snapshot.fingerprint() != expected_fingerprint:
                        raise CoreStorageUnavailable(
                            "Personal database changed after restore preparation."
                        )
                yield lease
                lease._require_open()
            finally:
                lease._closed = True


class PostgreSQLPersonalRestoreLease:
    def __init__(self, owner, connection, history, transition):
        self._namespace, self._connection, self._candidate_history = owner, connection, history
        self._transition = transition
        self._source_revision = owner._recovery(transition.recovery)
        recovery = transition.recovery
        self._source_migration = None if recovery is None else recovery.source_migration_digest
        self._replacement_fingerprint = (
            recovery.prepared_fingerprint_digest
            if recovery is not None and recovery.requires_preparation
            else transition.fingerprint_digest
        )
        self._replacement_archive = (
            recovery.prepared_archive_digest
            if recovery is not None and recovery.requires_preparation
            else transition.backup_digest
        )
        self._thread, self._deadline = get_ident(), time.monotonic() + 300
        self._closed, self._unknown, self._confirmed = False, False, None

    def _require_open(self):
        if (
            self._closed
            or self._unknown
            or self._connection.closed
            or self._thread != get_ident()
            or time.monotonic() >= self._deadline
        ):
            raise CoreStorageUnavailable("Personal PostgreSQL restoration custody is unavailable.")
        self._connection.execute("SELECT 1")

    def snapshot(self, history, *, timeout=60, revision=None):
        self._require_open()
        remaining = min(timeout, int(self._deadline - time.monotonic()))
        return native_snapshot(
            self,
            self._connection,
            history,
            self._namespace._revision if revision is None else revision,
            timeout=remaining,
            profile="personal",
            admission_migration_digest=(
                self._source_migration if revision == self._source_revision else None
            ),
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
            raise CoreStorageUnavailable("PostgreSQL replacement differs from its exact intent.")

    def prepare_replacement(
        self, *, native_tool_directory, archive_path, archive_digest, fingerprint, tool_version
    ):
        self._require_open()
        self._require_fingerprint(fingerprint)
        if tool_version != TOOL_VERSION or archive_digest != self._replacement_archive:
            raise CoreStorageUnavailable("PostgreSQL replacement archive identity is unsupported.")
        return prepare_replacement(
            self,
            tools=self._namespace._tools(native_tool_directory),
            destination=self._namespace._operator,
            archive_path=archive_path,
            expected_archive_digest=archive_digest,
            expected_fingerprint=fingerprint,
            timeout=min(60, int(self._deadline - time.monotonic())),
            profile="personal",
        )

    def confirm_replacement(self, expected, *, timeout=60):
        self._require_open()
        self._require_fingerprint(expected)
        with self.snapshot(
            expected.history, timeout=timeout, revision=self._source_revision
        ) as snapshot:
            actual = snapshot.fingerprint()
        if actual != expected:
            raise CoreStorageUnavailable("PostgreSQL replacement differs from the fixed backup.")
        self._candidate_history, self._confirmed = expected.history, expected
        return actual

    def publish_history(self, transition, retention):
        self._require_open()
        if transition != self._transition or self._confirmed is None:
            raise CoreStorageUnavailable(
                "PostgreSQL history publication lacks confirmed replacement."
            )
        session = PostgreSQLConversationSession(
            self._connection,
            self._namespace._revision.identity.store_id,
            expected_revision=self._source_revision,
            expected_history=self._candidate_history,
        )
        try:
            # The independent runtime view must observe committed grants before
            # the fixed history writer begins. Existing restore custody excludes
            # ordinary readers throughout both stages.
            grant_runtime_access(self._connection, self._namespace._runtime)
            with session.transactions.transaction() as scope:
                session.require_participants(scope)
                admission = PostgreSQLHistoryStore(self._connection, session.transactions).publish(
                    transition, scope=scope
                )
                session._expected_history = admission
                # Publication advances both history and, for a retained older
                # backup, the admitted provider revision to the recovery target.
                # Subsequent participants must check that exact new identity.
                session._expected_revision = self._namespace._revision
                publish_exclusions(session, scope, transition=transition, retention=retention)
                session.require_participants(scope)
                self._namespace._selection(self._connection, admission)
                self._require_open()
            self._candidate_history = admission
            return admission
        except BaseException:
            self._unknown = True
            raise
