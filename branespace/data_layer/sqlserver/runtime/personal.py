"""Personal SQLServer bootstrap and maintenance under the host's independent custody."""

from contextlib import contextmanager

from branespace.data_layer.sqlserver.database.connection import open_connection
from branespace.data_layer.sqlserver.database.migrations import (
    forward_recovery_catalog,
    load_migrations,
    require_migration_history,
)
from branespace.data_layer.sqlserver.database.schema import _initialization_lock
from branespace.data_layer.sqlserver.database.statements import row
from branespace.data_layer.sqlserver.runtime.history import (
    _require_history_admission,
    inspect_current_history,
)
from branespace.data_layer.sqlserver.runtime.identity import inspect_core_identity
from branespace.data_layer.sqlserver.runtime.privileges import (
    grant_runtime_access,
    require_maintenance_privileges,
    require_runtime_privileges,
)
from branespace.data_layer.sqlserver.runtime.provider import SQLServerCoreStorageBootstrap
from branespace.data_layer.sqlserver.runtime.provider_selection import (
    _maintain_selection,
    require_selected_revision,
    require_session_admission,
)
from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.plugin_api.infrastructure.maintenance_v1 import (
    CoreStorageMaintenanceScope,
    CoreStorageMigration,
    require_maintenance_transition,
)

# Only explicitly reviewed, exact native migration identities belong here.
# An undeclared future migration requires recovery review before a normal update.
APPROVED_NORMAL_UPDATE_MIGRATIONS: tuple[CoreStorageMigration, ...] = ()


def _require_personal_namespace(connection):
    present = row(
        connection,
        "SELECT 1 FROM sys.tables WHERE schema_id=SCHEMA_ID() AND name='managed_namespace_history'",
    )
    if (
        present is not None
        and row(connection, "SELECT TOP (1) 1 FROM managed_namespace_history ") is not None
    ):
        raise CoreStorageUnavailable(
            "Managed Core requires its explicit namespace drain and barrier."
        )


class SQLServerPersonalCoreStorageBootstrap:
    def __init__(self, operator, runtime, *, expected_history=None):
        self._operator, self._runtime = operator, runtime
        self._history = expected_history

    def _require_history(self, connection, transactions, identity):
        _require_history_admission(
            inspect_current_history(connection, transactions, expected_store_id=identity.store_id),
            self._history,
        )

    def initialize(self, identity):
        with open_connection(self._operator, namespace_required=False) as connection:
            _require_personal_namespace(connection)
        applied = SQLServerCoreStorageBootstrap(self._operator).initialize(identity)
        with (
            open_connection(self._operator) as connection,
            _initialization_lock(connection, self._operator.namespace),
        ):
            _require_personal_namespace(connection)
            if (
                inspect_core_identity(
                    connection, SQLServerUnitOfWork(connection), expected_store_id=identity.store_id
                )
                != identity
            ):
                raise CoreStorageUnavailable("SQLServer initialization identity differs.")
            grant_runtime_access(connection, self._runtime)
        return applied

    def require_ready(self, identity):
        SQLServerCoreStorageBootstrap(self._runtime).require_ready(identity)
        with open_connection(self._runtime) as connection:
            transactions = SQLServerUnitOfWork(connection, readonly=True)
            with transactions.read_snapshot():
                _require_personal_namespace(connection)
                require_runtime_privileges(connection, self._runtime)

    def require_revision(self, revision):
        with open_connection(self._runtime) as connection:
            transactions = SQLServerUnitOfWork(connection, readonly=True)
            with transactions.read_snapshot():
                _require_personal_namespace(connection)
                require_session_admission(
                    connection,
                    expected_store_id=revision.identity.store_id,
                    expected_revision=revision,
                    expected_history=self._history,
                    transactions=transactions,
                )

    def require_maintenance_target(self, identity):
        with open_connection(self._operator, maintenance=True) as connection:
            transactions = SQLServerUnitOfWork(connection, readonly=True)
            with transactions.read_snapshot():
                _require_personal_namespace(connection)
                self._require_history(connection, transactions, identity)
                if (
                    inspect_core_identity(
                        connection, transactions, expected_store_id=identity.store_id
                    )
                    != identity
                ):
                    raise CoreStorageUnavailable("SQLServer maintenance identity differs.")
                require_migration_history(connection, complete=False)

    def inspect_maintenance(self, before, after) -> CoreStorageMaintenanceScope:
        require_maintenance_transition(before, after)
        with open_connection(self._operator, maintenance=True) as connection:
            transactions = SQLServerUnitOfWork(connection, readonly=True)
            with transactions.read_snapshot():
                _require_personal_namespace(connection)
                _require_history_admission(
                    inspect_current_history(
                        connection, transactions, expected_store_id=before.identity.store_id
                    ),
                    self._history,
                )
                require_selected_revision(
                    connection, before, transactions=transactions, current_schema=False
                )
                migrations = load_migrations()
                pending = require_migration_history(
                    connection, complete=False, migrations=migrations
                )
                require_maintenance_privileges(connection, self._runtime)
                return CoreStorageMaintenanceScope(
                    before,
                    after,
                    tuple(
                        CoreStorageMigration(item.version, item.name, item.checksum)
                        for item in migrations
                    ),
                    len(migrations) - len(pending),
                    approved_forward_migrations=APPROVED_NORMAL_UPDATE_MIGRATIONS,
                )

    def maintain(self, before, after, migration_digest):
        from branespace.data_layer.common.transactions.connections import (
            fence_local_storage_mutation,
        )

        with (
            fence_local_storage_mutation(before.identity),
            open_connection(self._operator, maintenance=True) as connection,
            _initialization_lock(connection, self._operator.namespace) as lease,
        ):
            _require_personal_namespace(connection)
            self._require_history(connection, SQLServerUnitOfWork(connection), before.identity)
            require_maintenance_privileges(connection, self._runtime)
            applied = _maintain_selection(
                connection,
                before=before,
                after=after,
                migration_digest=migration_digest,
                require_custody=lease.require_held,
            )
            grant_runtime_access(connection, self._runtime)
            return applied


