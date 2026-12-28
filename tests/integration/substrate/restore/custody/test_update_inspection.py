"""Exact update inspection through the candidate and native selected-store ports."""

import hashlib
import importlib
import json
import os
import unittest
from contextlib import closing
from dataclasses import replace
from uuid import uuid4

from branespace.bootstrap.storage.files import read_bindings
from branespace.bootstrap.storage.maintenance import read_maintenance
from branespace.data_layer.sqlite.database.manager import connect_readonly_database, database_path
from branespace.kernel.domain.substrate.storage import (
    CoreStorageRevision,
    CoreStorageUnavailable,
    CoreStoreIdentity,
)
from branespace.plugin_api.infrastructure.maintenance_v1 import (
    CoreStorageMaintenanceScope,
    CoreStorageMigration,
)
from tests.integration.substrate.runtime import test_core_storage_maintenance as maintenance

PRELUDE = """
import json, sys
from dataclasses import replace
from pathlib import Path
from branespace.app.runtime.custody.storage import inspect_selected_core_update
from branespace.app.runtime.storage.selection import _binding_descriptor
from branespace.bootstrap.storage.files import read_bindings
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
home = Path(sys.argv[1]).resolve()
before = read_bindings(home)[1]
after = replace(before, artifact_digest=_binding_descriptor(before, home).artifact_digest,
                selection_revision=before.selection_revision + 1)
"""


