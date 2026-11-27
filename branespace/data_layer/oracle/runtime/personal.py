"""Personal Oracle bootstrap and maintenance under the host's independent custody."""

from contextlib import contextmanager

from branespace.data_layer.oracle.database.catalog import require_catalog
from branespace.data_layer.oracle.database.connection import open_connection
from branespace.data_layer.oracle.database.migrations import (
    forward_recovery_catalog,
    load_migrations,
    require_migration_history,
)
from branespace.data_layer.oracle.database.schema import _initialization_lock
from branespace.data_layer.oracle.database.statements import row
from branespace.data_layer.oracle.runtime.history import (
    _require_history_admission,
    inspect_current_history,
)
from branespace.data_layer.oracle.runtime.identity import inspect_core_identity
from branespace.data_layer.oracle.runtime.privileges import (
    grant_runtime_access,
    require_maintenance_privileges,
    require_runtime_privileges,
)
from branespace.data_layer.oracle.runtime.provider import OracleCoreStorageBootstrap
from branespace.data_layer.oracle.runtime.provider_selection import (
    _maintain_selection,
    require_selected_revision,
    require_session_admission,
)
from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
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
        "SELECT 1 FROM all_tables WHERE owner=SYS_CONTEXT('USERENV','CURRENT_SCHEMA') "
        "AND table_name='MANAGED_NAMESPACE_HISTORY'",
    )
    if (
        present is not None
        and row(connection, "SELECT 1 FROM managed_namespace_history FETCH FIRST 1 ROW ONLY")
        is not None
    ):
        raise CoreStorageUnavailable(
            "Managed Core requires its explicit namespace drain and barrier."
        )


class OraclePersonalCoreStorageBootstrap:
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
        applied = OracleCoreStorageBootstrap(self._operator).initialize(identity)
        with (
            open_connection(self._operator) as connection,
            _initialization_lock(connection, self._operator.namespace),
        ):
            _require_personal_namespace(connection)
            if (
                inspect_core_identity(
                    connection, OracleUnitOfWork(connection), expected_store_id=identity.store_id
                )
                != identity
            ):
                raise CoreStorageUnavailable("Oracle initialization identity differs.")
            grant_runtime_access(connection, self._runtime)
        return applied

    def require_ready(self, identity):
        OracleCoreStorageBootstrap(self._runtime).require_ready(identity)
        with open_connection(self._runtime) as connection:
            transactions = OracleUnitOfWork(connection, readonly=True)
            with transactions.read_snapshot():
                _require_personal_namespace(connection)
                require_runtime_privileges(connection, self._runtime)

    def require_revision(self, revision):
        with open_connection(self._runtime) as connection:
            transactions = OracleUnitOfWork(connection, readonly=True)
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
            transactions = OracleUnitOfWork(connection, readonly=True)
            with transactions.read_snapshot():
                _require_personal_namespace(connection)
                self._require_history(connection, transactions, identity)
                if (
                    inspect_core_identity(
                        connection, transactions, expected_store_id=identity.store_id
                    )
                    != identity
                ):
                    raise CoreStorageUnavailable("Oracle maintenance identity differs.")
                require_migration_history(connection, complete=False)

    def inspect_maintenance(self, before, after) -> CoreStorageMaintenanceScope:
        require_maintenance_transition(before, after)
        with open_connection(self._operator, maintenance=True) as connection:
            transactions = OracleUnitOfWork(connection, readonly=True)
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
        from branespace.data_layer.oracle.models.embedding_space_setup import (
            upgrade_message_spaces,
        )

        with (
            fence_local_storage_mutation(before.identity),
            open_connection(self._operator, maintenance=True) as connection,
            _initialization_lock(connection, self._operator.namespace) as lease,
        ):
            _require_personal_namespace(connection)
            self._require_history(connection, OracleUnitOfWork(connection), before.identity)
            require_maintenance_privileges(connection, self._runtime)
            applied = _maintain_selection(
                connection,
                before=before,
                after=after,
                migration_digest=migration_digest,
                require_custody=lease.require_held,
                upgrade_message_spaces=lambda: upgrade_message_spaces(
                    connection, self._runtime.user, lease.require_held
                ),
            )
            grant_runtime_access(connection, self._runtime)
            return applied


