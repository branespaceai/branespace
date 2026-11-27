"""MySQL authorization history through the existing application store contracts."""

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
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.mysql.test_application_contracts import (
    native_fixture_execute,
)
from tests.integration.substrate.restore.mysql.test_relevance_contracts import (
    SelectedMySQLFixture,
)


class _MySQLAuthorizationFixture(SelectedMySQLFixture):
    def setUp(self):
        super().setUp()
        if self.storage.resources is None:
            from tests.integration.relevance.storage.fixture import (
                select_initialized_native_provider,
            )

            revision = self.storage.expected_revision
            self.storage = select_initialized_native_provider(
                self,
                self.storage,
                engine="mysql",
                identity=self.identity,
            )
            self.assertEqual(self.storage.expected_revision, revision)
            self.assertEqual(self.storage.expected_history, self.history)
            self.assertIsNotNone(self.storage.local_changes)
            self.binding = {"storage_provider": self.storage, "expected_history": self.history}
        self.provider = self.storage
        self.arrange()

    def reopen(self):
        return self.storage


class MySQLRegistrationStoreContractTests(RegistrationStoreContract, _MySQLAuthorizationFixture):
    fixture_execute = staticmethod(native_fixture_execute)


class MySQLSelectionStoreContractTests(SelectionStoreContract, _MySQLAuthorizationFixture):
    fixture_execute = staticmethod(native_fixture_execute)