def backup_for_update(operator, runtime, revision, scope, *, expected_history=None):
    if type(scope) is not CoreStorageMaintenanceScope or scope.after != revision:
        raise CoreStorageUnavailable("Update backup differs from its candidate revision.")
    scope.require_compatible_forward()
    if not scope.database_backup_required:
        raise CoreStorageUnavailable("Update backup requires pending reviewed schema work.")
    bootstrap = SQLServerPersonalCoreStorageBootstrap(
        operator, runtime, expected_history=expected_history
    )
    if bootstrap.inspect_maintenance(scope.before, revision) != scope:
        raise CoreStorageUnavailable("Update backup scope changed before capture.")
    catalog = forward_recovery_catalog(scope.applied_migration_digest)
    if (
        catalog.target_digest != scope.migration_digest
        or catalog.declaration.transformations != scope.pending
    ):
        raise CoreStorageUnavailable("Update backup differs from its declared recovery route.")
    from branespace.data_layer.common.native_files.sqlserver import shared_media
    from branespace.data_layer.sqlserver.database.catalog import require_catalog
    from branespace.data_layer.sqlserver.runtime.archive import _workspace

    with (
        shared_media(operator.backup_media),
        open_connection(operator, maintenance=True) as connection,
    ):
        transactions = SQLServerUnitOfWork(connection, readonly=True)
        with transactions.read_snapshot():
            require_selected_revision(
                connection, scope.before, transactions=transactions, migrations=catalog.source
            )
            require_catalog(
                connection,
                migrations=catalog.source,
                expected_profile=catalog.declaration.catalog_profile,
            )
            _workspace(connection)
    return SQLServerPersonalCoreBackup(operator, runtime, scope.before, recovery_catalog=catalog)


