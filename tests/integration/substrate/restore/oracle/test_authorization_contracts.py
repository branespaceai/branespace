"""Oracle authorization history through the existing application store contracts."""

import unittest
from uuid import uuid4

from tests.integration.extensions.authorization.lifecycle.test_selected_refresh import (
    SelectedRefreshContract,
)
from tests.integration.extensions.authorization.registration_storage.test_ceremony_store import (
    CeremonyStoreContract,
)
from tests.integration.extensions.authorization.registration_storage.test_disconnect import (
    DisconnectContract,
)
from tests.integration.extensions.authorization.registration_storage.test_discovery_writer import (
    DiscoveryWriterContract,
)
from tests.integration.extensions.authorization.registration_storage.test_selection_store import (
    SelectionStoreContract,
)
from tests.integration.extensions.authorization.registration_storage.test_store import (
    RegistrationStoreContract,
)
from tests.integration.extensions.authorization.registration_storage.typed_selection_fixture import (
    TypedSelectionFixture,
)
from tests.integration.substrate.restore.oracle import fixture as selected_fixture
from tests.integration.substrate.restore.oracle.test_application_contracts import (
    native_fixture_execute,
)
from tests.integration.substrate.restore.oracle.test_relevance_contracts import (
    SelectedOracleFixture,
)
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED


class _OracleAuthorizationFixture(SelectedOracleFixture):
    def setUp(self):
        super().setUp()
        self.provider = self.storage
        self.arrange()

    def reopen(self):
        return self.storage


class OracleRegistrationStoreContractTests(RegistrationStoreContract, _OracleAuthorizationFixture):
    fixture_execute = staticmethod(native_fixture_execute)


class OracleSelectionStoreContractTests(SelectionStoreContract, _OracleAuthorizationFixture):
    fixture_execute = staticmethod(native_fixture_execute)


class OracleCeremonyStoreContractTests(CeremonyStoreContract, _OracleAuthorizationFixture):
    def erase_projection(self, session, relation_id):
        native_fixture_execute(session, "DELETE FROM relations WHERE id = ?", (relation_id,))


# Run the same mounted consent, callback, publication and ambiguous-outcome
# scenarios as SQLite/PostgreSQL against each explicitly provisioned fixture.
class OracleDiscoveryWriterTests(DiscoveryWriterContract, _OracleAuthorizationFixture):
    def test_renewed_callbacks_keep_current_witnesses_and_reject_foreign_subject_event(self):
        from unittest.mock import patch

        from branespace.app.services.governance.authorizations.ceremony import discovery
        from branespace.kernel.ports.external_authorizations.ceremonies import (
            AuthorizationCeremonyUnavailable,
        )

        original = discovery.open_oauth_metadata_discovery
        for renewal in range(3):
            with patch.object(
                discovery,
                "open_oauth_metadata_discovery",
                side_effect=lambda renewal=renewal, **kw: original(
                    **(kw | {"replace_existing": renewal > 0})
                ),
            ):
                self.complete_initial_sign_in(allow_refresh=True)
        current = self.inspect()
        operation_id = current.operations[-1].record.payload["operation_id"]
        # A foreign authorization claiming this exact operation must not be
        # hidden by the direct per-subject prefix or by the current head.
        with self.reopen().session() as session, session.transaction():
            session.events.append(
                event_type="fixture.foreign_subject",
                source="kernel.connection_authorizations.oauth",
                actor_id=None,
                payload={
                    "subject_id": operation_id,
                    "operation_id": operation_id,
                    "authorization_id": str(uuid4()),
                },
            )
        with (
            self.assertRaises(AuthorizationCeremonyUnavailable),
            self.reopen().session(readonly=True) as session,
            session.read_snapshot(),
        ):
            session.authorization_ceremony_store(
                require_parents_current=lambda *_: self.fail("readback attempted authority"),
                require_presenter_decision=lambda *_: self.fail("readback attempted authority"),
                require_coordinator_start=lambda *_: self.fail("readback attempted authority"),
            ).get_current(current.authorization_id)


class OracleTypedDiscoveryWriterTests(
    DiscoveryWriterContract, TypedSelectionFixture, _OracleAuthorizationFixture
):
    arrange = TypedSelectionFixture.arrange
    consumer_class = "typed_capability"


class OracleSelectedRefreshTests(SelectedRefreshContract, _OracleAuthorizationFixture):
    pass