class SQLiteUpdateInspectionTests(unittest.TestCase):
    @unittest.skipUnless(
        os.name == "posix" and os.geteuid() != 0, "requires non-root file permissions"
    )
    def test_inspection_rejects_unwritable_store_before_any_intent(self):
        self.upgrade(migration=False)
        initial = self.state()
        path = database_path(self.home)
        mode = path.stat().st_mode & 0o777
        self.addCleanup(path.chmod, mode)
        path.chmod(0o400)
        result = self.python(
            PRELUDE + "inspect_selected_core_update(home, before=before, after=after)\n", expected=1
        )
        self.assertIn("maintenance write access", result.stderr)
        self.assertEqual(self.state(), initial)
        self.assertIsNone(read_maintenance(self.home))

    setUp = maintenance.CoreStorageMaintenanceTests.setUp
    cli = maintenance.CoreStorageMaintenanceTests.cli
    python = maintenance.CoreStorageMaintenanceTests.python
    upgrade = maintenance.CoreStorageMaintenanceTests.upgrade

    def state(self):
        with closing(connect_readonly_database(database_path(self.home))) as connection:
            return (
                hashlib.sha256(database_path(self.home).read_bytes()).hexdigest(),
                read_bindings(self.home),
                connection.execute("SELECT COUNT(*) FROM events").fetchone()[0],
            )

    def test_candidate_inspects_forward_scope_without_mutating_live_store(self):
        self.upgrade()
        before = self.state()
        result = self.python(
            PRELUDE
            + """
from branespace.bootstrap.storage.runtime import personal_storage_runtime
with personal_storage_runtime(home, require_existing=True):
    result = inspect_selected_core_update(home, before=before, after=after)
print(json.dumps({"pending": [(m.version, m.name) for m in result.storage.pending],
                  "intent_matches": result.intent.before == before and result.intent.after == after,
                  "manifest_matches": result.intent.migration_digest == result.storage.migration_digest}))
"""
        )
        self.assertEqual(
            json.loads(result.stdout),
            {
                "pending": [["9999", "maintenance_probe"]],
                "intent_matches": True,
                "manifest_matches": True,
            },
        )
        self.assertEqual(self.state(), before)
        self.assertIsNone(read_maintenance(self.home))

    def approve_probe(self):
        script = (
            self.source
            / "branespace/data_layer/sqlite/migrations/substrate/9999_maintenance_probe.sql"
        )
        declarations = self.source / "branespace/data_layer/sqlite/runtime/provider_selection.py"
        checksum = hashlib.sha256(script.read_bytes()).hexdigest()
        declarations.write_text(
            declarations.read_text()
            + "\nAPPROVED_NORMAL_UPDATE_MIGRATIONS = (CoreStorageMigration('9999', 'maintenance_probe', "
            + repr(checksum)
            + "),)\n"
        )

    def test_reviewed_forward_change_requires_backup_before_explicit_maintenance(self):
        self.upgrade()
        self.approve_probe()
        initial = self.state()
        self.python(
            PRELUDE
            + """
scope = inspect_selected_core_update(home, before=before, after=after).storage
scope.require_compatible_forward()
assert len(scope.pending) == 1 and scope.unreviewed_forward_migrations == ()
assert scope.database_backup_required is True
"""
        )
        self.assertEqual(self.state(), initial)
        self.assertIsNone(read_maintenance(self.home))
        # This explicit operator CLI is intentionally distinct from normal update.
        self.cli("storage-maintain")
        current = read_bindings(self.home)[1]
        self.assertEqual(current.identity, self.before.identity)
        self.assertEqual(current.selection_revision, 2)
        with closing(connect_readonly_database(database_path(self.home))) as connection:
            self.assertIsNotNone(
                connection.execute(
                    "SELECT name FROM sqlite_master WHERE name='maintenance_probe'"
                ).fetchone()
            )

    def test_undeclared_forward_change_requires_review_before_any_intent(self):
        self.upgrade()
        initial = self.state()
        self.python(
            PRELUDE
            + """
scope = inspect_selected_core_update(home, before=before, after=after).storage
assert scope.unreviewed_forward_migrations == scope.pending
assert scope.database_backup_required is True
try:
    scope.require_compatible_forward()
except CoreStorageUnavailable:
    pass
else:
    raise AssertionError('Undeclared migration became normal-update eligible')
"""
        )
        self.assertEqual(self.state(), initial)
        self.assertIsNone(read_maintenance(self.home))

    def test_changed_pending_sql_does_not_reuse_its_previous_review(self):
        self.upgrade()
        self.approve_probe()
        script = (
            self.source
            / "branespace/data_layer/sqlite/migrations/substrate/9999_maintenance_probe.sql"
        )
        script.write_text(script.read_text() + "\nDROP TABLE settings;\n")
        initial = self.state()
        result = self.python(
            PRELUDE
            + """
inspect_selected_core_update(home, before=before, after=after)
""",
            expected=1,
        )
        self.assertIn("forward-migration review differs", result.stderr)
        self.assertEqual(self.state(), initial)
        self.assertIsNone(read_maintenance(self.home))

    def test_code_only_candidate_has_no_schema_work(self):
        self.upgrade(migration=False)
        before = self.state()
        self.python(
            PRELUDE
            + """
scope = inspect_selected_core_update(home, before=before, after=after).storage
assert scope.pending == () and scope.applied_count == len(scope.migrations)
assert scope.database_backup_required is False
scope.require_compatible_forward()
"""
        )
        self.assertEqual(self.state(), before)

    def test_native_code_only_admission_preserves_store_and_reconciles_without_replay(self):
        self.upgrade(migration=False)
        self.python(
            PRELUDE
            + """
from branespace.app.runtime.custody.storage import admit_selected_core_update
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.bootstrap.storage.runtime import personal_storage_runtime, borrow_native_storage_maintenance
from unittest.mock import patch
expected = inspect_selected_core_update(home, before=before, after=after)
with personal_storage_runtime(home, require_existing=True) as owner:
    directory, descriptor = owner.duplicate_native_update_handles()
with borrow_native_storage_maintenance(home, directory=directory, descriptor=descriptor) as custody:
    result = admit_selected_core_update(home, custody=custody, expected=expected)
    assert result.applied_count == 0
    assert select_core_storage(home).binding == after
    with patch('branespace.app.runtime.custody.storage.maintain_selected_core_under_maintenance') as again:
        observed = admit_selected_core_update(home, custody=custody, expected=expected)
        assert observed == result
        again.assert_not_called()
import os
os.close(descriptor)
os.close(directory)
assert read_bindings(home)[1] == after
"""
        )
        self.assertEqual(read_bindings(self.home)[1].identity, self.before.identity)
        self.assertEqual(read_bindings(self.home)[1].selection_revision, 2)
        self.cli("init")

    def test_schema_update_cannot_skip_its_backup_prerequisite(self):
        self.upgrade()
        self.approve_probe()
        initial = self.state()
        result = self.python(
            PRELUDE
            + """
from branespace.app.runtime.custody.storage import admit_selected_core_update
from branespace.bootstrap.storage.runtime import personal_storage_maintenance
expected = inspect_selected_core_update(home, before=before, after=after)
with personal_storage_maintenance(home, require_existing=True) as custody:
    admit_selected_core_update(home, custody=custody, expected=expected)
""",
            expected=1,
        )
        self.assertIn("backup/recovery route", result.stderr)
        self.assertEqual(self.state(), initial)
        self.assertIsNone(read_maintenance(self.home))

    def test_admission_revalidates_candidate_and_requires_live_exclusive_custody(self):
        self.upgrade(migration=False)
        initial = self.state()
        self.python(
            PRELUDE
            + """
from branespace.app.runtime.custody.storage import admit_selected_core_update
from branespace.bootstrap.storage.runtime import personal_storage_maintenance
from unittest.mock import patch
expected = inspect_selected_core_update(home, before=before, after=after)
with personal_storage_maintenance(home, require_existing=True) as custody:
    pass
with patch('branespace.app.runtime.custody.storage._selected_provider') as provider:
    try:
        admit_selected_core_update(home, custody=custody, expected=expected)
    except CoreStorageUnavailable:
        pass
    else:
        raise AssertionError('Expired maintenance custody admitted')
    provider.assert_not_called()
path = Path('branespace/__init__.py')
path.write_text(path.read_text() + '\\n# Changed after inspection.\\n')
with personal_storage_maintenance(home, require_existing=True) as custody:
    try:
        admit_selected_core_update(home, custody=custody, expected=expected)
    except CoreStorageUnavailable:
        pass
    else:
        raise AssertionError('Changed candidate admitted')
"""
        )
        self.assertEqual(self.state(), initial)
        self.assertIsNone(read_maintenance(self.home))

    def test_unpublished_admission_requires_recovery_without_maintenance_replay(self):
        self.upgrade(migration=False)
        self.python(
            PRELUDE
            + """
from branespace.app.runtime.custody.storage import admit_selected_core_update
from branespace.bootstrap.storage.runtime import personal_storage_maintenance
from unittest.mock import patch
expected = inspect_selected_core_update(home, before=before, after=after)
with personal_storage_maintenance(home, require_existing=True) as custody:
    with patch('branespace.app.runtime.storage.maintenance.publish_maintained_binding',
               side_effect=OSError('lost acknowledgement')):
        try:
            admit_selected_core_update(home, custody=custody, expected=expected)
        except OSError:
            pass
        else:
            raise AssertionError('Unpublished admission reported success')
    with patch('branespace.app.runtime.custody.storage.maintain_selected_core_under_maintenance') as replay:
        try:
            admit_selected_core_update(home, custody=custody, expected=expected)
        except CoreStorageUnavailable:
            pass
        else:
            raise AssertionError('Unsettled admission accepted')
        replay.assert_not_called()
assert read_bindings(home)[1] == before
"""
        )
        self.assertIsNotNone(read_maintenance(self.home))
        self.cli("storage-maintain")  # Separate explicit recovery settles the exact intent.
        self.assertEqual(read_bindings(self.home)[1].selection_revision, 2)

    def test_candidate_cannot_retarget_or_substitute_a_reviewed_artifact(self):
        self.upgrade()
        self.python(
            PRELUDE
            + """
for candidate in (replace(after, destination="data/other.db"),
                  replace(after, artifact_digest="f" * 64),
                  replace(after, selection_revision=after.selection_revision + 1)):
    try:
        inspect_selected_core_update(home, before=before, after=candidate)
    except CoreStorageUnavailable:
        pass
    else:
        raise AssertionError("Unreviewed candidate was admitted")
"""
        )

    def test_exclusive_maintenance_refuses_inspection_before_provider_access(self):
        self.upgrade()
        self.python(
            PRELUDE
            + """
from unittest.mock import patch
from branespace.bootstrap.storage.runtime import personal_storage_maintenance
with personal_storage_maintenance(home, require_existing=True), patch(
    'branespace.app.runtime.custody.storage._selected_provider'
) as provider:
    try:
        inspect_selected_core_update(home, before=before, after=after)
    except CoreStorageUnavailable:
        pass
    else:
        raise AssertionError("Exclusive maintenance was bypassed")
    provider.assert_not_called()
"""
        )

    def test_unsettled_intent_and_stale_selection_are_not_replayed(self):
        self.upgrade()
        self.python(
            PRELUDE
            + """
from branespace.bootstrap.storage.maintenance import CoreStorageMaintenance, stage_maintenance
from branespace.data_layer.sqlite.runtime.provider_selection import migration_manifest_digest
stage_maintenance(home, CoreStorageMaintenance(before, after, migration_manifest_digest()))
try:
    inspect_selected_core_update(home, before=before, after=after)
except CoreStorageUnavailable:
    pass
else:
    raise AssertionError("Unsettled maintenance was inspected as a new update")
"""
        )
        self.cli("storage-maintain")
        self.python(
            PRELUDE
            + """
old = replace(before, artifact_digest=before.initial_artifact_digest, selection_revision=1)
try:
    inspect_selected_core_update(home, before=old, after=before)
except CoreStorageUnavailable:
    pass
else:
    raise AssertionError("Stale update was accepted")
"""
        )

    def test_rewritten_applied_migration_is_rejected_without_writes(self):
        self.upgrade()
        scripts = self.source / "branespace/data_layer/sqlite/migrations"
        applied = next(scripts.rglob("0001_*.sql"))
        applied.write_text(applied.read_text() + "\n-- Rewritten applied bytes.\n")
        before = self.state()
        result = self.python(
            PRELUDE
            + """
inspect_selected_core_update(home, before=before, after=after)
""",
            expected=1,
        )
        self.assertIn("checksum mismatch", result.stderr)
        self.assertEqual(self.state(), before)

    def test_scope_or_artifact_drift_during_provider_inspection_is_rejected(self):
        self.upgrade()
        self.python(
            PRELUDE
            + """
from unittest.mock import patch
from branespace.app.runtime.storage.selection import _selected_provider
provider = _selected_provider(after, home)
services = provider.compose(home, after, None)
original = services.inspect_maintenance
def inspect(left, right):
    result = original(left, right)
    source = Path('branespace/__init__.py')
    source.write_text(source.read_text() + '\\n# Candidate changed during inspection.\\n')
    return result
changed = replace(services, inspect_maintenance=inspect)
with patch('branespace.app.runtime.custody.storage._selected_provider') as selected:
    selected.return_value.compose.return_value = changed
    try:
        inspect_selected_core_update(home, before=before, after=after)
    except CoreStorageUnavailable:
        pass
    else:
        raise AssertionError("Changed artifact was accepted")
"""
        )

    def test_missing_or_mismatched_adapter_scope_is_not_admitted(self):
        self.upgrade()
        self.python(
            PRELUDE
            + """
from unittest.mock import patch
from branespace.app.runtime.storage.selection import _selected_provider
provider = _selected_provider(after, home)
services = provider.compose(home, after, None)
actual = services.inspect_maintenance(before.admitted_revision, after.admitted_revision)
wrong = replace(actual, after=replace(actual.after, artifact_digest='e' * 64))
for inspect in (None, lambda *_: wrong, lambda *_: object()):
    changed = replace(services, inspect_maintenance=inspect)
    with patch('branespace.app.runtime.custody.storage._selected_provider') as selected:
        selected.return_value.compose.return_value = changed
        try:
            inspect_selected_core_update(home, before=before, after=after)
        except CoreStorageUnavailable:
            pass
        else:
            raise AssertionError('Invalid provider scope was accepted')
"""
        )

    @unittest.skipUnless(os.name == "posix", "POSIX root package-hook boundary")
    def test_root_inspection_rejected_before_private_home_access(self):
        self.upgrade()
        self.python(
            PRELUDE
            + """
from unittest.mock import patch
with patch('os.geteuid', return_value=0), patch(
    'branespace.app.runtime.custody.storage.personal_storage_runtime'
) as access:
    try:
        inspect_selected_core_update(home, before=before, after=after)
    except CoreStorageUnavailable:
        pass
    else:
        raise AssertionError("Root inspection accepted")
    access.assert_not_called()
"""
        )


