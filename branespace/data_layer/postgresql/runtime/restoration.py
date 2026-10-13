"""Selected PostgreSQL capture and replacement; independent host custody stays outside."""

from contextlib import contextmanager
from pathlib import Path

from branespace.data_layer.postgresql.database.connection import open_connection
from branespace.data_layer.postgresql.database.native_tools import (
    TOOL_VERSION,
    PostgreSQLTools,
    export_core,
    prepare_replacement,
)
from branespace.data_layer.postgresql.database.object_manifest import capture_object_roster
from branespace.data_layer.postgresql.runtime.exclusions import (
    current_exclusions,
    publish_exclusions,
)
from branespace.data_layer.postgresql.runtime.history import (
    PostgreSQLHistoryReader,
    inspect_current_history,
)
from branespace.data_layer.postgresql.runtime.namespace import PostgreSQLManagedNamespace
from branespace.data_layer.postgresql.runtime.retained import capture_retained_tail
from branespace.data_layer.postgresql.transactions.unit_of_work import (
    PostgreSQLUnitOfWork,
    postgresql_read_snapshot,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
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