def backup_for_update(operator, runtime, revision, scope, *, expected_history=None):
    """Capture the original schema through the candidate's trusted native backup port."""
    if type(scope) is not CoreStorageMaintenanceScope or scope.after != revision:
        raise CoreStorageUnavailable("Update backup differs from its candidate revision.")
    scope.require_compatible_forward()
    if not scope.database_backup_required:
        raise CoreStorageUnavailable("Update backup requires pending reviewed schema work.")
    bootstrap = OraclePersonalCoreStorageBootstrap(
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
    with open_connection(operator, maintenance=True) as connection:
        transactions = OracleUnitOfWork(connection, readonly=True)
        with transactions.read_snapshot():
            require_selected_revision(
                connection, scope.before, transactions=transactions, migrations=catalog.source
            )
            require_catalog(
                connection,
                transactions=transactions,
                migrations=catalog.source,
                expected_profile=catalog.declaration.catalog_profile,
            )
    with recovery_workspace(operator, runtime):
        pass
    return OraclePersonalCoreBackup(operator, runtime, scope.before, recovery_catalog=catalog)


class OraclePersonalCoreBackup:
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
            from branespace.data_layer.oracle.runtime.history import OracleHistoryStore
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
                transactions = OracleUnitOfWork(connection)
                with transactions.transaction(defer_unstarted=True) as scope:
                    require_selected_revision(
                        connection,
                        self._revision,
                        transactions=transactions,
                        migrations=self._migrations,
                    )
                    require_maintenance_privileges(connection, self._runtime)
                    return OracleHistoryStore(connection, transactions).enroll_anchor(
                        enrollment, scope=scope
                    )

    def capture(self, *, expected_history, native_tool_directory, archive_path, boundary=None):
        return self._capture(expected_history, native_tool_directory, archive_path, boundary)

    @contextmanager
    def _capture(self, expected_history, native_tool_directory, archive_path, boundary):
        from branespace.data_layer.oracle.runtime.archive import export_core
        from branespace.data_layer.oracle.runtime.history import OracleHistoryReader
        from branespace.data_layer.oracle.runtime.objects import capture_object_roster
        from branespace.data_layer.oracle.runtime.retained import capture_retained_tail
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
            transactions = OracleUnitOfWork(control)
            # The ordinary writer gate permits coherent native readers on other
            # connections. It remains held until every host archive domain is done.
            with transactions.transaction(defer_unstarted=True) as scope:
                require_selected_revision(
                    control, self._revision, transactions=transactions, migrations=self._migrations
                )
                require_maintenance_privileges(control, self._runtime)
                OracleHistoryReader(control, transactions).require_current(expected_history)
                with open_connection(self._operator, maintenance=True) as connection:
                    lease = _PersonalCaptureLease(
                        self, connection, expected_history, ddl_lock, transactions, scope
                    )
                    try:
                        with lease.snapshot() as snapshot:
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
        from branespace.data_layer.oracle.database.snapshot import native_snapshot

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


def recovery_namespace(namespace):
    """An exact DBA-provisioned account; never CREATE USER or ANY-object authority."""
    from hashlib import sha256

    return "BR_RECOVERY_" + sha256(namespace.encode("ascii")).hexdigest()[:18].upper()


def _workspace_identity(connection, operator, runtime):
    from branespace.data_layer.oracle.database.statements import rows
    from branespace.data_layer.oracle.runtime.archive import _require_directory

    name = recovery_namespace(operator.namespace)
    actual = row(
        connection,
        "SELECT SYS_CONTEXT('USERENV','SESSION_USER') AS principal, "
        "SYS_CONTEXT('USERENV','PROXY_USER') AS proxy, "
        "SYS_CONTEXT('USERENV','AUTHENTICATED_IDENTITY') AS authenticated, "
        "SYS_CONTEXT('USERENV','AUTHENTICATION_METHOD') AS authentication, "
        "SYS_CONTEXT('USERENV','CURRENT_SCHEMA') AS namespace, "
        "SYS_CONTEXT('USERENV','DB_UNIQUE_NAME') AS database_name, "
        "SYS_CONTEXT('USERENV','CON_NAME') AS container_name FROM dual",
    )
    # The DBA provisions NO AUTHENTICATION / WITH NO ROLES. Ordinary
    # accounts cannot inspect DBA_USERS or PROXY_USERS. Verify the actual
    # authenticated proxy session, its active authority and its own grants;
    # do not request database-wide catalog access to audit the DBA.
    account = row(connection, "SELECT user_id FROM user_users")
    privileges = {
        item["privilege"] for item in rows(connection, "SELECT privilege FROM session_privs")
    }
    if (
        name in {operator.namespace, runtime.user}
        or (actual["principal"], actual["proxy"], actual["namespace"])
        != (name, operator.user, name)
        or actual["authenticated"] != operator.user
        or actual["authentication"] != "PASSWORD_PROXY"
        or rows(connection, "SELECT role FROM session_roles")
        or privileges
        != {
            "CREATE SESSION",
            "CREATE TABLE",
            "CREATE VIEW",
            "CREATE TRIGGER",
            "CREATE SEQUENCE",
            "CREATE PROCEDURE",
        }
    ):
        raise CoreStorageUnavailable("Oracle recovery requires its exact limited proxy workspace.")
    if (
        row(
            connection,
            "SELECT 1 FROM user_tab_privs_recd WHERE owner='SYS' "
            "AND table_name='DBMS_CRYPTO' AND privilege='EXECUTE'",
        )
        is None
    ):
        raise CoreStorageUnavailable("Oracle recovery workspace hash authority is unavailable.")
    grants = rows(connection, "SELECT table_name,grantee,privilege,type FROM user_tab_privs_made")
    if any(
        item
        != {
            "table_name": name,
            "grantee": "PUBLIC",
            "privilege": "INHERIT PRIVILEGES",
            "type": "USER",
        }
        for item in grants
    ):
        raise CoreStorageUnavailable("Oracle recovery workspace grants expose its objects.")
    from dataclasses import replace

    destination = replace(operator, user=name, namespace=name, proxy_user=operator.user)
    _require_directory(connection, destination, runtime)
    return {**actual, **account}


@contextmanager
def recovery_workspace(operator, runtime, *, record_path=None, deadline=None):
    """A preprovisioned empty schema; failure preserves every partial native object."""
    import json
    import os
    import time
    from dataclasses import replace

    from branespace.data_layer.common.native_files.archive import private_archive
    from branespace.data_layer.oracle.database.statements import rows
    from branespace.data_layer.oracle.runtime.archive import _native_connection

    name = recovery_namespace(operator.namespace)
    destination = replace(operator, user=name, namespace=name, proxy_user=operator.user)
    with (
        _native_connection(destination, namespace_required=False) as connection,
        _initialization_lock(connection, name) as lock,
    ):
        identity = _workspace_identity(connection, operator, runtime)
        if rows(connection, "SELECT object_name FROM user_objects FETCH FIRST 1 ROW ONLY"):
            raise CoreStorageUnavailable(
                "Oracle recovery workspace is not empty; inspect retained state."
            )

        def require_current():
            lock.require_held()
            actual = row(
                connection,
                "SELECT USER AS principal,SYS_CONTEXT('USERENV','PROXY_USER') AS proxy FROM dual",
            )
            if (deadline is not None and time.monotonic() >= deadline) or actual != {
                "principal": name,
                "proxy": operator.user,
            }:
                raise CoreStorageUnavailable("Oracle recovery workspace custody changed.")

        if record_path is not None:
            with private_archive(record_path, create=True) as record:
                record.write(
                    json.dumps({"source": operator.namespace, **identity}, sort_keys=True).encode()
                )
                os.fsync(record.fileno())
        yield destination, connection, require_current
        require_current()
        if _workspace_identity(connection, operator, runtime) != identity:
            raise CoreStorageUnavailable("Oracle recovery workspace authorization changed.")


def clear_recovery_workspace(connection, catalog, require_current):
    """Remove only successfully verified workspace objects; never on failure."""
    from branespace.data_layer.oracle.database.catalog import identifier
    from branespace.data_layer.oracle.database.statements import execute, rows
    from branespace.data_layer.oracle.runtime.archive import drop_fact_routines

    for view in catalog["views"]:
        require_current()
        execute(connection, "DROP VIEW " + identifier(view["view_name"]))
    for constraint in catalog["constraints"]:
        if constraint["constraint_type"] == "R":
            require_current()
            # Generated names are normalized in the fingerprint. Read back this
            # owned table's real constraints instead of turning metadata into SQL.
            for item in rows(
                connection,
                "SELECT constraint_name FROM user_constraints WHERE table_name=:1 AND constraint_type='R'",
                (constraint["table_name"],),
            ):
                execute(
                    connection,
                    "ALTER TABLE "
                    + identifier(constraint["table_name"])
                    + " DROP CONSTRAINT "
                    + identifier(item["constraint_name"]),
                )
    for table in catalog["tables"]:
        require_current()
        execute(connection, "DROP TABLE " + identifier(table["table_name"]) + " PURGE")
    drop_fact_routines(connection, catalog, require_current)
    if rows(connection, "SELECT object_name FROM user_objects FETCH FIRST 1 ROW ONLY"):
        raise CoreStorageUnavailable("Oracle recovery workspace cleanup is incomplete.")


def prepare_recovery_archive(
    owner, *, archive_path, archive_digest, fingerprint, recovery, prepared_archive_path
):
    import time
    from types import SimpleNamespace

    from branespace.data_layer.oracle.database.migrations import (
        forward_recovery_catalog,
        require_readable_schema_after_ddl,
        run_forward_migrations,
    )
    from branespace.data_layer.oracle.database.snapshot import native_snapshot
    from branespace.data_layer.oracle.runtime.archive import (
        _job,
        _Pump,
        _verified_archive,
        export_core,
        restore_identity_counters,
    )

    plan = forward_recovery_catalog(recovery.source_migration_digest)
    deadline = time.monotonic() + 300
    with (
        open_connection(owner._operator, maintenance=True) as control,
        _initialization_lock(control, owner._operator.namespace) as lock,
    ):
        transactions = OracleUnitOfWork(control)
        with transactions.transaction(defer_unstarted=True):
            current = inspect_current_history(control, transactions)
            owner._selection(control, current, transactions)
            require_maintenance_privileges(control, owner._runtime)
        with (
            _verified_archive(
                control,
                archive_path=archive_path,
                expected_archive_digest=archive_digest,
                expected_fingerprint=fingerprint,
                catalog=None,
                runtime_user=owner._runtime.user,
                deadline=deadline,
                expected_profile=plan.declaration.catalog_profile,
                migrations=plan.source,
            ) as (_, archive, metadata),
            recovery_workspace(
                owner._operator,
                owner._runtime,
                record_path=prepared_archive_path.with_name(
                    prepared_archive_path.name + ".workspace.json"
                ),
                deadline=deadline,
            ) as (destination, connection, require_workspace),
        ):

            def require_current():
                lock.require_held()
                require_workspace()

            def remaining():
                require_current()
                return max(1, min(300, int(deadline - time.monotonic())))

            pump = _Pump(
                connection,
                destination.backup_directory,
                destination.namespace,
                require_current,
                deadline,
            )
            name = _job(fingerprint, "P")
            filename = name.lower() + ".dmp"
            with archive.open("core.dmp", "r") as native:
                pump.upload(filename, native, (metadata["native_digest"], metadata["native_size"]))
            pump.run(
                "IMPORT",
                name,
                filename,
                source_schema=owner._operator.namespace,
                exclude_grants=True,
            )
            pump.remove(filename)
            _workspace_identity(connection, owner._operator, owner._runtime)
            restore_identity_counters(connection, metadata, require_current)
            require_readable_schema_after_ddl(
                connection,
                require_custody=require_current,
                tables=tuple(item["table_name"] for item in metadata["catalog"]["tables"]),
            )
            lease = SimpleNamespace(
                _namespace=SimpleNamespace(_operator=destination, _runtime=owner._runtime),
                _require_open=require_current,
            )
            with native_snapshot(
                lease,
                connection,
                fingerprint.history,
                recovery.source,
                timeout=remaining(),
                migrations=plan.source,
                expected_profile=plan.declaration.catalog_profile,
                captured_grants=metadata["catalog"],
            ) as snapshot:
                if snapshot.fingerprint() != fingerprint:
                    raise CoreStorageUnavailable(
                        "Oracle workspace differs from the original backup."
                    )
            run_forward_migrations(
                connection, require_custody=require_current, migrations=plan.target
            )
            with native_snapshot(
                lease,
                connection,
                fingerprint.history,
                recovery.source,
                timeout=remaining(),
                migrations=plan.target,
                admission_migration_digest=plan.source_digest,
                captured_grants=metadata["catalog"],
            ) as snapshot:
                prepared = export_core(snapshot, prepared_archive_path)
                catalog = snapshot.catalog()
                if (
                    prepared.fingerprint.history,
                    prepared.fingerprint.event_id,
                    prepared.fingerprint.event_sequence,
                ) != (fingerprint.history, fingerprint.event_id, fingerprint.event_sequence):
                    raise CoreStorageUnavailable(
                        "Oracle recovery preparation changed canonical history."
                    )
            clear_recovery_workspace(connection, catalog, require_current)
            return prepared


def read_prepared_recovery(owner, *, archive_path, archive_digest):
    """Bounded inert header read followed by complete independent archive verification."""
    import json
    import zipfile

    from branespace.data_layer.common.native_files import resources
    from branespace.data_layer.common.native_files.archive import private_archive
    from branespace.data_layer.oracle.runtime.archive import _MAX_METADATA, verify_core_archive
    from branespace.kernel.domain.substrate.json_values import json_object_without_duplicate_keys
    from branespace.kernel.domain.substrate.storage import (
        CoreHistoryAdmission,
        CoreStorageFingerprint,
        CoreStoreIdentity,
    )

    try:
        with private_archive(archive_path) as stream, zipfile.ZipFile(stream) as archive:
            if not 0 < archive.getinfo("manifest.json").file_size <= _MAX_METADATA:
                raise ValueError
            metadata = json.loads(
                archive.read("manifest.json"), object_pairs_hook=json_object_without_duplicate_keys
            )
            value = dict(metadata["fingerprint"])
            history = dict(value["history"])
            history["identity"] = CoreStoreIdentity(**history["identity"])
            value["history"] = CoreHistoryAdmission(**history)
            value["table_counts"] = tuple(tuple(pair) for pair in value["table_counts"])
            fingerprint = CoreStorageFingerprint(**value)
    except OSError, ValueError, TypeError, KeyError, zipfile.BadZipFile:
        raise CoreStorageUnavailable("Prepared Oracle fingerprint is invalid.") from None
    expected = json.loads(
        resources.files("branespace.data_layer.oracle.database")
        .joinpath("fingerprint_profile.json")
        .read_text()
    )
    with open_connection(owner._operator, namespace_required=False) as connection:
        return verify_core_archive(
            connection,
            archive_path=archive_path,
            archive_digest=archive_digest,
            fingerprint=fingerprint,
            catalog=None,
            runtime_user=owner._runtime.user,
            expected_profile=expected,
            namespace=recovery_namespace(owner._operator.namespace),
        )


def restore_recovery_grants(connection, catalog, runtime, require_current):
    """Restore exact captured grants only after prepared data reaches its real owner."""
    from branespace.data_layer.oracle.database.catalog import (
        identifier,
        validate_native_manifest,
    )
    from branespace.data_layer.oracle.database.statements import execute
    from branespace.data_layer.oracle.extensions.record_recovery import (
        manifest_objects,
        validate_manifest,
    )

    vectors = validate_native_manifest(catalog.get("native_vectors", []), runtime_user=runtime.user)
    records = validate_manifest(catalog.get("record_fields", []), runtime_user=runtime.user)
    for obj in vectors:
        if obj["present"] and obj["granted"]:
            require_current()
            execute(
                connection,
                (
                    "GRANT SELECT,INSERT ON "
                    if obj["family"] == "message-space"
                    else "GRANT SELECT,INSERT,DELETE ON "
                )
                + identifier(obj["table"])
                + " TO "
                + identifier(runtime.user),
            )
    for obj, principal, granted in manifest_objects(records):
        if obj.kind == "table" and granted:
            require_current()
            execute(
                connection,
                "GRANT SELECT,INSERT ON " + identifier(obj.name) + " TO " + identifier(principal),
            )
    grant_runtime_access(connection, runtime)