class MaintenanceScopeContractTests(unittest.TestCase):
    def test_oracle_maintenance_checks_owner_schema_privileges_and_native_lock(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        from branespace.data_layer.oracle.runtime import privileges

        runtime = SimpleNamespace(namespace="OWNER", user="RUNTIME")
        identity = {"principal": "OWNER", "namespace": "OWNER"}
        required = {
            "CREATE SESSION",
            "CREATE TABLE",
            "CREATE TRIGGER",
            "CREATE SEQUENCE",
            "CREATE VIEW",
            "CREATE PROCEDURE",
        }
        for missing in (None, *sorted(required), "DBMS_LOCK", "DBMS_CRYPTO", "OWNER"):
            with (
                self.subTest(missing=missing),
                patch.object(
                    privileges,
                    "_identity",
                    return_value=identity
                    if missing != "OWNER"
                    else {**identity, "principal": "OTHER"},
                ),
                patch.object(
                    privileges,
                    "rows",
                    return_value=[{"privilege": value} for value in required if value != missing],
                ),
                patch.object(
                    privileges,
                    "row",
                    side_effect=lambda _, sql, absent=missing: (
                        None if f"table_name='{absent}'" in sql else {"1": 1}
                    ),
                ),
            ):
                if missing is None:
                    privileges.require_maintenance_privileges(object(), runtime)
                else:
                    with self.assertRaises(CoreStorageUnavailable):
                        privileges.require_maintenance_privileges(object(), runtime)

    def test_maintenance_connection_options_refuse_unowned_or_invalid_namespace_modes(self):
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError

        for engine in ("mysql", "oracle", "sqlserver"):
            module = importlib.import_module(
                "branespace.data_layer." + engine + ".database.connection"
            )
            for options in (
                {"maintenance": True, "namespace_required": False},
                {"maintenance": "yes"},
                {"namespace_required": "yes"},
            ):
                with (
                    self.subTest(engine=engine, options=options),
                    self.assertRaises(ConversationStorageError),
                    module.open_connection(None, **options),
                ):
                    self.fail("Invalid maintenance mode was accepted")

    def revisions(self):
        identity = CoreStoreIdentity(str(uuid4()), str(uuid4()), str(uuid4()), "1" * 64)
        before = CoreStorageRevision(identity, 1, "2" * 64, identity.bootstrap_digest)
        return before, replace(
            before, revision=2, artifact_digest="3" * 64, binding_digest="4" * 64
        )

    def test_forward_review_requires_complete_exact_identity_in_catalog_order(self):
        before, after = self.revisions()
        first = CoreStorageMigration("0001", "initial", "5" * 64)
        second = CoreStorageMigration("0002", "reviewed_addition", "6" * 64)
        third = CoreStorageMigration("0003", "another_addition", "7" * 64)
        scope = CoreStorageMaintenanceScope(before, after, (first, second, third), 1, (second,))
        self.assertEqual(scope.unreviewed_forward_migrations, (third,))
        with self.assertRaises(CoreStorageUnavailable):
            scope.require_compatible_forward()
        reviewed = replace(scope, approved_forward_migrations=(second, third))
        reviewed.require_compatible_forward()
        self.assertTrue(reviewed.database_backup_required)
        for declarations in (
            (third, second),
            (second, second),
            (replace(second, checksum="8" * 64),),
            (replace(second, name="different_identity"),),
            [second],
            (object(),),
        ):
            with self.subTest(declarations=declarations), self.assertRaises(CoreStorageUnavailable):
                replace(scope, approved_forward_migrations=declarations)
        retained = replace(scope, applied_count=3, approved_forward_migrations=(first, second))
        retained.require_compatible_forward()
        self.assertFalse(retained.database_backup_required)

    def test_all_five_catalogs_keep_native_migration_identity_and_manifest_digest(self):
        before, after = self.revisions()
        for engine in ("sqlite", "postgresql", "oracle", "mysql", "sqlserver"):
            with self.subTest(engine=engine):
                module = importlib.import_module(
                    "branespace.data_layer."
                    + engine
                    + ".database."
                    + ("manager" if engine == "sqlite" else "migrations")
                )
                migrations = module.load_migrations()
                scope = CoreStorageMaintenanceScope(
                    before,
                    after,
                    tuple(
                        CoreStorageMigration(item.version, item.name, item.checksum)
                        for item in migrations
                    ),
                    len(migrations),
                )
                if engine == "sqlite":
                    from branespace.data_layer.sqlite.runtime.provider_selection import (
                        migration_manifest_digest,
                    )

                    expected = migration_manifest_digest()
                else:
                    expected = module.manifest_digest()
                self.assertEqual(scope.migration_digest, expected)
                self.assertEqual(scope.pending, ())

    def test_unknown_or_malformed_scope_is_never_a_compatibility_claim(self):
        before, after = self.revisions()
        first = CoreStorageMigration("0001", "initial", "5" * 64)
        next_item = CoreStorageMigration("0002", "unclassified_forward_change", "6" * 64)
        scope = CoreStorageMaintenanceScope(before, after, (first, next_item), 1)
        self.assertEqual(scope.pending, (next_item,))
        for mutations in (
            {"applied_count": 0},
            {"applied_count": True},
            {"applied_count": 3},
            {"migrations": (first, first)},
            {"after": before},
            {"after": replace(after, identity=replace(after.identity, history_id=str(uuid4())))},
        ):
            with self.subTest(mutations=mutations), self.assertRaises(CoreStorageUnavailable):
                replace(scope, **mutations)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_TLS_ROOT"), "requires disposable TLS PostgreSQL"
)
class PostgreSQLUpdateInspectionTests(maintenance.tls.PostgreSQLTLSFixture, unittest.TestCase):
    def test_readable_but_unowned_schema_cannot_be_admitted_by_update(self):
        import secrets

        from psycopg import sql

        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.data_layer.postgresql.database.migrations import manifest_digest
        from branespace.data_layer.postgresql.runtime.personal import (
            PostgreSQLPersonalCoreStorageBootstrap,
        )

        runtime = replace(
            self.operator, user=self.role, password=lambda: self.env["BRANESPACE_BOOT_RUNTIME"]
        )
        bootstrap = PostgreSQLPersonalCoreStorageBootstrap(self.operator, runtime)
        identity = CoreStoreIdentity(str(uuid4()), str(uuid4()), str(uuid4()), "1" * 64)
        bootstrap.initialize(identity)
        before = CoreStorageRevision(identity, 1, "2" * 64, identity.bootstrap_digest)
        after = replace(before, revision=2, artifact_digest="3" * 64, binding_digest="4" * 64)
        reader, credential = self.role + "_probe", secrets.token_urlsafe(32)
        role = sql.Identifier(reader)
        with open_connection(self.operator) as connection:
            connection.execute(
                sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(role, sql.Literal(credential))
            )

        def cleanup():
            with open_connection(self.operator) as connection:
                connection.execute(sql.SQL("DROP OWNED BY {}").format(role))
                connection.execute(sql.SQL("DROP ROLE {}").format(role))

        self.addCleanup(cleanup)
        with open_connection(self.operator) as connection:
            connection.execute(
                sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(
                    sql.Identifier(self.namespace), role
                )
            )
            connection.execute(
                sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA {} TO {}").format(
                    sql.Identifier(self.namespace), role
                )
            )
            initial = connection.execute("SELECT COUNT(*) AS total FROM events").fetchone()
        reader_destination = replace(self.operator, user=reader, password=lambda: credential)
        denied = PostgreSQLPersonalCoreStorageBootstrap(reader_destination, runtime)
        for label, action in (
            ("inspection", lambda: denied.inspect_maintenance(before, after)),
            ("maintenance", lambda: denied.maintain(before, after, manifest_digest())),
        ):
            with (
                self.subTest(action=label),
                self.assertRaisesRegex(CoreStorageUnavailable, "effective ownership"),
            ):
                action()
        with open_connection(self.operator) as connection:
            self.assertEqual(
                connection.execute("SELECT COUNT(*) AS total FROM events").fetchone(), initial
            )
        bootstrap.require_revision(before)

    def test_native_history_forward_scope_and_admission_are_bound_to_exact_revision(self):
        from unittest.mock import patch

        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.data_layer.postgresql.database.migrations import (
            PostgreSQLMigration,
            load_migrations,
            manifest_digest,
        )
        from branespace.data_layer.postgresql.runtime.personal import (
            PostgreSQLPersonalCoreStorageBootstrap,
        )
        from branespace.data_layer.postgresql.transactions.unit_of_work import (
            postgresql_read_snapshot,
        )

        runtime = replace(
            self.operator, user=self.role, password=lambda: self.env["BRANESPACE_BOOT_RUNTIME"]
        )
        bootstrap = PostgreSQLPersonalCoreStorageBootstrap(self.operator, runtime)
        identity = CoreStoreIdentity(str(uuid4()), str(uuid4()), str(uuid4()), "1" * 64)
        bootstrap.initialize(identity)
        before = CoreStorageRevision(identity, 1, "2" * 64, identity.bootstrap_digest)
        after = replace(before, revision=2, artifact_digest="3" * 64, binding_digest="4" * 64)

        def snapshot():
            with (
                open_connection(self.operator, readonly=True) as connection,
                postgresql_read_snapshot(connection),
            ):
                return (
                    connection.execute("SELECT COUNT(*) AS total FROM events").fetchone()["total"],
                    connection.execute(
                        "SELECT COUNT(*) AS total FROM core_schema_migrations"
                    ).fetchone()["total"],
                )

        initial = snapshot()
        first = bootstrap.inspect_maintenance(before, after)
        self.assertEqual(first.pending, ())
        self.assertEqual(first.migration_digest, manifest_digest())
        pending = PostgreSQLMigration(
            "9999", "update_inspection_probe", "CREATE TABLE update_inspection_probe (value TEXT);"
        )
        with patch(
            "branespace.data_layer.postgresql.runtime.personal.load_migrations",
            return_value=load_migrations() + (pending,),
        ):
            scope = bootstrap.inspect_maintenance(before, after)
        self.assertEqual(
            scope.pending, (CoreStorageMigration(pending.version, pending.name, pending.checksum),)
        )
        self.assertEqual(snapshot(), initial)
        with open_connection(self.operator, readonly=True) as connection:
            self.assertIsNone(
                connection.execute(
                    "SELECT to_regclass('update_inspection_probe') AS table_name"
                ).fetchone()["table_name"]
            )
        bootstrap.maintain(before, after, manifest_digest())
        with self.assertRaises(CoreStorageUnavailable):
            bootstrap.inspect_maintenance(before, after)
        third = replace(after, revision=3, artifact_digest="5" * 64, binding_digest="6" * 64)
        self.assertEqual(bootstrap.inspect_maintenance(after, third).pending, ())