class SQLServerPersonalCoreBackup:
    """Native database capture while the host owns maintenance and recovery admission."""

    def __init__(self, operator, runtime, revision, *, recovery_catalog=None):
        self._operator, self._runtime, self._revision = operator, runtime, revision
        self._catalog = recovery_catalog
        self._migrations = None if recovery_catalog is None else recovery_catalog.source

    def enroll_anchor(self, enrollment):
        from branespace.data_layer.common.transactions.connections import (
            fence_local_storage_mutation,
        )

        with fence_local_storage_mutation(self._revision.identity):
            from branespace.data_layer.sqlserver.runtime.history import SQLServerHistoryStore
            from branespace.kernel.domain.substrate.storage import CoreAnchorEnrollment

            if (
                type(enrollment) is not CoreAnchorEnrollment
                or enrollment.identity != self._revision.identity
            ):
                raise CoreStorageUnavailable("Personal backup anchor belongs to another store.")
            with (
                open_connection(self._operator, maintenance=True) as connection,
                _initialization_lock(connection, self._operator.namespace),
            ):
                _require_personal_namespace(connection)
                transactions = SQLServerUnitOfWork(connection)
                with transactions.transaction(defer_unstarted=True) as scope:
                    require_selected_revision(
                        connection,
                        self._revision,
                        transactions=transactions,
                        migrations=self._migrations,
                    )
                    require_maintenance_privileges(connection, self._runtime)
                    return SQLServerHistoryStore(connection, transactions).enroll_anchor(
                        enrollment, scope=scope
                    )

    def capture(self, *, expected_history, native_tool_directory, archive_path, boundary=None):
        return self._capture(expected_history, native_tool_directory, archive_path, boundary)

    @contextmanager
    def _capture(self, expected_history, native_tool_directory, archive_path, boundary):
        from branespace.data_layer.sqlserver.runtime.archive import export_core
        from branespace.data_layer.sqlserver.runtime.history import SQLServerHistoryReader
        from branespace.data_layer.sqlserver.runtime.objects import capture_object_roster
        from branespace.data_layer.sqlserver.runtime.retained import capture_retained_tail
        from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
        from branespace.kernel.ports.substrate.namespace import CapturedCoreBackup

        if (
            type(expected_history) is not CoreHistoryAdmission
            or expected_history.identity != self._revision.identity
            or expected_history.anchor_id is None
        ):
            raise CoreStorageUnavailable("Personal backup requires its exact enrolled history.")
        with (
            open_connection(self._operator, maintenance=True) as control,
            _initialization_lock(control, self._operator.namespace) as ddl_lock,
        ):
            _require_personal_namespace(control)
            transactions = SQLServerUnitOfWork(control)
            # The ordinary writer gate permits coherent native readers on other
            # connections. It remains held until every host archive domain is done.
            with transactions.transaction(defer_unstarted=True) as scope:
                require_selected_revision(
                    control, self._revision, transactions=transactions, migrations=self._migrations
                )
                require_maintenance_privileges(control, self._runtime)
                SQLServerHistoryReader(control, transactions).require_current(expected_history)
                with open_connection(self._operator, maintenance=True) as connection:
                    lease = _PersonalCaptureLease(
                        self, connection, expected_history, ddl_lock, transactions, scope
                    )
                    try:
                        with lease.snapshot() as snapshot:
                            artifact = export_core(
                                snapshot, archive_path, native_tool_directory=native_tool_directory
                            )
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
                            snapshot.require_active()
                    finally:
                        lease.close()


class _PersonalCaptureLease:
    def __init__(self, owner, connection, history, ddl_lock, transactions, scope):
        from threading import get_ident

        self._namespace, self._connection, self._history = owner, connection, history
        self._ddl_lock, self._transactions, self._scope = ddl_lock, transactions, scope
        self._thread, self._closed = get_ident(), False

    def _require_open(self):
        from threading import get_ident

        from branespace.kernel.ports.substrate.transactions import TransactionError

        if self._closed or self._thread != get_ident():
            raise CoreStorageUnavailable("Personal backup custody is unavailable.")
        self._ddl_lock.require_held()
        try:
            self._transactions.require_active(self._scope)
        except TransactionError:
            raise CoreStorageUnavailable("Personal backup writer exclusion was lost.") from None

    def snapshot(self):
        from branespace.data_layer.sqlserver.database.snapshot import native_snapshot

        self._require_open()
        return native_snapshot(
            self,
            self._connection,
            self._history,
            self._namespace._revision,
            timeout=300,
            migrations=self._namespace._migrations,
            expected_profile=None
            if self._namespace._catalog is None
            else self._namespace._catalog.declaration.catalog_profile,
        )

    def close(self):
        self._closed = True