# These tests target the adapter's derived witnesses using direct admitted native
# writes, independently of application cache behavior.


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleRetainedFactHeadTests(unittest.TestCase):
    def setUp(self):
        from tests.support.substrate.oracle_identity import initialize_fixture

        self.native = initialize_fixture(self)

    @staticmethod
    def key(label="one"):
        return {
            "caller_plugin_id": "test.heads." + label,
            "capability_name": "test.heads.read",
            "risk_class": "low",
            "authority_scope_schema_id": "test.heads.scope.v1",
            "authority_scope_digest": "sha256:" + "a" * 64,
        }

    def head(self, connection, key):
        from branespace.data_layer.oracle.database.statements import row

        fields = tuple(key)
        return row(
            connection,
            "SELECT * FROM scoped_grant_fact_state WHERE coordinate_key="
            "scoped_fact_coordinate(" + ",".join(":" + name for name in fields) + ")",
            key,
            clob_parameters=fields,
        )

    def event(self, connection, payload, *, kind="kernel.permission.scoped_granted"):
        import json

        from branespace.data_layer.oracle.database.statements import execute

        execute(
            connection,
            "INSERT INTO events(id,event_type,source,payload_json) VALUES(:id,:kind,'test.wrong-source',:payload)",
            {"id": str(uuid4()), "kind": kind, "payload": json.dumps(payload)},
            clob_parameters=("payload",),
        )

    def project(self, connection, key):
        from branespace.data_layer.oracle.database.statements import execute
        from branespace.data_layer.oracle.governance.permissions.projection import coordinate_key

        parameters = key | {
            "coordinate": coordinate_key(key.values()),
            "caller": coordinate_key((key["caller_plugin_id"],)),
            "capability": coordinate_key((key["capability_name"],)),
            "scope": coordinate_key(tuple(key.values())[:3]),
        }
        execute(
            connection,
            "INSERT INTO scoped_permission_grants(coordinate_key,caller_key,capability_key,scope_key,"
            "caller_plugin_id,capability_name,risk_class,authority_scope_schema_id,authority_scope_digest,"
            "authority_scope_json,granted_at,status) VALUES(:coordinate,:caller,:capability,:scope,"
            ":caller_plugin_id,:capability_name,:risk_class,:authority_scope_schema_id,:authority_scope_digest,"
            "'{}','2026-10-30T00:00:00.000Z','active')",
            parameters,
            clob_parameters=("caller_plugin_id", "capability_name", "authority_scope_schema_id"),
        )

    def test_exact_full_selectors_malformed_events_and_tombstones(self):
        import json

        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.statements import execute, row
        from branespace.data_layer.oracle.governance.permissions.projection import coordinate_key

        first, other = self.key(), self.key("other")
        with open_connection(self.native.runtime) as connection:
            self.project(connection, first)
            self.event(connection, first)
            first_head = self.head(connection, first)
            self.project(connection, other)
            self.event(connection, other)
            self.assertEqual(self.head(connection, first), first_head)
            self.event(connection, first, kind="kernel.permission.scoped_revoked")
            self.assertGreater(self.head(connection, first)["revision"], first_head["revision"])
            invalid = row(connection, "SELECT revision FROM scoped_grant_invalid_state")["revision"]
            for value in (None, 8, [], {}, True, [first["caller_plugin_id"]]):
                self.event(connection, first | {"caller_plugin_id": value})
            self.event(connection, [first])
            duplicate = json.dumps(first)[:-1] + r', "caller_\u0070lugin_id":"shadow"}'
            execute(
                connection,
                "INSERT INTO events(id,event_type,source,payload_json) "
                "VALUES(:id,'kernel.permission.scoped_granted','test',:payload)",
                {"id": str(uuid4()), "payload": duplicate},
                clob_parameters=("payload",),
            )
            self.assertEqual(
                row(connection, "SELECT revision FROM scoped_grant_invalid_state")["revision"],
                invalid + 8,
            )
            for selector in ("", "é" * 20_000, "😀" * 9_000):
                with self.subTest(selector_bytes=len(selector.encode("utf-8"))):
                    exact = first | {"caller_plugin_id": selector}
                    self.event(connection, exact)
                    head = self.head(connection, exact)
                    self.assertIsNotNone(head)
                    if selector:
                        self.assertEqual(head["caller_plugin_id"], selector)
                    else:
                        # Native EMPTY_CLOB survives exactly; fetch_lobs=False
                        # represents its zero-byte contents as Python None.
                        self.assertEqual(
                            row(
                                connection,
                                "SELECT DBMS_LOB.GETLENGTH(caller_plugin_id) AS n "
                                "FROM scoped_grant_fact_state WHERE coordinate_key=:1",
                                (head["coordinate_key"],),
                            ),
                            {"n": 0},
                        )
                    self.assertIsNone(
                        self.head(connection, exact | {"caller_plugin_id": selector + "x"})
                    )
            self.assertEqual(
                row(connection, "SELECT revision FROM scoped_grant_invalid_state")["revision"],
                invalid + 8,
            )
            connection.commit()
            before = self.head(connection, first)
            execute(
                connection,
                "UPDATE scoped_permission_grants SET capability_name='test.changed' "
                "WHERE coordinate_key=:1",
                (coordinate_key(first.values()),),
            )
            self.assertGreater(self.head(connection, first)["revision"], before["revision"])
            self.assertIsNotNone(self.head(connection, first | {"capability_name": "test.changed"}))
            connection.rollback()
            self.assertEqual(self.head(connection, first), before)
            execute(connection, "SAVEPOINT before_head")
            execute(connection, "UPDATE scoped_permission_grants SET granted_by='synthetic'")
            self.assertGreater(self.head(connection, first)["revision"], before["revision"])
            execute(connection, "ROLLBACK TO SAVEPOINT before_head")
            self.assertEqual(self.head(connection, first), before)
            execute(connection, "DELETE FROM scoped_permission_grants")
            tombstone = self.head(connection, first)
            self.assertGreater(tombstone["revision"], before["revision"])
            self.project(connection, first)
            self.assertGreater(self.head(connection, first)["revision"], tombstone["revision"])
            connection.rollback()
            self.assertEqual(self.head(connection, first), before)

    def test_identity_dependencies_and_cascades_preserve_exact_candidate_scope(self):
        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.statements import execute, row
        from branespace.kernel.domain.governance.identity import PrincipalScope
        from tests.support.substrate.oracle_identity import own_resource

        with self.native.session() as session, session.transactions.transaction() as scope:
            identity = session.local_bootstrap.ensure_in_current_transaction(scope=scope)
        with self.native.session() as session, session.transactions.transaction() as scope:
            before = row(session.connection, "SELECT revision FROM local_identity_fact_state")
            own_resource(
                session, scope, PrincipalScope(identity.principal_id, identity.private_space_id)
            )
            self.assertEqual(
                row(session.connection, "SELECT revision FROM local_identity_fact_state"), before
            )
        with open_connection(self.native.runtime) as connection:

            def revision():
                return row(connection, "SELECT revision FROM local_identity_fact_state")["revision"]

            initial = revision()
            execute(
                connection,
                "UPDATE branes SET created_at=created_at WHERE id=:1",
                (identity.principal_id,),
            )
            self.assertGreater(revision(), initial)
            connection.rollback()
            self.assertEqual(revision(), initial)
            execute(
                connection,
                "UPDATE relation_participants SET role=role WHERE relation_id=:1",
                (identity.ownership_relation_id,),
            )
            self.assertGreater(revision(), initial)
            connection.rollback()
            for relation_first in (True, False):
                with self.subTest(relation_first=relation_first):
                    relation = str(uuid4())
                    execute(
                        connection,
                        "INSERT INTO relations(id,relation_type,source_event_id) VALUES(:id,:kind,:event)",
                        {
                            "id": relation,
                            "kind": "kernel.identity.owns_private_space.v1"
                            if relation_first
                            else "test.unrelated",
                            "event": identity.source_event_id,
                        },
                    )
                    self.assertEqual(revision(), initial)
                    execute(
                        connection,
                        "INSERT INTO relation_participants VALUES(:1,1,'owner','brane',:2)",
                        (relation, identity.principal_id),
                    )
                    self.assertEqual(revision(), initial)
                    execute(
                        connection,
                        "INSERT INTO relation_participants VALUES(:1,2,'space','brane',:2)",
                        (relation, identity.private_space_id),
                    )
                    if not relation_first:
                        self.assertEqual(revision(), initial)
                        execute(
                            connection,
                            "UPDATE relations SET relation_type='kernel.identity.owns_private_space.v1' WHERE id=:1",
                            (relation,),
                        )
                    added = revision()
                    self.assertGreater(added, initial)
                    execute(
                        connection,
                        "UPDATE relation_participants SET role='other' WHERE relation_id=:1 AND position=1",
                        (relation,),
                    )
                    self.assertGreater(revision(), added)
                    before_delete = revision()
                    execute(connection, "DELETE FROM relations WHERE id=:1", (relation,))
                    self.assertGreater(revision(), before_delete)
                    self.assertEqual(
                        row(
                            connection,
                            "SELECT COUNT(*) AS n FROM relation_participants WHERE relation_id=:1",
                            (relation,),
                        ),
                        {"n": 0},
                    )
                    connection.rollback()
                    self.assertEqual(revision(), initial)
            self.event(connection, {}, kind="kernel.identity.local_initialized.v1")
            self.assertGreater(revision(), initial)
            connection.rollback()

    def test_missing_heads_overflow_and_native_authority_fail_closed(self):
        import oracledb

        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.statements import execute, row
        from branespace.data_layer.oracle.runtime.privileges import require_runtime_privileges
        from branespace.plugin_api.infrastructure.core_storage_v1 import StorageSetupProbeFailure

        key = self.key()
        with open_connection(self.native.runtime) as connection:
            self.project(connection, key)
            self.event(connection, key)
            connection.commit()
            for table in (
                "LOCAL_IDENTITY_FACT_STATE",
                "SCOPED_GRANT_FACT_STATE",
                "SCOPED_GRANT_INVALID_STATE",
            ):
                for action in (
                    f"UPDATE {table} SET revision=revision",
                    f"DELETE FROM {table}",
                    f"INSERT INTO {table} SELECT * FROM {table}",
                ):
                    with self.subTest(action=action), self.assertRaises(oracledb.DatabaseError):
                        execute(connection, action)
            with self.assertRaises(oracledb.DatabaseError):
                execute(connection, "BEGIN scoped_fact_touch('a','b','c','d','e'); END;")
            require_runtime_privileges(connection, self.native.runtime)
        with open_connection(self.native.owner) as connection:
            before = self.head(connection, key)
            execute(connection, "DELETE FROM scoped_grant_fact_state")
            with self.assertRaises(oracledb.DatabaseError):
                execute(connection, "UPDATE scoped_permission_grants SET granted_by='bad'")
            with self.assertRaises(oracledb.DatabaseError):
                self.event(connection, key)
            self.assertIsNone(self.head(connection, key))
            connection.rollback()
            self.assertEqual(self.head(connection, key), before)
            execute(connection, "UPDATE scoped_grant_fact_state SET revision=9223372036854775807")
            with self.assertRaises(oracledb.DatabaseError):
                self.event(connection, key)
            connection.rollback()
            execute(connection, "DELETE FROM scoped_grant_invalid_state")
            with self.assertRaises(oracledb.DatabaseError):
                self.event(connection, self.key("new"))
            with self.assertRaises(oracledb.DatabaseError):
                self.event(connection, {})
            connection.rollback()
            execute(connection, "DELETE FROM local_identity_fact_state")
            with self.assertRaises(oracledb.DatabaseError):
                self.event(connection, {}, kind="kernel.identity.local_initialized.v1")
            connection.rollback()
            self.assertEqual(
                row(connection, "SELECT COUNT(*) AS n FROM local_identity_fact_state"), {"n": 1}
            )
            execute(
                connection, f'GRANT EXECUTE ON scoped_fact_touch TO "{self.native.runtime.user}"'
            )
        try:
            with (
                open_connection(self.native.runtime) as connection,
                self.assertRaises(StorageSetupProbeFailure),
            ):
                require_runtime_privileges(connection, self.native.runtime)
        finally:
            with open_connection(self.native.owner) as connection:
                execute(
                    connection,
                    f'REVOKE EXECUTE ON scoped_fact_touch FROM "{self.native.runtime.user}"',
                )

    def test_forward_backfill_preserves_exact_projection_and_canonical_key_union(self):
        from unittest.mock import patch

        from branespace.data_layer.oracle.database import connection as connections
        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.locks import session_lock
        from branespace.data_layer.oracle.database.migrations import (
            load_migrations,
            run_forward_migrations,
        )
        from branespace.data_layer.oracle.database.schema import _claim
        from branespace.data_layer.oracle.database.statements import row
        from tests.support.substrate.oracle_identity import initialize_fixture

        native = initialize_fixture(self, initialize=False)
        previous = tuple(item for item in load_migrations() if item.version < "0024.")
        with (
            open_connection(native.owner, namespace_required=False) as connection,
            session_lock(connection, native.owner.namespace, "initialization") as custody,
        ):
            _claim(connection, native.identity, previous)
            with patch.object(
                connections,
                "_SUBSTRATE_TABLES",
                connections._SUBSTRATE_TABLES
                - {
                    "LOCAL_IDENTITY_FACT_STATE",
                    "SCOPED_GRANT_FACT_STATE",
                    "SCOPED_GRANT_INVALID_STATE",
                    "SETTINGS_FACT_STATE",
                },
            ):
                run_forward_migrations(
                    connection, require_custody=custody.require_held, migrations=previous
                )
            projection, canonical = self.key("projection"), self.key("canonical")
            self.project(connection, projection)
            self.event(connection, canonical)
            self.event(connection, {"caller_plugin_id": 7})
            connection.commit()
            run_forward_migrations(connection, require_custody=custody.require_held)
            self.assertIsNotNone(self.head(connection, projection))
            self.assertIsNotNone(self.head(connection, canonical))
            self.assertEqual(
                row(connection, "SELECT COUNT(*) AS n FROM scoped_grant_fact_state"), {"n": 2}
            )
            self.assertEqual(
                row(connection, "SELECT revision FROM scoped_grant_invalid_state"), {"revision": 1}
            )

    def test_catalog_routine_source_and_operator_privileges_are_admitted_exactly(self):
        from branespace.data_layer.oracle.database.catalog import (
            catalog_profile,
            read_catalog,
            require_catalog,
        )
        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.migrations import load_migrations
        from branespace.data_layer.oracle.database.statements import execute
        from branespace.data_layer.oracle.runtime.privileges import require_maintenance_privileges
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
        from branespace.plugin_api.infrastructure.core_storage_v1 import StorageSetupProbeFailure

        with open_connection(self.native.owner) as connection:
            require_maintenance_privileges(connection, self.native.runtime)
            profile = catalog_profile(read_catalog(connection))
            require_catalog(connection, expected_profile=profile)
            source = next(
                item.source
                for item in load_migrations()
                if "CREATE FUNCTION scoped_fact_coordinate" in item.source
            )
            changed = source.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION").replace(
                "HASH_SH256", "HASH_SH512"
            )
            execute(connection, changed)
            execute(connection, "ALTER PROCEDURE scoped_fact_touch COMPILE")
            with self.assertRaises(CoreStorageUnavailable):
                require_catalog(connection, expected_profile=profile)
            execute(connection, source.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION"))
            execute(connection, "ALTER PROCEDURE scoped_fact_touch COMPILE")
            require_catalog(connection, expected_profile=profile)
        for privilege in ("CREATE PROCEDURE", "EXECUTE ON SYS.DBMS_CRYPTO"):
            with self.subTest(privilege=privilege):
                with self.native.admin() as admin, admin.cursor() as cursor:
                    cursor.execute(f"REVOKE {privilege} FROM {self.native.owner.user}")
                try:
                    with (
                        open_connection(self.native.owner) as connection,
                        self.assertRaises(StorageSetupProbeFailure),
                    ):
                        require_maintenance_privileges(connection, self.native.runtime)
                finally:
                    with self.native.admin() as admin, admin.cursor() as cursor:
                        cursor.execute(f"GRANT {privilege} TO {self.native.owner.user}")

    def test_closed_head_query_and_pure_hash_keep_short_native_reads_reusable(self):
        from branespace.data_layer.oracle.database.connection import (
            OracleCleanupReceipt,
            OracleConnectionOwner,
            open_connection,
        )
        from branespace.data_layer.oracle.database.statements import rows
        from branespace.data_layer.oracle.governance.permissions.fact_revisions import (
            fact_revision_query_parts,
        )
        from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
        from branespace.data_layer.transactions.query_parts import statement
        from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant

        key = self.key()
        with open_connection(self.native.runtime) as connection:
            self.event(connection, key)
            connection.commit()
        sql, parameters = statement(
            (fact_revision_query_parts(identity=True, grant=ScopedPermissionGrant(**key)),),
            dialect="oracle",
            maximum_rows=2,
        )
        owner = OracleConnectionOwner(self.native.runtime)
        self.addCleanup(owner.close)
        native_handles = []
        for _ in range(3):
            cleanup = OracleCleanupReceipt()
            with open_connection(
                self.native.runtime, cleanup_receipt=cleanup, connection_owner=owner, readonly=True
            ) as connection:
                native_handles.append(connection.native_for_validation())
                transactions = OracleUnitOfWork(connection, readonly=True)
                cleanup.transactions = transactions
                with transactions.read_snapshot():
                    records = rows(connection, sql, parameters)
                    self.assertEqual(
                        {item["record_role"] for item in records},
                        {"retention_identity", "retention_grant"},
                    )
                    grant = next(
                        item for item in records if item["record_role"] == "retention_grant"
                    )
                    for field, value in key.items():
                        self.assertEqual(grant["retention_grant_" + field], value)
            self.assertTrue(cleanup.confirmed)
            self.assertEqual((owner.state().active, owner.state().idle), (0, 1))
        self.assertTrue(all(value is native_handles[0] for value in native_handles))

    def test_old_snapshot_bulk_events_and_two_independent_writers_keep_exact_heads(self):
        import json
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.statements import execute

        first, other = self.key(), self.key("other")
        with open_connection(self.native.runtime) as connection:
            self.event(connection, first)
            self.event(connection, other)
            connection.commit()
        with open_connection(self.native.runtime) as old:
            execute(old, "SET TRANSACTION READ ONLY")
            before = self.head(old, first)
            with open_connection(self.native.runtime) as writer:
                execute(
                    writer,
                    "INSERT INTO events(id,event_type,source,payload_json) "
                    "SELECT RAWTOHEX(SYS_GUID()),'kernel.permission.scoped_revoked','test',:payload "
                    "FROM dual CONNECT BY level<=3",
                    {"payload": json.dumps(first)},
                    clob_parameters=("payload",),
                )
                writer.commit()
            self.assertEqual(self.head(old, first), before)
            old.rollback()
        with open_connection(self.native.runtime) as connection:
            current = (self.head(connection, first), self.head(connection, other))
            self.assertEqual(current[0]["revision"], before["revision"] + 3)
        start = Barrier(2)

        def mutate(key):
            with open_connection(self.native.runtime) as connection:
                start.wait(timeout=10)
                self.event(connection, key)
                connection.commit()

        with ThreadPoolExecutor(max_workers=2) as writers:
            tuple(writers.map(mutate, (first, other)))
        with open_connection(self.native.runtime) as connection:
            self.assertEqual(self.head(connection, first)["revision"], current[0]["revision"] + 1)
            self.assertEqual(self.head(connection, other)["revision"], current[1]["revision"] + 1)


class OracleSettingsFactTests(selected_fixture.OracleRestoreFixture):
    def setUp(self):
        super().setUp()
        self.current_history = self.enroll()
        self.storage = self.provider(self.current_history)
        self.configuration = self.configuration_provider(self.current_history)

    @staticmethod
    def put(store, plugin="test.settings.a", revision="r1"):
        store.upsert(
            plugin_id=plugin,
            plugin_version="1.0.0",
            manifest_digest="sha256:" + "a" * 64,
            revision=revision,
            settings={"value": revision},
        )

    def independent_put(self, revision):
        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.extensions.settings import OraclePluginSettingsStore
        from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork

        with open_connection(self.runtime) as connection:
            transactions = OracleUnitOfWork(connection)
            with transactions.transaction():
                self.put(OraclePluginSettingsStore(connection, transactions), revision=revision)

    def read(self, provider=None, *, plugin="test.settings.a"):
        with (
            (self.storage if provider is None else provider).session(readonly=True) as session,
            session.read_snapshot(),
        ):
            return session.settings.get(plugin_id=plugin)

    def test_actual_selected_settings_share_warm_payloads_and_invalidate_independent_writes(self):
        from unittest.mock import patch

        from branespace.data_layer.oracle.extensions.settings import OraclePluginSettingsStore

        with self.storage.session() as session, session.transaction():
            self.put(session.settings)
        payloads = []
        original = OraclePluginSettingsStore._read

        def measured(store, coordinate):
            payloads.append(coordinate)
            return original(store, coordinate)

        with patch.object(OraclePluginSettingsStore, "_read", measured):
            self.assertEqual(self.read().revision, "r1")
            self.assertEqual(len(payloads), 1)
            with self.configuration.session(readonly=True) as session:
                self.assertEqual(session.settings.get(plugin_id="test.settings.a").revision, "r1")
            self.assertEqual(len(payloads), 1)
            with self.storage.session() as session, session.transaction():
                self.put(session.settings, plugin="test.settings.b")
            self.assertEqual(self.read().revision, "r1")
            self.assertEqual(len(payloads), 1)
            self.independent_put("r2")
            self.assertEqual(self.read(self.configuration).revision, "r2")
            self.assertEqual(len(payloads), 2)
            with (
                self.assertRaisesRegex(RuntimeError, "rollback fixture"),
                self.storage.session() as session,
                session.transaction(),
            ):
                self.put(session.settings, revision="rolled-back")
                self.assertEqual(
                    session.settings.get(plugin_id="test.settings.a").revision, "rolled-back"
                )
                raise RuntimeError("rollback fixture")
            count = len(payloads)
            self.assertEqual(self.read().revision, "r2")
            self.assertEqual(len(payloads), count)
            # An older snapshot closes after a newer fill; it cannot replace it.
            with self.storage.session(readonly=True) as old, old.read_snapshot():
                self.assertEqual(old.settings.get(plugin_id="test.settings.a").revision, "r2")
                self.independent_put("r3")
                self.assertEqual(self.read(self.configuration).revision, "r3")
                self.assertEqual(old.settings.get(plugin_id="test.settings.a").revision, "r2")
            count = len(payloads)
            self.assertEqual(self.read().revision, "r3")
            self.assertEqual(len(payloads), count)
        self.assertEqual(self.connection_owner.state().active, 0)
        self.assertLessEqual(self.connection_owner.state().owned, 5)

    def test_physical_keys_tombstones_missing_heads_overflow_and_runtime_grants(self):
        import oracledb

        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.statements import execute, row
        from branespace.data_layer.oracle.extensions.settings import _coordinate
        from branespace.data_layer.oracle.substrate.settings import _key

        self.assertIsNone(self.read(plugin="test.settings.b"))
        with self.storage.session() as session, session.transaction():
            self.put(session.settings)
        a, b = (_key(_coordinate("test.settings." + name)) for name in ("a", "b"))
        with open_connection(self.runtime) as connection:
            # Physical B's row falsely claims A. B's retained absence must not hide
            # the original full-coordinate decoder error after the key relocation.
            execute(
                connection,
                "UPDATE settings SET coordinate_key=:b WHERE coordinate_key=:a",
                {"a": a, "b": b},
            )
            connection.commit()
        with self.assertRaises(ValueError):
            self.read(plugin="test.settings.b")
        self.assertIsNone(self.read())
        with open_connection(self.runtime) as connection:
            before = row(
                connection, "SELECT revision FROM settings_fact_state WHERE coordinate_key=:1", (b,)
            )["revision"]
            execute(connection, "DELETE FROM settings WHERE coordinate_key=:1", (b,))
            connection.commit()
            deleted = row(
                connection, "SELECT revision FROM settings_fact_state WHERE coordinate_key=:1", (b,)
            )["revision"]
            self.assertGreater(deleted, before)
            for action in (
                "UPDATE settings_fact_state SET revision=revision",
                "DELETE FROM settings_fact_state",
                "INSERT INTO settings_fact_state SELECT * FROM settings_fact_state",
            ):
                with self.assertRaises(oracledb.DatabaseError):
                    execute(connection, action)
        self.assertIsNone(self.read(plugin="test.settings.b"))
        with self.storage.session() as session, session.transaction():
            self.put(session.settings, plugin="test.settings.b")
        self.assertEqual(self.read(plugin="test.settings.b").revision, "r1")
        with open_connection(self.operator) as connection:
            current = row(
                connection, "SELECT revision FROM settings_fact_state WHERE coordinate_key=:1", (b,)
            )["revision"]
            self.assertGreater(current, deleted)
            execute(
                connection,
                "UPDATE settings_fact_state SET revision=9223372036854775807 WHERE coordinate_key=:1",
                (b,),
            )
            with self.assertRaises(oracledb.DatabaseError):
                execute(
                    connection,
                    "UPDATE settings SET updated_at=updated_at WHERE coordinate_key=:1",
                    (b,),
                )
            connection.rollback()
            execute(connection, "DELETE FROM settings_fact_state WHERE coordinate_key=:1", (b,))
            with self.assertRaises(oracledb.DatabaseError):
                execute(connection, "DELETE FROM settings WHERE coordinate_key=:1", (b,))
            # Only this disposable operator corrupts the witness to exercise the
            # selected reader's failure. No runtime can write this table.
            connection.commit()
        with self.assertRaises(ValueError):
            self.read(plugin="test.settings.b")

    def test_settings_forward_backfill_and_preparation_feed_batch(self):
        from unittest.mock import patch

        from branespace.data_layer.oracle.database import connection as connections
        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.locks import session_lock
        from branespace.data_layer.oracle.database.migrations import (
            load_migrations,
            run_forward_migrations,
        )
        from branespace.data_layer.oracle.database.schema import _claim
        from branespace.data_layer.oracle.database.statements import row
        from branespace.data_layer.oracle.extensions.settings import OraclePluginSettingsStore
        from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
        from tests.support.substrate.oracle_identity import initialize_fixture
        from tests.unit.substrate.storage.resources.test_preparation_reader import (
            verify_native_preparation_batch,
        )

        native = initialize_fixture(self, initialize=False)
        previous = tuple(item for item in load_migrations() if item.version < "0025.")
        with (
            open_connection(native.owner, namespace_required=False) as connection,
            session_lock(connection, native.owner.namespace, "initialization") as custody,
        ):
            _claim(connection, native.identity, previous)
            with patch.object(
                connections,
                "_SUBSTRATE_TABLES",
                connections._SUBSTRATE_TABLES - {"SETTINGS_FACT_STATE"},
            ):
                run_forward_migrations(
                    connection, require_custody=custody.require_held, migrations=previous
                )
            transactions = OracleUnitOfWork(connection)
            with transactions.transaction():
                self.put(OraclePluginSettingsStore(connection, transactions))
            run_forward_migrations(connection, require_custody=custody.require_held)
            self.assertEqual(
                row(connection, "SELECT revision FROM settings_fact_state"), {"revision": 0}
            )
        verify_native_preparation_batch(self, self.storage)


class OracleRetainedOwnerTests(selected_fixture.OracleRestoreFixture):
    def test_actual_owner_reuses_ordinary_and_closed_facts_with_bounded_warm_work(self):
        import json
        from dataclasses import asdict
        from unittest.mock import patch

        from branespace.data_layer.oracle.database.statements import execute, row
        from branespace.data_layer.transactions.fact_readers import FactComponents
        from branespace.kernel.domain.governance.scoped_permissions import (
            SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
        )
        from tests.integration.relevance.performance.test_native_operation_current import (
            NativeCurrentContract,
        )

        self.provider = self.provider()
        self.permission = lambda session: NativeCurrentContract.permission(self, session)
        NativeCurrentContract.arrange_current(self)
        reads = []
        original = FactComponents.read
        # The observer is the fixture's separate SYS connection; no statistics
        # privilege is granted to either application or maintenance principals.
        with self.native.admin() as observer, observer.cursor() as cursor:

            def counters(sid):
                cursor.execute(
                    "SELECT n.name,s.value FROM v$sesstat s JOIN v$statname n "
                    "ON n.statistic#=s.statistic# WHERE s.sid=:sid AND n.name IN "
                    "('session logical reads','CPU used by this session')",
                    {"sid": sid},
                )
                return dict(cursor.fetchall())

            def measured(components, connection, sql, parameters):
                sid = int(
                    row(connection, "SELECT SYS_CONTEXT('USERENV','SID') AS sid FROM dual")["sid"]
                )
                before = counters(sid)
                result = original(components, connection, sql, parameters)
                after = counters(sid)
                reads.append(
                    {
                        "roles": tuple(item["record_role"] for item in result),
                        "logical_reads": after["session logical reads"]
                        - before["session logical reads"],
                        "cpu_centiseconds": after["CPU used by this session"]
                        - before["CPU used by this session"],
                    }
                )
                return result

            def ordinary():
                with self.provider.session(readonly=True) as session, session.read_snapshot():
                    return (
                        session.local_identity.read(),
                        session.scoped_permissions.get_current_with_event_revision(
                            **asdict(self.grant)
                        ),
                    )

            def closed():
                with self.provider.projection_operation_session(
                    self.request, readonly=True, expected_history=self.history
                ) as (_, _, observation):
                    facts = observation.read()
                self.assertTrue(observation.unchanged())
                return facts

            def payloads(start, prefix):
                return sum(
                    role.startswith(prefix) for item in reads[start:] for role in item["roles"]
                )

            def warm_work():
                start = len(reads)
                ordinary()
                closed()
                self.assertEqual(payloads(start, "identity_"), 0)
                self.assertEqual(payloads(start, "operation_grant"), 0)
                measured = reads[start:]
                self.assertEqual(len(measured), 8)
                return tuple(
                    {
                        key: sum(item[key] for item in group)
                        for key in ("logical_reads", "cpu_centiseconds")
                    }
                    for group in (measured[:1], measured[1:2], measured[2:5], measured[5:8])
                )

            with patch.object(FactComponents, "read", measured):
                identity, pair = ordinary()
                self.assertEqual(identity, self.local_identity)
                self.assertGreater(payloads(0, "identity_"), 0)
                self.assertGreater(payloads(0, "operation_grant"), 0)
                for _ in range(3):  # Compile native and bind-sensitive child cursors.
                    warm_work()
                small = [warm_work() for _ in range(3)]
                # Valid unrelated canonical grant selectors enlarge precisely the
                # history the cold grant reader would otherwise filter.
                with self.provider.session() as session, session.transaction():
                    for index in range(512):
                        payload = asdict(self.grant)
                        payload["risk_class"] = self.grant.risk_class.value
                        payload["capability_name"] = "fixture.unrelated." + str(index)
                        session.events.append(
                            event_type=SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
                            actor_id=None,
                            source="fixture.unrelated",
                            payload=payload,
                        )
                large = [warm_work() for _ in range(3)]
                print(
                    "Oracle warm retained work "
                    + json.dumps(
                        {"unrelated_history_rows": [0, 512], "small": small, "large": large}
                    ),
                    flush=True,
                )
                # Compare stable executions, allowing a fixed small amount of
                # native bookkeeping; never accept growth proportional to history.
                self.assertEqual(len(small[-1]), len(large[-1]))
                for position in range(len(small[-1])):
                    baseline = [sample[position]["logical_reads"] for sample in small]
                    self.assertLessEqual(max(baseline) - min(baseline), 32)
                    before = max(baseline)
                    after = max(sample[position]["logical_reads"] for sample in large)
                    self.assertLessEqual(after, before + 32)
                with self.provider.session() as session, session.transaction() as scope:
                    self.permission(session).revoke_in_current_transaction(
                        **asdict(self.grant), scope=scope, actor_id="fixture"
                    )
                start = len(reads)
                _, revoked = ordinary()
                self.assertNotEqual(revoked, pair)
                self.assertGreater(revoked[1], pair[1])
                self.assertEqual(payloads(start, "identity_"), 0)
                self.assertGreater(payloads(start, "operation_grant"), 0)
                start = len(reads)
                facts = closed()
                self.assertEqual((facts.grant, facts.grant_revision), revoked)
                self.assertEqual(payloads(start, "identity_"), 0)
                self.assertEqual(payloads(start, "operation_grant"), 0)
                with self.provider.session() as session, session.transaction():
                    execute(
                        session._connection,
                        "UPDATE branes SET created_at=created_at WHERE id=:id",
                        {"id": self.local_identity.principal_id},
                    )
                start = len(reads)
                self.assertEqual(ordinary(), (identity, revoked))
                self.assertGreater(payloads(start, "identity_"), 0)
                self.assertEqual(payloads(start, "operation_grant"), 0)
        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.runtime.history import CORE_STORE_INITIALIZED_EVENT
        from branespace.data_layer.oracle.substrate.events import OracleEventStore
        from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        with open_connection(self.runtime) as connection:
            transactions = OracleUnitOfWork(connection)
            with transactions.transaction():
                OracleEventStore(connection, transactions).append(
                    event_type=CORE_STORE_INITIALIZED_EVENT,
                    actor_id=None,
                    source="fixture.duplicate-initialization",
                    payload={},
                )
        with self.assertRaises(CoreStorageUnavailable), self.provider.session(readonly=True):
            self.fail("A second initialization must remain ambiguous.")
        self.assertEqual(self.connection_owner.state().active, 0)
        self.assertLessEqual(self.connection_owner.state().owned, 5)


class OracleDisconnectTests(DisconnectContract, _OracleAuthorizationFixture):
    pass