class _NativeReceiptInspection:
    def exercise_additive_update(self, engine, prefix, native):
        from contextlib import ExitStack
        from unittest.mock import patch

        def module(path):
            return importlib.import_module("branespace.data_layer." + engine + "." + path)

        connection, migrations = module("database.connection"), module("database.migrations")
        row = module("database.statements").row
        personal = module("runtime.personal")
        privileges, provider_selection = (
            module("runtime.privileges"),
            module("runtime.provider_selection"),
        )
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError

        bootstrap = getattr(personal, prefix + "PersonalCoreStorageBootstrap")(
            native.owner, native.runtime
        )
        before = CoreStorageRevision(native.identity, 1, "2" * 64, native.identity.bootstrap_digest)
        after = replace(before, revision=2, artifact_digest="3" * 64, binding_digest="4" * 64)
        name = "update_inspection_addition"
        pending = getattr(migrations, prefix + "Migration")(
            "9999.0001",
            "update/inspection_addition",
            "CREATE TABLE update_inspection_addition (value VARCHAR(64) NOT NULL);",
        )
        candidates = migrations.load_migrations() + (pending,)
        review = CoreStorageMigration(pending.version, pending.name, pending.checksum)
        required = connection._SUBSTRATE_TABLES | {name.upper() if engine == "oracle" else name}
        with ExitStack() as stack:
            stack.enter_context(patch.object(connection, "_SUBSTRATE_TABLES", required))
            stack.enter_context(patch.object(privileges, "_SUBSTRATE_TABLES", required))
            for module in (migrations, personal, provider_selection):
                stack.enter_context(
                    patch.object(module, "load_migrations", return_value=candidates)
                )
            stack.enter_context(
                patch.object(personal, "APPROVED_NORMAL_UPDATE_MIGRATIONS", (review,))
            )
            # Ordinary candidate runtime admission still requires the complete schema.
            with (
                self.assertRaises(ConversationStorageError),
                connection.open_connection(native.runtime),
            ):
                pass
            scope = bootstrap.inspect_maintenance(before, after)
            scope.require_compatible_forward()
            self.assertTrue(scope.database_backup_required)
            self.assertEqual(scope.pending, (review,))
            bootstrap.require_maintenance_target(native.identity)
            self.assertEqual(bootstrap.maintain(before, after, scope.migration_digest), 1)
            bootstrap.require_ready(native.identity)
            bootstrap.require_revision(after)
            with connection.open_connection(native.runtime) as admitted:
                self.assertEqual(
                    row(admitted, "SELECT COUNT(*) AS total FROM update_inspection_addition"),
                    {"total": 0},
                )
                self.assertEqual(
                    row(
                        admitted,
                        "SELECT COUNT(*) AS total FROM core_schema_migrations "
                        "WHERE version='9999.0001' AND outcome='applied'",
                    ),
                    {"total": 1},
                )

    def exercise_scope(self, engine, prefix, native):
        from unittest.mock import patch

        def module(path):
            return importlib.import_module("branespace.data_layer." + engine + "." + path)

        open_connection = module("database.connection").open_connection
        migrations = module("database.migrations")
        execute, row = module("database.statements").execute, module("database.statements").row
        unit_of_work = getattr(module("transactions.unit_of_work"), prefix + "UnitOfWork")
        bootstrap = getattr(module("runtime.personal"), prefix + "PersonalCoreStorageBootstrap")(
            native.owner, native.runtime
        )
        before = CoreStorageRevision(native.identity, 1, "2" * 64, native.identity.bootstrap_digest)
        after = replace(before, revision=2, artifact_digest="3" * 64, binding_digest="4" * 64)

        def snapshot():
            with (
                open_connection(native.owner) as connection,
                unit_of_work(connection, readonly=True).read_snapshot(),
            ):
                return (
                    row(connection, "SELECT COUNT(*) AS total FROM events")["total"],
                    row(connection, "SELECT COUNT(*) AS total FROM core_schema_migrations")[
                        "total"
                    ],
                )

        initial = snapshot()
        first = bootstrap.inspect_maintenance(before, after)
        self.assertEqual(first.pending, ())
        self.assertEqual(first.migration_digest, migrations.manifest_digest())
        pending = getattr(migrations, prefix + "Migration")(
            "9999.0001",
            "update/inspection_probe",
            "CREATE TABLE update_inspection_probe (value VARCHAR(10));",
        )
        candidates = migrations.load_migrations() + (pending,)
        loader = "branespace.data_layer." + engine + ".runtime.personal.load_migrations"
        with patch(loader, return_value=candidates):
            scope = bootstrap.inspect_maintenance(before, after)
        self.assertEqual(
            scope.pending, (CoreStorageMigration(pending.version, pending.name, pending.checksum),)
        )
        self.assertEqual(snapshot(), initial)
        bootstrap.maintain(before, after, migrations.manifest_digest())
        with self.assertRaises(CoreStorageUnavailable):
            bootstrap.inspect_maintenance(before, after)
        third = replace(after, revision=3, artifact_digest="5" * 64, binding_digest="6" * 64)
        self.assertEqual(bootstrap.inspect_maintenance(after, third).pending, ())
        values = {"version": pending.version, "name": pending.name, "checksum": pending.checksum}
        placeholders = {
            "mysql": "%s,%s,%s",
            "oracle": ":version,:name,:checksum",
            "sqlserver": "%(version)s,%(name)s,%(checksum)s",
        }[engine]
        with open_connection(native.owner) as connection:
            execute(
                connection,
                "INSERT INTO core_schema_migrations (version,name,checksum,outcome) VALUES ("
                + placeholders
                + ",'started')",
                tuple(values.values()) if engine == "mysql" else values,
            )
        uncertain = snapshot()
        with (
            patch(loader, return_value=candidates),
            self.assertRaisesRegex(CoreStorageUnavailable, "explicit repair"),
        ):
            bootstrap.inspect_maintenance(after, third)
        self.assertEqual(snapshot(), uncertain)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_MYSQL_FIXTURE"), "requires disposable TLS MySQL"
)
class MySQLUpdateInspectionTests(_NativeReceiptInspection, unittest.TestCase):
    def test_missing_grant_authority_is_rejected_before_provider_admission(self):
        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.database.migrations import manifest_digest
        from branespace.data_layer.mysql.database.statements import execute, row
        from branespace.data_layer.mysql.runtime.personal import MySQLPersonalCoreStorageBootstrap
        from tests.support.substrate.mysql import initialize_fixture

        native = initialize_fixture(self)
        bootstrap = MySQLPersonalCoreStorageBootstrap(native.owner, native.runtime)
        before = CoreStorageRevision(native.identity, 1, "2" * 64, native.identity.bootstrap_digest)
        after = replace(before, revision=2, artifact_digest="3" * 64, binding_digest="4" * 64)
        with open_connection(native.owner) as connection:
            original = row(connection, "SELECT COUNT(*) AS total FROM events")
            database = native.owner.database.replace("_", r"\_")
            execute(
                connection,
                "REVOKE GRANT OPTION ON `" + database + "`.* FROM %s@'%%'",
                (native.owner.user,),
            )
        for label, action in (
            ("inspection", lambda: bootstrap.inspect_maintenance(before, after)),
            ("maintenance", lambda: bootstrap.maintain(before, after, manifest_digest())),
        ):
            with self.subTest(action=label):
                with self.assertRaises(CoreStorageUnavailable):
                    action()
                with open_connection(native.owner) as connection:
                    self.assertEqual(
                        row(connection, "SELECT COUNT(*) AS total FROM events"), original
                    )

    def test_maintenance_refuses_an_identity_view_in_place_of_the_owned_table(self):
        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.database.statements import execute
        from branespace.data_layer.mysql.runtime.personal import MySQLPersonalCoreStorageBootstrap
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
        from tests.support.substrate.mysql import initialize_fixture

        native = initialize_fixture(self)
        bootstrap = MySQLPersonalCoreStorageBootstrap(native.owner, native.runtime)
        before = CoreStorageRevision(native.identity, 1, "2" * 64, native.identity.bootstrap_digest)
        after = replace(before, revision=2, artifact_digest="3" * 64, binding_digest="4" * 64)
        with open_connection(native.owner) as connection:
            execute(connection, "RENAME TABLE core_storage_identity TO renamed_identity")
            execute(
                connection, "CREATE VIEW core_storage_identity AS SELECT * FROM renamed_identity"
            )
        for action in (
            lambda: bootstrap.inspect_maintenance(before, after),
            lambda: bootstrap.require_maintenance_target(native.identity),
            lambda: bootstrap.maintain(before, after, "5" * 64),
        ):
            with self.assertRaisesRegex(ConversationStorageError, "substrate is incomplete"):
                action()

    def test_additive_candidate_can_inspect_and_maintain_the_prior_schema(self):
        from tests.support.substrate.mysql import initialize_fixture

        self.exercise_additive_update("mysql", "MySQL", initialize_fixture(self))

    def test_native_scope_refuses_started_ddl_and_stale_admission(self):
        from tests.support.substrate.mysql import initialize_fixture

        self.exercise_scope("mysql", "MySQL", initialize_fixture(self))