class MySQLCeremonyStoreContractTests(CeremonyStoreContract, _MySQLAuthorizationFixture):
    def erase_projection(self, session, relation_id):
        native_fixture_execute(session, "DELETE FROM relations WHERE id = ?", (relation_id,))

    def test_ordinary_decision_can_start_as_another_connection_finishes_its_open_audit(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from unittest.mock import patch

        from branespace.data_layer.mysql.transactions import connections, unit_of_work

        self.prepare()
        auditing, observed_foreign_owner = Event(), Event()
        capture, native_row = connections.capture_mutation_profile, unit_of_work.row

        def hold_audit(connection):
            auditing.set()
            self.assertTrue(observed_foreign_owner.wait(5))
            return capture(connection)

        def observe_owner(connection, sql, *args):
            record = native_row(connection, sql, *args)
            if (
                "IS_USED_LOCK" in sql
                and record
                and record.get("owner") is not None
                and record["owner"] != record["current"]
            ):
                observed_foreign_owner.set()
            return record

        cold = connections.MySQLRuntimeConnections(
            self.runtime, expected_revision=self.revision, expected_history=self.history
        )
        self.addCleanup(cold.close)

        def open_reader():
            with cold.session(readonly=True):
                pass

        with (
            self.provider.session() as writer,
            patch.object(connections, "capture_mutation_profile", hold_audit),
            patch.object(unit_of_work, "row", observe_owner),
            ThreadPoolExecutor(max_workers=1) as pool,
        ):
            opened = pool.submit(open_reader)
            self.assertTrue(auditing.wait(5))
            with writer.transaction() as scope:
                self.store(writer).decide(scope=scope, expected=self.approval, successor="approved")
            opened.result(timeout=5)
        self.assertTrue(observed_foreign_owner.is_set())
        self.assertEqual(self.read().approvals[0].payload["state"], "approved")


# Run the same mounted consent, callback, publication and ambiguous-outcome
# scenarios as SQLite/PostgreSQL against each explicitly provisioned fixture.
class MySQLDiscoveryWriterTests(DiscoveryWriterContract, _MySQLAuthorizationFixture):
    pass


class MySQLTypedDiscoveryWriterTests(
    DiscoveryWriterContract, TypedSelectionFixture, _MySQLAuthorizationFixture
):
    arrange = TypedSelectionFixture.arrange
    consumer_class = "typed_capability"


class MySQLSelectedRefreshTests(SelectedRefreshContract, _MySQLAuthorizationFixture):
    pass


class MySQLFactRevisionTests(MySQLRestoreFixture):
    """Actual protected trigger heads, including direct admitted source writes."""

    def key(self, **changes):
        return (
            dict(
                caller_plugin_id="fixture.head.é😀",
                capability_name="fixture.read",
                risk_class="high",
                authority_scope_schema_id="fixture.scope.v1",
                authority_scope_digest="sha256:" + "a" * 64,
            )
            | changes
        )

    @staticmethod
    def digest(key):
        from hashlib import sha256

        values = (value.encode("utf-8") for value in key.values())
        return sha256(
            b"".join(str(len(value)).encode() + b":" + value for value in values)
        ).digest()

    def head(self, connection, key):
        from branespace.data_layer.mysql.database.statements import row

        result = row(
            connection,
            "SELECT * FROM scoped_grant_fact_state WHERE coordinate_key=%s",
            (self.digest(key),),
        )
        if result is not None:
            self.assertEqual({name: result[name] for name in key}, key)
        return None if result is None else result["revision"]

    @staticmethod
    def head_revision(connection, table="local_identity_fact_state"):
        from branespace.data_layer.mysql.database.statements import row

        if table not in {"local_identity_fact_state", "scoped_grant_invalid_state"}:
            raise ValueError
        return row(connection, "SELECT revision FROM " + table + " WHERE singleton=1")["revision"]

    @staticmethod
    def event(connection, payload, *, event_type="kernel.permission.scoped_granted"):
        import json
        from uuid import uuid4

        from branespace.data_layer.mysql.database.statements import execute

        identity = str(uuid4())
        execute(
            connection,
            "INSERT INTO events(id,event_type,source,payload_json) VALUES(%s,%s,'fixture',%s)",
            (identity, event_type, json.dumps(payload)),
        )
        return identity

    @staticmethod
    def projection(connection, key):
        from branespace.data_layer.mysql.database.statements import execute
        from branespace.data_layer.mysql.governance.permissions.projection import coordinate_key

        values = tuple(key.values())
        execute(
            connection,
            "INSERT INTO scoped_permission_grants(coordinate_key,caller_key,capability_key,"
            "scope_key,caller_plugin_id,capability_name,risk_class,authority_scope_schema_id,"
            "authority_scope_digest,authority_scope_json,granted_at,status) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,'{}','2026-10-30T12:00:00.000Z','active')",
            (
                coordinate_key(values),
                coordinate_key(values[:1]),
                coordinate_key(values[1:2]),
                coordinate_key(values[:3]),
                *values,
            ),
        )

    def test_exact_grant_heads_cover_unicode_tombstones_invalid_events_and_rollbacks(self):
        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.database.statements import execute
        from branespace.data_layer.mysql.governance.permissions.projection import coordinate_key

        key, other = self.key(), self.key(capability_name="fixture.other")
        with open_connection(self.runtime) as connection:
            self.assertIsNone(self.head(connection, key))
            self.event(
                connection, key
            )  # Wrong source still invalidates the exact canonical selector.
            self.assertEqual(self.head(connection, key), 1)
            self.projection(connection, key)
            self.assertEqual(self.head(connection, key), 2)
            self.event(connection, other)
            self.assertEqual(self.head(connection, key), 2)
            invalid = self.head_revision(connection, "scoped_grant_invalid_state")
            for value in (None, 17, False, {}, []):
                self.event(connection, key | {"caller_plugin_id": value})
            self.assertEqual(
                self.head_revision(connection, "scoped_grant_invalid_state"), invalid + 5
            )
            self.assertEqual(self.head(connection, key), 2)
            execute(connection, "START TRANSACTION")
            self.event(connection, key)
            self.assertEqual(self.head(connection, key), 3)
            execute(connection, "SAVEPOINT before_fact")
            self.event(connection, key)
            execute(connection, "ROLLBACK TO SAVEPOINT before_fact")
            self.assertEqual(self.head(connection, key), 3)
            connection.rollback()
            self.assertEqual(self.head(connection, key), 2)
            execute(
                connection,
                "DELETE FROM scoped_permission_grants WHERE coordinate_key=%s",
                (coordinate_key(key.values()),),
            )
            self.assertEqual(self.head(connection, key), 3)
            self.projection(connection, key)
            self.assertEqual(self.head(connection, key), 4)
            execute(
                connection,
                "UPDATE scoped_permission_grants SET capability_name=%s WHERE coordinate_key=%s",
                (other["capability_name"], coordinate_key(key.values())),
            )
            self.assertEqual(self.head(connection, key), 5)
            self.assertEqual(self.head(connection, other), 2)

    def test_missing_head_overflow_and_runtime_privileges_fail_closed(self):
        import pymysql

        from branespace.data_layer.mysql.database.catalog import require_catalog
        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.database.statements import execute
        from branespace.data_layer.mysql.runtime.privileges import require_runtime_privileges
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        key = self.key()
        with open_connection(self.runtime) as runtime, open_connection(self.operator) as owner:
            self.event(runtime, key)
            for table in (
                "local_identity_fact_state",
                "scoped_grant_fact_state",
                "scoped_grant_invalid_state",
            ):
                for sql in ("DELETE FROM " + table, "UPDATE " + table + " SET revision=0"):
                    with (
                        self.subTest(table=table, sql=sql.split()[0]),
                        self.assertRaises(pymysql.DatabaseError),
                    ):
                        execute(runtime, sql)
            require_runtime_privileges(runtime, self.runtime)
            require_catalog(owner, runtime=self.runtime)
            execute(owner, "START TRANSACTION")
            execute(
                owner,
                "DELETE FROM scoped_grant_fact_state WHERE coordinate_key=%s",
                (self.digest(key),),
            )
            with self.assertRaises(pymysql.DatabaseError):
                self.event(owner, key)
            owner.rollback()
            self.assertEqual(self.head(runtime, key), 1)
            execute(owner, "START TRANSACTION")
            execute(owner, "UPDATE scoped_grant_fact_state SET revision=9223372036854775807")
            with self.assertRaises(pymysql.DatabaseError):
                self.event(owner, key)
            owner.rollback()
            for table in ("local_identity_fact_state", "scoped_grant_invalid_state"):
                execute(owner, "START TRANSACTION")
                execute(owner, "DELETE FROM " + table)
                with self.assertRaises(pymysql.DatabaseError):
                    self.event(
                        owner,
                        {},
                        event_type=(
                            "kernel.identity.local_initialized.v1"
                            if table == "local_identity_fact_state"
                            else "kernel.permission.scoped_revoked"
                        ),
                    )
                owner.rollback()
            execute(
                owner, "GRANT UPDATE ON scoped_grant_fact_state TO %s@'%%'", (self.runtime.user,)
            )
            try:
                with self.assertRaises(CoreStorageUnavailable):
                    require_runtime_privileges(runtime, self.runtime)
            finally:
                execute(
                    owner,
                    "REVOKE UPDATE ON scoped_grant_fact_state FROM %s@'%%'",
                    (self.runtime.user,),
                )
            execute(
                owner,
                "CREATE TRIGGER unexpected_fact_head AFTER UPDATE ON scoped_grant_fact_state "
                "FOR EACH ROW SET @fixture_fact_drift=1",
            )
            try:
                with self.assertRaises(CoreStorageUnavailable):
                    require_catalog(owner, runtime=self.runtime)
            finally:
                execute(owner, "DROP TRIGGER unexpected_fact_head")
            require_catalog(owner, runtime=self.runtime)

    def test_backfill_preserves_projection_and_canonical_only_full_coordinates(self):
        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.database.migrations import (
            load_migrations,
            run_forward_migrations,
        )
        from branespace.data_layer.mysql.database.schema import _claim, _initialization_lock
        from tests.support.substrate.mysql import initialize_fixture

        fixture = initialize_fixture(self, initialize=False)
        migrations = load_migrations()
        previous = tuple(item for item in migrations if int(item.version.split(".", 1)[0]) < 25)
        keys = (self.key(), self.key(capability_name="fixture.history.only"))
        with (
            open_connection(fixture.owner, namespace_required=False) as connection,
            _initialization_lock(connection, fixture.owner.database) as custody,
        ):
            _claim(connection, fixture.identity, previous)
            run_forward_migrations(
                connection, require_custody=custody.require_held, migrations=previous
            )
            self.projection(connection, keys[0])
            self.event(connection, keys[1])
            self.event(connection, {"caller_plugin_id": False})
            run_forward_migrations(connection, require_custody=custody.require_held)
            self.assertEqual(tuple(self.head(connection, key) for key in keys), (0, 0))
            self.assertEqual(self.head_revision(connection), 0)
            self.assertEqual(self.head_revision(connection, "scoped_grant_invalid_state"), 0)
            self.event(connection, keys[1])
            self.assertEqual(self.head(connection, keys[1]), 1)

    def test_identity_candidate_changes_cover_old_new_and_both_insertion_orders(self):
        from uuid import uuid4

        from branespace.app.services.governance.identity.local import (
            initialize_local_identity_in_session,
        )
        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.database.statements import execute

        with self.provider().session() as session, session.transaction() as scope:
            identity = initialize_local_identity_in_session(session, scope=scope)
        owner_kind = "kernel.identity.owns_private_space.v1"
        with open_connection(self.runtime) as connection:
            start = self.head_revision(connection)
            event = self.event(connection, {}, event_type="fixture.identity")
            ordinary, candidate = str(uuid4()), str(uuid4())
            execute(
                connection,
                "INSERT INTO relations(id,relation_type,source_event_id) VALUES(%s,'fixture.resource',%s)",
                (ordinary, event),
            )
            execute(
                connection,
                "INSERT INTO relation_participants VALUES(%s,3,'space','brane',%s)",
                (ordinary, identity.private_space_id),
            )
            self.assertEqual(self.head_revision(connection), start)
            execute(connection, "DELETE FROM relations WHERE id=%s", (ordinary,))
            self.assertEqual(self.head_revision(connection), start)
            execute(
                connection,
                "UPDATE branes SET brane_type=brane_type WHERE id=%s",
                (identity.principal_id,),
            )
            execute(connection, "UPDATE local_identity_bindings SET principal_id=principal_id")
            execute(
                connection,
                "UPDATE relations SET weight=weight WHERE id=%s",
                (identity.ownership_relation_id,),
            )
            self.assertEqual(self.head_revision(connection), start + 3)
            execute(
                connection,
                "INSERT INTO relations(id,relation_type,source_event_id) VALUES(%s,%s,%s)",
                (candidate, owner_kind, event),
            )
            execute(
                connection,
                "INSERT INTO relation_participants VALUES(%s,1,'owner','brane',%s)",
                (candidate, identity.principal_id),
            )
            self.assertEqual(self.head_revision(connection), start + 3)
            execute(
                connection,
                "INSERT INTO relation_participants VALUES(%s,2,'space','brane',%s)",
                (candidate, identity.private_space_id),
            )
            self.assertEqual(self.head_revision(connection), start + 4)
            execute(connection, "UPDATE relations SET weight=weight WHERE id=%s", (candidate,))
            execute(
                connection,
                "INSERT INTO relation_participants VALUES(%s,3,'evidence','event',%s)",
                (candidate, event),
            )
            execute(
                connection,
                "DELETE FROM relation_participants WHERE relation_id=%s AND position=3",
                (candidate,),
            )
            execute(
                connection,
                "UPDATE relations SET relation_type='fixture.other' WHERE id=%s",
                (candidate,),
            )
            execute(
                connection,
                "UPDATE relations SET relation_type=%s WHERE id=%s",
                (owner_kind, candidate),
            )
            self.assertEqual(self.head_revision(connection), start + 9)
            execute(connection, "DELETE FROM relations WHERE id=%s", (candidate,))
            # InnoDB cascades do not execute child triggers: the relation's OLD predicate owns this.
            self.assertEqual(self.head_revision(connection), start + 10)
            execute(connection, "START TRANSACTION")
            self.event(connection, {}, event_type="kernel.identity.local_initialized.v1")
            self.assertEqual(self.head_revision(connection), start + 11)
            connection.rollback()
            self.assertEqual(self.head_revision(connection), start + 10)
        with open_connection(self.operator) as connection:
            orphan = str(uuid4())
            before = self.head_revision(connection)
            execute(connection, "SET FOREIGN_KEY_CHECKS=0")
            try:
                execute(connection, "START TRANSACTION")
                execute(
                    connection,
                    "INSERT INTO relation_participants VALUES(%s,2,'space','brane',%s)",
                    (orphan, identity.private_space_id),
                )
                self.assertEqual(self.head_revision(connection), before)
                execute(
                    connection,
                    "INSERT INTO relations(id,relation_type,source_event_id) VALUES(%s,%s,%s)",
                    (orphan, owner_kind, event),
                )
                self.assertEqual(self.head_revision(connection), before + 1)
            finally:
                connection.rollback()
                execute(connection, "SET FOREIGN_KEY_CHECKS=1")
            self.assertEqual(self.head_revision(connection), before)

    def test_old_snapshot_and_two_committed_writers_preserve_exact_head(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.database.statements import execute

        key = self.key()
        with open_connection(self.runtime) as connection:
            self.event(connection, key)
        ready = Barrier(2)

        def write():
            with open_connection(self.runtime) as connection:
                execute(connection, "START TRANSACTION")
                ready.wait(timeout=5)
                self.event(connection, key)
                connection.commit()

        with open_connection(self.runtime) as observer:
            execute(observer, "START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY")
            before = self.head(observer, key)
            with ThreadPoolExecutor(max_workers=2) as workers:
                tasks = [workers.submit(write) for _ in range(2)]
                for task in tasks:
                    task.result(timeout=10)
            self.assertEqual(self.head(observer, key), before)
            observer.rollback()
            self.assertEqual(self.head(observer, key), before + 2)

    def test_native_head_parts_preserve_full_keys_and_bulk_statement_revisions(self):
        import json
        from uuid import uuid4

        from branespace.data_layer.common.transactions.query_parts import statement
        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.database.statements import execute, rows
        from branespace.data_layer.mysql.governance.permissions.fact_revisions import (
            fact_revision_query_parts,
        )
        from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant

        key = self.key(capability_name='fixture.é😀:\x00"\\' + "x" * 4001)
        grant = ScopedPermissionGrant(**key)
        sql, parameters = statement(
            (fact_revision_query_parts(identity=True, grant=grant),),
            dialect="mysql",
            maximum_rows=2,
        )
        with open_connection(self.runtime) as connection:
            empty = {record["record_role"]: record for record in rows(connection, sql, parameters)}
            self.assertEqual(empty["retention_identity"]["retention_identity_revision"], 0)
            self.assertIsNone(empty["retention_grant"]["retention_grant_revision"])
            self.assertEqual(empty["retention_grant"]["retention_invalid_revision"], 0)
            payload = json.dumps(key)
            execute(
                connection,
                "INSERT INTO events(id,event_type,source,payload_json) VALUES"
                "(%s,'kernel.permission.scoped_granted','fixture',%s),"
                "(%s,'kernel.permission.scoped_revoked','fixture',%s)",
                (str(uuid4()), payload, str(uuid4()), payload),
            )
            acquired = {
                record["record_role"]: record for record in rows(connection, sql, parameters)
            }
            actual = acquired["retention_grant"]
            self.assertEqual(actual["retention_grant_revision"], 2)
            self.assertEqual({name: actual["retention_grant_" + name] for name in key}, key)
            self.projection(connection, key)
            other = self.key(capability_name="fixture.bulk.other")
            self.projection(connection, other)
            execute(connection, "UPDATE scoped_permission_grants SET granted_at=granted_at")
            self.assertEqual(self.head(connection, key), 4)
            self.assertEqual(self.head(connection, other), 2)

    def test_native_duplicate_selectors_invalidate_exactly_the_cold_reader_key(self):
        import json
        from dataclasses import asdict
        from uuid import uuid4

        from branespace.data_layer.common.transactions.query_parts import statement
        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.database.statements import execute, row, rows
        from branespace.data_layer.mysql.governance.permissions.fact_revisions import (
            fact_revision_query_parts,
        )
        from branespace.data_layer.mysql.governance.permissions.scoped import (
            GRANT_KEY,
            current_grant_query_parts,
            decode_current_grant_records,
        )
        from branespace.kernel.domain.governance.permissions import RiskClass
        from branespace.kernel.domain.governance.scoped_permissions import (
            SCOPED_PERMISSION_EVENT_SOURCE,
            ScopedPermissionGrant,
            scoped_authority_scope_digest,
        )
        from branespace.kernel.services.permissions.scoped_grants import (
            ScopedPermissionGrantService,
        )

        def read(connection, grant, known=None):
            sql, parameters = statement(
                (
                    fact_revision_query_parts(grant=grant),
                    current_grant_query_parts(grant, known_head=known),
                ),
                dialect="mysql",
                maximum_rows=2,
            )
            records = rows(connection, sql, parameters)
            witness = next(item for item in records if item["record_role"] == "retention_grant")
            return (
                witness["retention_grant_revision"],
                witness["retention_invalid_revision"],
            ), tuple(item for item in records if item["record_role"] == "operation_grant")

        for field in GRANT_KEY:
            authority_a = {"fixture": "duplicate-selector"}
            authority_b = (
                {"fixture": "duplicate-selector-b"}
                if field == "authority_scope_digest"
                else authority_a
            )
            a = dict(
                caller_plugin_id="fixture.duplicate." + field,
                capability_name="fixture.read",
                risk_class=RiskClass.HIGH,
                authority_scope_schema_id="fixture.scope.v1",
                authority_scope_digest=scoped_authority_scope_digest(authority_a),
            )
            b = a | {
                field: {
                    "caller_plugin_id": "fixture.duplicate.other",
                    "capability_name": "fixture.other",
                    "risk_class": RiskClass.LOW,
                    "authority_scope_schema_id": "fixture.other.v1",
                    "authority_scope_digest": scoped_authority_scope_digest(authority_b),
                }[field]
            }
            grants = tuple(ScopedPermissionGrant(**key) for key in (a, b))
            with self.provider().session() as session, session.transaction() as scope:
                permission = ScopedPermissionGrantService(
                    grants=session.scoped_permissions,
                    events=session.events,
                    transactions=session.transactions,
                )
                for grant, authority in zip(grants, (authority_a, authority_b), strict=True):
                    permission.grant_in_current_transaction(
                        **asdict(grant), authority_scope=authority, scope=scope, actor_id="fixture"
                    )
            with open_connection(self.runtime) as connection:
                before = tuple(read(connection, grant) for grant in grants)
                expected = tuple(
                    decode_current_grant_records(payload, grant)
                    for grant, (_, payload) in zip(grants, before, strict=True)
                )
                for first, last, escaped in (
                    (0, 1, False),
                    (1, 0, False),
                    (0, 0, True),
                    (0, 1, True),
                ):
                    with self.subTest(selector=field, first=first, last=last, escaped=escaped):
                        values = asdict(grants[last]) | {
                            "authority_scope": (authority_a, authority_b)[last]
                        }
                        selector_name = (
                            f'"\\u{ord(field[0]):04x}{field[1:]}"' if escaped else json.dumps(field)
                        )
                        raw = (
                            "{"
                            + json.dumps(field)
                            + ":"
                            + json.dumps(getattr(grants[first], field))
                            + ","
                            + ",".join(
                                (selector_name if key == field else json.dumps(key))
                                + ":"
                                + json.dumps(value)
                                for key, value in values.items()
                            )
                            + "}"
                        )
                        selected = row(
                            connection,
                            "SELECT JSON_UNQUOTE(JSON_EXTRACT(%s,%s)) AS selector",
                            (raw, "$." + field),
                        )["selector"]
                        self.assertEqual(selected, getattr(grants[last], field))
                        execute(connection, "START TRANSACTION")
                        try:
                            execute(
                                connection,
                                "INSERT INTO events(id,event_type,source,payload_json) "
                                "VALUES(%s,'kernel.permission.scoped_granted',%s,%s)",
                                (str(uuid4()), SCOPED_PERMISSION_EVENT_SOURCE, raw),
                            )
                            for index, grant in enumerate(grants):
                                cold_head, cold = read(connection, grant)
                                warm_head, warm = read(connection, grant, before[index][0])
                                self.assertEqual(cold_head, warm_head)
                                self.assertEqual(cold_head[1], before[index][0][1])
                                if index == last:
                                    self.assertEqual(cold_head[0], before[index][0][0] + 1)
                                    for payload in (cold, warm):
                                        with self.assertRaises(ValueError):
                                            decode_current_grant_records(payload, grant)
                                else:
                                    self.assertEqual(cold_head, before[index][0])
                                    self.assertEqual(
                                        decode_current_grant_records(cold, grant), expected[index]
                                    )
                                    self.assertEqual(warm, ())
                        finally:
                            execute(connection, "ROLLBACK")


class MySQLDisconnectTests(DisconnectContract, _MySQLAuthorizationFixture):
    pass