def prepare_recovery_archive(
    owner, *, archive_path, archive_digest, fingerprint, recovery, prepared_archive_path
):
    """Transform a native backup only in the separately provisioned recovery database."""
    import json
    import os
    import time
    from dataclasses import replace
    from types import SimpleNamespace

    from branespace.data_layer.sqlserver.database.migrations import run_forward_migrations
    from branespace.data_layer.sqlserver.database.snapshot import native_snapshot
    from branespace.data_layer.sqlserver.runtime import archive

    plan = forward_recovery_catalog(recovery.source_migration_digest)
    deadline = time.monotonic() + 300
    locator = prepared_archive_path.with_name(prepared_archive_path.name + ".workspace.json")
    if prepared_archive_path.exists() or locator.exists():
        raise CoreStorageUnavailable("SQL Server recovery preparation already has retained state.")
    with (
        open_connection(owner._operator, maintenance=True) as control,
        _initialization_lock(control, owner._operator.namespace) as lock,
        open_connection(owner._operator, maintenance=True) as connection,
    ):
        transactions = SQLServerUnitOfWork(control)
        with transactions.transaction(defer_unstarted=True):
            current = inspect_current_history(control, transactions)
            owner._selection(control, current, transactions)
            require_maintenance_privileges(control, owner._runtime)
        workspace, targets = archive._workspace(connection)
        with (
            archive._verified_archive(
                archive_path,
                archive_digest,
                fingerprint,
                None,
                deadline,
                runtime_user=owner._runtime.user,
                migrations=plan.source,
                expected_profile=plan.declaration.catalog_profile,
            ) as (packed, _, _, files),
            archive.shared_media(owner._operator.backup_media) as shared,
            shared.create() as source,
            shared.create() as empty,
        ):
            with packed.open("database.bak") as native:
                while chunk := native.read(archive._CHUNK):
                    archive._deadline(deadline)
                    if source.stream.write(chunk) != len(chunk):
                        raise CoreStorageUnavailable(
                            "SQL Server recovery media copy was incomplete."
                        )
            source.stream.flush()
            os.fsync(source.stream.fileno())
            source.seal()
            # This private locator reserves the exact native workspace attempt.
            # A failed/uncertain restore or DDL retains it and the media for inspection.
            with archive._archive(locator, create=True) as record:
                record.write(
                    json.dumps(
                        {
                            "schema": "branespace.sqlserver_recovery_workspace.v1",
                            "source_archive_digest": archive_digest,
                            "source_fingerprint_digest": fingerprint.digest,
                            "transformation_digest": recovery.transformation_digest,
                            "database": owner._operator.database,
                            "workspace": workspace,
                            "source_media": source.server_path,
                            "empty_workspace_media": empty.server_path,
                        },
                        sort_keys=True,
                        separators=(",", ":"),
                    ).encode()
                )
                record.flush()
                os.fsync(record.fileno())
            lock.require_held()
            archive._backup(connection, workspace, empty, deadline)
            archive._restore(connection, workspace, source, files, targets, deadline)

            # RESTORE selects the workspace on the media-control session, but
            # that session's immutable provenance still names the original DB.
            # Give workspace transactions their own exact coordinate and lock;
            # retain original Core exclusion on the independent control session.
            with (
                open_connection(
                    replace(owner._operator, database=workspace),
                    maintenance=True,
                ) as workspace_connection,
                _initialization_lock(
                    workspace_connection, owner._operator.namespace
                ) as workspace_custody,
            ):

                def require_current():
                    archive._deadline(deadline)
                    lock.require_held()
                    workspace_custody.require_held()
                    source.require_held()
                    if row(workspace_connection, "SELECT DB_NAME() AS name")["name"] != workspace:
                        raise CoreStorageUnavailable(
                            "SQL Server preparation left its recovery workspace."
                        )

                def remaining():
                    require_current()
                    return max(1, min(300, int(deadline - time.monotonic())))

                lease = SimpleNamespace(_require_open=require_current)
                if archive._command(
                    workspace_connection,
                    "DBCC CHECKDB("
                    + archive.identifier(workspace)
                    + ") WITH NO_INFOMSGS,ALL_ERRORMSGS",
                    deadline=deadline,
                ):
                    raise CoreStorageUnavailable("SQL Server source database verification failed.")
                with native_snapshot(
                    lease,
                    workspace_connection,
                    fingerprint.history,
                    recovery.source,
                    timeout=remaining(),
                    migrations=plan.source,
                    expected_profile=plan.declaration.catalog_profile,
                ) as snapshot:
                    if snapshot.fingerprint() != fingerprint:
                        raise CoreStorageUnavailable(
                            "SQL Server workspace differs from its original backup."
                        )
                run_forward_migrations(
                    workspace_connection, require_custody=require_current, migrations=plan.target
                )
                with native_snapshot(
                    lease,
                    workspace_connection,
                    fingerprint.history,
                    recovery.source,
                    timeout=remaining(),
                    migrations=plan.target,
                    admission_migration_digest=plan.source_digest,
                ) as snapshot:
                    prepared = archive.export_core(
                        snapshot,
                        prepared_archive_path,
                        database=workspace,
                        operator_destination=owner._operator,
                    )
                    actual = prepared.fingerprint
                    if (actual.history, actual.event_id, actual.event_sequence) != (
                        fingerprint.history,
                        fingerprint.event_id,
                        fingerprint.event_sequence,
                    ):
                        raise CoreStorageUnavailable(
                            "SQL Server preparation changed canonical history."
                        )
            archive._restore(
                connection, workspace, empty, archive._logical(targets), targets, deadline
            )
            archive._command(
                connection, "USE " + archive.identifier(owner._operator.database), deadline=deadline
            )
            if archive._workspace(connection) != (workspace, targets):
                raise CoreStorageUnavailable("SQL Server recovery workspace reset differs.")
            lock.require_held()
            empty.remove()
            source.remove()
            return prepared