@unittest.skipUnless(os.environ.get("BRANESPACE_TEST_ORACLE_FIXTURE"), "requires disposable Oracle")
class OracleUpdateInspectionTests(_NativeReceiptInspection, unittest.TestCase):
    def test_additive_candidate_can_inspect_and_maintain_the_prior_schema(self):
        from tests.support.substrate.oracle_identity import initialize_fixture

        self.exercise_additive_update("oracle", "Oracle", initialize_fixture(self))

    def test_native_scope_refuses_started_ddl_and_stale_admission(self):
        from tests.support.substrate.oracle_identity import initialize_fixture

        self.exercise_scope("oracle", "Oracle", initialize_fixture(self))


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_SQLSERVER_FIXTURE"), "requires disposable SQL Server"
)
class SQLServerUpdateInspectionTests(_NativeReceiptInspection, unittest.TestCase):
    def test_additive_candidate_can_inspect_and_maintain_the_prior_schema(self):
        from tests.support.substrate.sqlserver import initialize_fixture

        self.exercise_additive_update("sqlserver", "SQLServer", initialize_fixture(self))

    def test_native_scope_refuses_started_ddl_and_stale_admission(self):
        from tests.support.substrate.sqlserver import initialize_fixture

        self.exercise_scope("sqlserver", "SQLServer", initialize_fixture(self))