def read_prepared_recovery(owner, *, archive_path, archive_digest):
    """Read inert bounded facts, then verify the immutable prepared native archive."""
    import json
    import zipfile

    from branespace.data_layer.common.native_files import resources
    from branespace.data_layer.sqlserver.runtime import archive
    from branespace.kernel.domain.substrate.json_values import json_object_without_duplicate_keys
    from branespace.kernel.domain.substrate.storage import (
        CoreHistoryAdmission,
        CoreStorageFingerprint,
        CoreStoreIdentity,
    )

    try:
        with archive._archive(archive_path) as stream, zipfile.ZipFile(stream) as packed:
            if not 0 < packed.getinfo("metadata.json").file_size <= archive._MAX_METADATA:
                raise ValueError
            header = json.loads(
                packed.read("metadata.json"), object_pairs_hook=json_object_without_duplicate_keys
            )
            value = dict(header["fingerprint"])
            history = dict(value["history"])
            history["identity"] = CoreStoreIdentity(**history["identity"])
            value["history"] = CoreHistoryAdmission(**history)
            value["table_counts"] = tuple(tuple(pair) for pair in value["table_counts"])
            fingerprint = CoreStorageFingerprint(**value)
    except OSError, ValueError, TypeError, KeyError, zipfile.BadZipFile:
        raise CoreStorageUnavailable("Prepared SQL Server fingerprint is invalid.") from None
    expected = json.loads(
        resources.files("branespace.data_layer.sqlserver.database")
        .joinpath("fingerprint_profile.json")
        .read_text()
    )
    return archive.verify_core_archive(
        archive_path=archive_path,
        archive_digest=archive_digest,
        fingerprint=fingerprint,
        current_catalog=None,
        runtime_user=owner._runtime.user,
        expected_profile=expected,
    )
