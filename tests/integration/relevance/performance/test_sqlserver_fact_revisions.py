"""SQL Server native dependency heads, complete writer coverage and custody."""

import json
from contextlib import contextmanager
from dataclasses import asdict, replace
from uuid import uuid4

import pyodbc

from branespace.app.services.governance.identity.local import initialize_local_identity_in_session
from branespace.data_layer.common.transactions.query_parts import statement
from branespace.data_layer.sqlserver.database.connection import open_connection
from branespace.data_layer.sqlserver.database.statements import execute, row, rows
from branespace.data_layer.sqlserver.governance.permissions.fact_revisions import (
    fact_revision_query_parts,
)
from branespace.data_layer.sqlserver.governance.permissions.projection import coordinate_key
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture

_KEYS = (
    "caller_plugin_id",
    "capability_name",
    "risk_class",
    "authority_scope_schema_id",
    "authority_scope_digest",
)
_MATCH = " AND ".join(
    "CONVERT(varbinary(max)," + name + ")=CONVERT(varbinary(max),%(" + name + ")s)"
    for name in _KEYS
)


@contextmanager
def rollback(connection):
    execute(connection, "BEGIN TRANSACTION")
    try:
        yield
    finally:
        execute(connection, "IF @@TRANCOUNT>0 ROLLBACK TRANSACTION")


class SQLServerFactRevisionTests(SQLServerRestoreFixture):
    def test_existing_remote_source_rebuild_preserves_relation_delete_contract(self):
        from branespace.kernel.domain.substrate.connections import (
            CONNECTION_CREATED_EVENT_TYPE,
            CONNECTION_EVENT_SOURCE,
            ConnectionOrigin,
            connection_created_payload,
        )
        from tests.contract.tools.remote.test_custom_sources import source_record

        source = source_record()
        fields = {
            "connection_id": source.connection_id,
            "display_name": "Disposable relation consumer",
            "connection_type_id": source.content.payload["connection_type_id"],
            "declaring_plugin_id": "ai.fixture.connection",
            "connection_type_digest": source.content.payload["connection_type_declaration_digest"],
            "settings": {"endpoint": "https://fixture.invalid/"},
            "secret_refs": {},
        }
        with self.provider().session() as session, session.transaction() as scope:
            session.connections.create(**fields)
            event = session.events.append(
                event_type=CONNECTION_CREATED_EVENT_TYPE,
                source=CONNECTION_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=connection_created_payload(
                    **fields, origin=ConnectionOrigin("cli", "trusted_local_command")
                ),
            )
            source = replace(source, connection_created_event_id=event.id)
            session.remote_sources.create(scope=scope, source=source)
        with self.provider().session() as session, session.transaction() as scope:
            before = session.relations.get_relation(source.relation_id)
            self.assertIsNotNone(before)
            self.assertEqual(
                session.remote_sources.rebuild(scope=scope, source_brane_id=source.source_brane_id),
                source,
            )
            after = session.relations.get_relation(source.relation_id)
            self.assertEqual(replace(after, created_at=before.created_at), before)
            self.assertEqual(session.remote_sources.audit(source.source_brane_id), source)
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.remote_sources.get(source.source_brane_id), source)
            self.assertEqual(
                session.relations.get_relation(source.relation_id).participants,
                source.relation_participants,
            )

    def key(self, name=None):
        return ScopedPermissionGrant(
            name or "fixture." + uuid4().hex,
            "fixture.effect",
            "low",
            "fixture.scope.v1",
            "sha256:" + "a" * 64,
        )

    @staticmethod
    def values(key):
        return asdict(key) | {"risk_class": key.risk_class.value}

    def heads(self, connection, key=None):
        query, parameters = statement(
            (fact_revision_query_parts(identity=True, grant=key),),
            dialect="sqlserver",
            maximum_rows=2,
        )
        return {value["record_role"]: value for value in rows(connection, query, parameters)}

    def grant_revision(self, connection, key):
        value = self.heads(connection, key)["retention_grant"]
        if value["retention_grant_revision"] is not None:
            self.assertEqual(
                {name: value["retention_grant_" + name] for name in _KEYS}, self.values(key)
            )
        return value["retention_grant_revision"]

    def event(
        self, connection, payload, *, kind="kernel.permission.scoped_granted", source="fixture"
    ):
        event_id = str(uuid4())
        execute(
            connection,
            "INSERT INTO events(id,event_type,source,payload_json) VALUES(%(1)s,%(2)s,%(3)s,%(4)s)",
            (event_id, kind, source, payload if type(payload) is str else json.dumps(payload)),
        )
        return event_id

    def projection(self, connection, key):
        values = self.values(key)
        values.update(
            coordinate_key=coordinate_key(values[name] for name in _KEYS),
            caller_key=coordinate_key((key.caller_plugin_id,)),
            capability_key=coordinate_key((key.capability_name,)),
            scope_key=coordinate_key(values[name] for name in _KEYS[:3]),
        )
        execute(
            connection,
            "INSERT INTO scoped_permission_grants(coordinate_key,caller_key,capability_key,scope_key,"
            + ",".join(_KEYS)
            + ",authority_scope_json,granted_at,status) VALUES("
            "%(coordinate_key)s,%(caller_key)s,%(capability_key)s,%(scope_key)s,"
            + ",".join("%(" + name + ")s" for name in _KEYS)
            + ",'{}','2000-01-01T00:00:00.000Z','active')",
            values,
        )

    def test_preparation_payload_batch_preserves_native_bounds_and_runtime_filter(self):
        from tests.unit.substrate.storage.resources.test_preparation_reader import (
            verify_native_preparation_batch,
        )

        verify_native_preparation_batch(self, self.configuration_provider())

    def test_grant_old_new_tombstones_unrelated_keys_and_malformed_long_events(self):
        first, other = self.key(), self.key()
        with open_connection(self.runtime) as connection:
            self.assertIsNone(self.grant_revision(connection, first))
            self.event(connection, self.values(first))
            self.assertEqual(self.grant_revision(connection, first), 1)
            self.projection(connection, first)
            self.assertEqual(self.grant_revision(connection, first), 2)
            self.event(connection, self.values(other))
            self.assertEqual(self.grant_revision(connection, first), 2)
            execute(
                connection,
                "UPDATE scoped_permission_grants SET granted_by='changed' WHERE " + _MATCH,
                self.values(first),
            )
            self.assertEqual(self.grant_revision(connection, first), 3)
            changed = replace(first, caller_plugin_id="fixture.changed." + uuid4().hex)
            # Deliberately keep the old projection index: heads derive from full
            # selectors even when an admitted direct writer corrupts that index.
            execute(
                connection,
                "UPDATE scoped_permission_grants SET caller_plugin_id=%(changed)s WHERE " + _MATCH,
                self.values(first) | {"changed": changed.caller_plugin_id},
            )
            self.assertEqual(self.grant_revision(connection, first), 4)
            self.assertEqual(self.grant_revision(connection, changed), 1)
            execute(
                connection,
                "DELETE FROM scoped_permission_grants WHERE " + _MATCH,
                self.values(changed),
            )
            tombstone = self.grant_revision(connection, changed)
            self.projection(connection, changed)
            self.assertEqual(self.grant_revision(connection, changed), tombstone + 1)
            before = self.heads(connection, first)["retention_grant"]
            self.event(connection, self.values(first) | {"caller_plugin_id": 42})
            duplicate = json.dumps(self.values(first))[:-1] + ',"caller_plugin_id":"duplicate"}'
            self.event(connection, duplicate)
            after = self.heads(connection, first)["retention_grant"]
            self.assertEqual(after["retention_grant_revision"], before["retention_grant_revision"])
            self.assertEqual(
                after["retention_invalid_revision"], before["retention_invalid_revision"] + 2
            )
            long = self.key("fixture." + "ż𝄞\\/" * 5000)
            self.event(connection, self.values(long), source="wrong.source")
            self.assertEqual(self.grant_revision(connection, long), 1)
            self.event(connection, self.values(long), source="another.source")
            self.assertEqual(self.grant_revision(connection, long), 2)

    def test_identity_complete_candidates_cascade_bulk_delete_output_and_rollback(self):
        with self.provider().session() as session, session.transaction() as scope:
            identity = initialize_local_identity_in_session(session, scope=scope)
        with open_connection(self.runtime) as connection:

            def revision():
                return self.heads(connection)["retention_identity"]["retention_identity_revision"]

            before = revision()
            self.event(connection, {}, kind="fixture.unrelated")
            unrelated = str(uuid4())
            execute(
                connection,
                "INSERT INTO relations(id,relation_type,source_event_id) "
                "VALUES(%(1)s,'kernel.identity.owns_private_space.v1',%(2)s)",
                (unrelated, identity.source_event_id),
            )
            execute(
                connection,
                "INSERT INTO relation_participants(relation_id,position,role,target_type,target_id) "
                "VALUES(%(1)s,3,'space','brane',%(2)s)",
                (unrelated, identity.private_space_id),
            )
            self.assertEqual(revision(), before)
            for query, parameters in (
                ("UPDATE local_identity_bindings SET source_event_id=source_event_id", None),
                (
                    "UPDATE branes SET created_at=created_at WHERE id=%(1)s",
                    (identity.principal_id,),
                ),
                (
                    "UPDATE branes SET brane_type=brane_type WHERE id=%(1)s",
                    (identity.private_space_id,),
                ),
                (
                    "UPDATE relations SET weight=0.5 WHERE id=%(1)s",
                    (identity.ownership_relation_id,),
                ),
                (
                    "UPDATE relation_participants SET role='changed' WHERE relation_id=%(1)s AND position=1",
                    (identity.ownership_relation_id,),
                ),
            ):
                with self.subTest(query=query), rollback(connection):
                    execute(connection, query, parameters)
                    self.assertGreater(revision(), before)
                self.assertEqual(revision(), before)
            candidates = (str(uuid4()), str(uuid4()))
            for candidate in candidates:
                execute(
                    connection,
                    "INSERT INTO relations(id,relation_type,source_event_id) VALUES(%(1)s,'fixture.other',%(2)s)",
                    (candidate, identity.source_event_id),
                )
                execute(
                    connection,
                    "INSERT INTO relation_participants(relation_id,position,role,target_type,target_id) "
                    "VALUES(%(1)s,2,'space','brane',%(2)s)",
                    (candidate, identity.private_space_id),
                )
            self.assertEqual(revision(), before)
            with rollback(connection):
                execute(
                    connection,
                    "UPDATE relations SET relation_type='kernel.identity.owns_private_space.v1' "
                    "WHERE id IN (%(1)s,%(2)s)",
                    candidates,
                )
                candidate_head = revision()
                self.assertGreater(candidate_head, before)
                deleted = rows(
                    connection,
                    "DECLARE @deleted TABLE(id nvarchar(512)); "
                    "DELETE FROM relations OUTPUT deleted.id INTO @deleted "
                    "WHERE id IN (%(1)s,%(2)s); SELECT id FROM @deleted",
                    candidates,
                )
                self.assertEqual({value["id"] for value in deleted}, set(candidates))
                self.assertGreater(revision(), candidate_head)
                self.assertEqual(
                    row(
                        connection,
                        "SELECT COUNT_BIG(*) AS total FROM relation_participants WHERE relation_id IN (%(1)s,%(2)s)",
                        candidates,
                    )["total"],
                    0,
                )
            self.assertEqual(revision(), before)
            self.assertEqual(
                row(
                    connection,
                    "SELECT COUNT_BIG(*) AS total FROM relations WHERE id IN (%(1)s,%(2)s)",
                    candidates,
                )["total"],
                2,
            )
            # Ordinary position-three ownership deletion is unrelated too.
            self.assertEqual(
                execute(connection, "DELETE FROM relations WHERE id=%(1)s", (unrelated,)), 1
            )
            self.assertEqual(revision(), before)
            self.event(
                connection, {}, kind="kernel.identity.local_initialized.v1", source="wrong.source"
            )
            self.assertGreater(revision(), before)

    def test_runtime_protection_missing_heads_collision_and_overflow(self):
        key = self.key()
        with open_connection(self.runtime) as connection:
            self.event(connection, self.values(key))
            self.projection(connection, key)
            for table in (
                "local_identity_fact_state",
                "scoped_grant_fact_state",
                "scoped_grant_invalid_state",
            ):
                with (
                    self.subTest(table=table),
                    rollback(connection),
                    self.assertRaises(pyodbc.Error),
                ):
                    execute(connection, "UPDATE " + table + " SET revision=revision+1")
        with open_connection(self.operator) as connection:
            before = self.grant_revision(connection, key)
            with rollback(connection):
                execute(
                    connection,
                    "DELETE FROM scoped_grant_fact_state WHERE " + _MATCH,
                    self.values(key),
                )
                with self.assertRaises(pyodbc.Error):
                    execute(
                        connection,
                        "UPDATE scoped_permission_grants SET granted_by='changed' WHERE " + _MATCH,
                        self.values(key),
                    )
            self.assertEqual(self.grant_revision(connection, key), before)
            with rollback(connection):
                execute(
                    connection,
                    "DELETE FROM scoped_grant_fact_state WHERE " + _MATCH,
                    self.values(key),
                )
                with self.assertRaises(pyodbc.Error):
                    self.event(connection, self.values(key))
            with rollback(connection):
                execute(
                    connection,
                    "UPDATE scoped_grant_fact_state SET caller_plugin_id='collision' WHERE "
                    + _MATCH,
                    self.values(key),
                )
                with self.assertRaises(pyodbc.Error):
                    self.event(connection, self.values(key))
            with rollback(connection):
                execute(
                    connection,
                    "UPDATE scoped_grant_fact_state SET revision=9223372036854775807 WHERE "
                    + _MATCH,
                    self.values(key),
                )
                with self.assertRaises(pyodbc.Error):
                    self.event(connection, self.values(key))
            with rollback(connection):
                execute(
                    connection, "UPDATE scoped_grant_invalid_state SET revision=9223372036854775807"
                )
                with self.assertRaises(pyodbc.Error):
                    self.event(connection, {})
            with rollback(connection):
                execute(connection, "DELETE FROM scoped_grant_invalid_state")
                with self.assertRaises(pyodbc.Error):
                    self.event(connection, {})
            with rollback(connection):
                execute(connection, "DELETE FROM scoped_grant_invalid_state")
                with self.assertRaises(pyodbc.Error):
                    self.event(connection, self.values(key))
            with rollback(connection):
                execute(connection, "DELETE FROM scoped_grant_invalid_state")
                with self.assertRaises(pyodbc.Error):
                    execute(
                        connection,
                        "UPDATE scoped_permission_grants SET granted_by='changed' WHERE " + _MATCH,
                        self.values(key),
                    )
            with rollback(connection):
                execute(connection, "DELETE FROM local_identity_fact_state")
                with self.assertRaises(pyodbc.Error):
                    self.event(connection, {}, kind="kernel.identity.local_initialized.v1")

    @staticmethod
    def setting_coordinate(plugin):
        from branespace.data_layer.sqlserver.extensions.settings import _coordinate
        from branespace.data_layer.sqlserver.substrate.settings import _key

        coordinate = _coordinate(plugin)
        return _key(coordinate), _key(coordinate[:2]), _key((coordinate[0], coordinate[2]))

    @staticmethod
    def setting_value(label):
        from branespace.data_layer.sqlserver.substrate.settings import encode

        return encode(
            {
                "revision": str(uuid4()),
                "plugin_version": "1.0.0",
                "manifest_digest": "sha256:" + "a" * 64,
                "settings": {"label": label},
            }
        )

    def setting_head(self, connection, plugin):
        records = rows(
            connection,
            "SELECT revision FROM settings_fact_state WHERE coordinate_key=%(1)s",
            (self.setting_coordinate(plugin)[0],),
        )
        self.assertLessEqual(len(records), 1)
        return None if not records else records[0]["revision"]

    def write_setting(self, provider, plugin, label):
        value = json.loads(self.setting_value(label))
        with provider.session() as session, session.transaction():
            session.settings.upsert(plugin_id=plugin, **value)

    @staticmethod
    def read_setting(provider, plugin):
        with provider.session(readonly=True) as session, session.read_snapshot():
            return session.settings.get(plugin_id=plugin)

    @contextmanager
    def setting_reads(self):
        from collections import Counter
        from unittest.mock import patch

        from branespace.data_layer.sqlserver.extensions import settings as typed
        from branespace.data_layer.sqlserver.substrate import settings as physical

        counts = Counter()
        head, payload = typed.row, physical.row

        def read_head(*args, **kwargs):
            result = head(*args, **kwargs)
            counts["head_queries"] += 1
            counts["head_rows"] += result is not None
            return result

        def read_payload(*args, **kwargs):
            result = payload(*args, **kwargs)
            counts["payload_queries"] += 1
            counts["payload_rows"] += result is not None
            if result is not None:
                counts["payload_bytes"] += len(result["value_json"].encode("utf-8"))
            return result

        with patch.object(typed, "row", read_head), patch.object(physical, "row", read_payload):
            yield counts

    def test_settings_physical_old_new_keys_tombstones_and_malformed_rows(self):
        first, second = "fixture.a" + uuid4().hex, "fixture.b" + uuid4().hex
        provider = self.provider(self.enroll())
        self.write_setting(provider, first, "A")
        original = self.read_setting(provider, first)
        self.assertIsNone(self.read_setting(provider, second))
        old, old_scope, old_document = self.setting_coordinate(first)
        new, new_scope, new_document = self.setting_coordinate(second)
        with open_connection(self.runtime) as connection:
            self.assertEqual(self.setting_head(connection, first), 1)
            self.assertIsNone(self.setting_head(connection, second))
            # This adapter has always forbidden replacing a physical identity.
            # Preserve that guard and prove neither retained key changes.
            with self.assertRaises(pyodbc.Error):
                execute(
                    connection,
                    "UPDATE settings SET coordinate_key=%(1)s WHERE coordinate_key=%(2)s",
                    (new, old),
                )
            self.assertEqual(self.setting_head(connection, first), 1)
            self.assertIsNone(self.setting_head(connection, second))
        self.assertEqual(self.read_setting(provider, first), original)
        self.assertIsNone(self.read_setting(provider, second))
        with open_connection(self.runtime) as connection:
            # Corrupt decoded selectors while retaining the actual physical key.
            execute(
                connection,
                "UPDATE settings SET scope_id=%(1)s,scope_key=%(2)s,document_key=%(3)s "
                "WHERE coordinate_key=%(4)s",
                (second, new_scope, new_document, old),
            )
            self.assertEqual(self.setting_head(connection, first), 2)
            self.assertIsNone(self.setting_head(connection, second))
        with self.assertRaises(ValueError):
            self.read_setting(provider, first)
        self.assertIsNone(self.read_setting(provider, second))
        with open_connection(self.runtime) as connection:
            execute(
                connection,
                "UPDATE settings SET scope_id=%(1)s,scope_key=%(2)s,document_key=%(3)s,"
                "value_json=%(4)s WHERE coordinate_key=%(5)s",
                (first, old_scope, old_document, self.setting_value("repaired"), old),
            )
        self.assertEqual(self.read_setting(provider, first).settings["label"], "repaired")
        with open_connection(self.runtime) as connection:
            execute(connection, "DELETE FROM settings WHERE coordinate_key=%(1)s", (old,))
            self.assertEqual(self.setting_head(connection, first), 4)
        self.write_setting(provider, second, "B")
        self.assertIsNone(self.read_setting(provider, first))
        self.assertEqual(self.read_setting(provider, second).settings["label"], "B")
        with open_connection(self.runtime) as connection:
            self.assertEqual(self.setting_head(connection, second), 1)
            execute(connection, "DELETE FROM settings WHERE coordinate_key=%(1)s", (new,))
            tombstone = self.setting_head(connection, second)
            self.assertEqual(tombstone, 2)
        self.assertIsNone(self.read_setting(provider, second))
        self.write_setting(provider, second, "recreated")
        self.assertEqual(self.read_setting(provider, second).settings["label"], "recreated")
        with open_connection(self.runtime) as connection:
            self.assertEqual(self.setting_head(connection, second), tombstone + 1)
            self.assertEqual(self.setting_head(connection, first), 4)

    def test_settings_protected_heads_missing_state_and_overflow_reject_source_mutations(self):
        plugin = "fixture.p" + uuid4().hex
        self.write_setting(self.provider(), plugin, "before")
        key = self.setting_coordinate(plugin)[0]
        with open_connection(self.runtime) as connection:
            before = self.setting_head(connection, plugin)
            for query in (
                "UPDATE settings_fact_state SET revision=revision+1",
                "DELETE FROM settings_fact_state",
                "INSERT INTO settings_fact_state VALUES(HASHBYTES('SHA2_256','forbidden'),1)",
                "TRUNCATE TABLE settings_fact_state",
            ):
                with (
                    self.subTest(query=query),
                    rollback(connection),
                    self.assertRaises(pyodbc.Error),
                ):
                    execute(connection, query)
            self.assertEqual(self.setting_head(connection, plugin), before)
        with open_connection(self.operator) as connection:
            source = row(
                connection, "SELECT value_json FROM settings WHERE coordinate_key=%(1)s", (key,)
            )
            for damage in (
                "DELETE FROM settings_fact_state WHERE coordinate_key=%(1)s",
                "UPDATE settings_fact_state SET revision=9223372036854775807 WHERE coordinate_key=%(1)s",
            ):
                for mutation in (
                    "UPDATE settings SET value_json='{}' WHERE coordinate_key=%(1)s",
                    "DELETE FROM settings WHERE coordinate_key=%(1)s",
                ):
                    with self.subTest(damage=damage, mutation=mutation), rollback(connection):
                        execute(connection, damage, (key,))
                        with self.assertRaises(pyodbc.Error):
                            execute(connection, mutation, (key,))
                        self.assertEqual(
                            row(
                                connection,
                                "SELECT value_json FROM settings WHERE coordinate_key=%(1)s",
                                (key,),
                            ),
                            source,
                        )
                    self.assertEqual(self.setting_head(connection, plugin), before)

    def test_settings_warm_owner_cross_facet_independent_writer_and_unrelated_plugin(self):
        plugin, unrelated = "fixture.p" + uuid4().hex, "fixture.q" + uuid4().hex
        history = self.enroll()
        selected, configuration = self.provider(history), self.configuration_provider(history)
        self.assertIs(selected.connections, configuration.connections)
        self.write_setting(selected, plugin, "A")
        with self.setting_reads() as cold:
            first = self.read_setting(selected, plugin)
        self.assertEqual(
            (
                cold["payload_queries"],
                cold["payload_rows"],
                cold["head_queries"],
                cold["head_rows"],
            ),
            (1, 1, 1, 1),
        )
        self.assertGreater(cold["payload_bytes"], 0)
        with self.setting_reads() as warm:
            self.assertEqual(self.read_setting(configuration, plugin), first)
        self.assertEqual(
            (warm["payload_queries"], warm["head_queries"], warm["head_rows"]), (0, 1, 1)
        )
        with configuration.session() as session, session.transaction():
            for index in range(16):
                session.settings.upsert(
                    plugin_id=unrelated, **json.loads(self.setting_value(str(index)))
                )
        with self.setting_reads() as isolated:
            self.assertEqual(self.read_setting(selected, plugin), first)
        self.assertEqual((isolated["payload_queries"], isolated["head_queries"]), (0, 1))
        key = self.setting_coordinate(plugin)[0]
        with open_connection(self.runtime) as connection:
            execute(
                connection,
                "UPDATE settings SET value_json=%(1)s WHERE coordinate_key=%(2)s",
                (self.setting_value("independent"), key),
            )
        with self.setting_reads() as changed:
            current = self.read_setting(configuration, plugin)
        self.assertEqual(current.settings["label"], "independent")
        self.assertEqual((changed["payload_queries"], changed["head_queries"]), (1, 1))
        with self.setting_reads() as warm:
            self.assertEqual(self.read_setting(selected, plugin), current)
        self.assertEqual((warm["payload_queries"], warm["head_queries"]), (0, 1))
        with open_connection(self.runtime) as connection:
            execute(connection, "DELETE FROM settings WHERE coordinate_key=%(1)s", (key,))
        with self.setting_reads() as absent:
            self.assertIsNone(self.read_setting(selected, plugin))
            self.assertIsNone(self.read_setting(configuration, plugin))
        self.assertEqual((absent["payload_queries"], absent["head_queries"]), (0, 2))
        self.write_setting(configuration, plugin, "recreated")
        self.assertEqual(self.read_setting(selected, plugin).settings["label"], "recreated")
        with open_connection(self.operator) as connection:
            execute(
                connection, "DELETE FROM settings_fact_state WHERE coordinate_key=%(1)s", (key,)
            )
        with self.setting_reads() as missing, self.assertRaises(ValueError):
            self.read_setting(configuration, plugin)
        self.assertEqual((missing["payload_queries"], missing["head_queries"]), (0, 1))
        self.assertEqual(self.native.connections.state().active, 0)

    def test_fact_heads_preserve_old_snapshot_two_writers_and_savepoint_rollback(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        grant = self.key()
        plugin = "fixture.concurrent.p" + uuid4().hex
        self.write_setting(self.provider(), plugin, "initial")
        key = self.setting_coordinate(plugin)[0]
        with open_connection(self.runtime) as connection:
            self.event(connection, self.values(grant))
            before = (self.grant_revision(connection, grant), self.setting_head(connection, plugin))
        with open_connection(self.runtime) as snapshot:
            execute(snapshot, "SET TRANSACTION ISOLATION LEVEL SNAPSHOT")
            execute(snapshot, "BEGIN TRANSACTION")
            self.assertEqual(
                (self.grant_revision(snapshot, grant), self.setting_head(snapshot, plugin)), before
            )
            start = Barrier(2)

            def mutate(index):
                with open_connection(self.runtime) as writer:
                    start.wait(timeout=10)
                    execute(writer, "BEGIN TRANSACTION")
                    try:
                        self.event(writer, self.values(grant))
                        execute(
                            writer,
                            "UPDATE settings SET value_json=%(1)s WHERE coordinate_key=%(2)s",
                            (self.setting_value(str(index)), key),
                        )
                        execute(writer, "COMMIT TRANSACTION")
                    except BaseException:
                        execute(writer, "IF @@TRANCOUNT>0 ROLLBACK TRANSACTION")
                        raise

            with ThreadPoolExecutor(max_workers=2) as writers:
                self.assertEqual(list(writers.map(mutate, (1, 2))), [None, None])
            self.assertEqual(
                (self.grant_revision(snapshot, grant), self.setting_head(snapshot, plugin)), before
            )
            execute(snapshot, "ROLLBACK TRANSACTION")
        with open_connection(self.runtime) as connection:
            current = (before[0] + 2, before[1] + 2)
            self.assertEqual(
                (self.grant_revision(connection, grant), self.setting_head(connection, plugin)),
                current,
            )
            with rollback(connection):
                execute(connection, "SAVE TRANSACTION fact_heads")
                self.event(connection, self.values(grant))
                execute(connection, "DELETE FROM settings WHERE coordinate_key=%(1)s", (key,))
                self.assertEqual(
                    (self.grant_revision(connection, grant), self.setting_head(connection, plugin)),
                    (current[0] + 1, current[1] + 1),
                )
                execute(connection, "ROLLBACK TRANSACTION fact_heads")
                self.assertEqual(
                    (self.grant_revision(connection, grant), self.setting_head(connection, plugin)),
                    current,
                )

    def test_caught_immutable_vector_failure_cannot_commit_the_forbidden_update(self):
        from branespace.kernel.ports.substrate.transactions import (
            TransactionRollbackOutcomeUnknownError,
        )

        key = "sha256:" + uuid4().hex * 2
        with open_connection(self.runtime) as connection:
            execute(
                connection,
                "INSERT INTO relevance_vector_spaces VALUES "
                "(%(key)s,'fixture.original','fixture.plugin',%(artifact)s,'fixture.model',"
                "'immutable','fixture.revision',3,'fixture.query','fixture.document','none')",
                {"key": key, "artifact": "sha256:" + "a" * 64},
            )
        try:
            with (
                self.assertRaises(TransactionRollbackOutcomeUnknownError),
                self.provider().session() as session,
                session.transaction() as scope,
            ):
                with self.assertRaises(pyodbc.Error):
                    execute(
                        session._connection,
                        "UPDATE relevance_vector_spaces SET provider_id='fixture.changed' "
                        "WHERE space_digest=%(1)s",
                        (key,),
                    )
                self.assertEqual(
                    row(session._connection, "SELECT XACT_STATE() AS state,@@TRANCOUNT AS depth"),
                    {"state": 0, "depth": 0},
                )
            self.assertEqual(scope.outcome, "unknown")
            with open_connection(self.runtime) as connection:
                self.assertEqual(
                    row(
                        connection,
                        "SELECT provider_id FROM relevance_vector_spaces WHERE space_digest=%(1)s",
                        (key,),
                    ),
                    {"provider_id": "fixture.original"},
                )
        finally:
            with open_connection(self.runtime) as connection:
                execute(
                    connection,
                    "DELETE FROM relevance_vector_spaces WHERE space_digest=%(1)s",
                    (key,),
                )

    def test_caught_invalidation_failures_cannot_commit_any_source_family(self):
        from branespace.kernel.ports.substrate.transactions import (
            TransactionRollbackOutcomeUnknownError,
        )
        from tests.integration.relevance.performance.message_cardinality import (
            verify_native_projection,
        )

        verify_native_projection(
            self,
            dialect="sqlserver",
            runtime=lambda: open_connection(self.runtime),
            operator=lambda: open_connection(self.operator),
        )
        provider = self.provider()
        plugin = "fixture.abort.p" + uuid4().hex
        self.write_setting(provider, plugin, "before")
        setting_key = self.setting_coordinate(plugin)[0]
        grant = self.key()
        with open_connection(self.runtime) as connection:
            self.event(connection, self.values(grant))
            self.projection(connection, grant)
        with provider.session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)

        def snapshot():
            with open_connection(self.operator) as connection:
                return (
                    row(connection, "SELECT COUNT_BIG(*) AS n,MAX(sequence) AS tail FROM events"),
                    row(
                        connection,
                        "SELECT value_json,updated_at FROM settings WHERE coordinate_key=%(1)s",
                        (setting_key,),
                    ),
                    rows(
                        connection,
                        "SELECT message_id,eligible FROM conversation_relevance_messages ORDER BY message_id",
                    ),
                    row(
                        connection,
                        "SELECT granted_by FROM scoped_permission_grants WHERE " + _MATCH,
                        self.values(grant),
                    ),
                )

        def mutate(session, family):
            if family == "settings":
                session.settings.upsert(
                    plugin_id=plugin, **json.loads(self.setting_value("attempt"))
                )
            elif family == "message":
                execute(
                    session._connection,
                    "UPDATE conversation_relevance_messages SET eligible=1-eligible",
                )
            elif family == "grant":
                execute(
                    session._connection,
                    "UPDATE scoped_permission_grants SET granted_by='attempt' WHERE " + _MATCH,
                    self.values(grant),
                )
            else:
                event_type = {
                    "identity": "kernel.identity.local_initialized.v1",
                    "invalid": "kernel.permission.scoped_granted",
                    "clock": "fixture.clock.failure",
                }[family]
                session.events.append(
                    event_type=event_type, source="fixture", actor_id=None, payload={}
                )

        cases = (
            ("settings", "settings_fact_state", "revision", "coordinate_key=%(1)s", (setting_key,)),
            ("message", "conversation_relevance_state", "projection_revision", "singleton=1", None),
            ("grant", "scoped_grant_fact_state", "revision", _MATCH, self.values(grant)),
            ("identity", "local_identity_fact_state", "revision", "singleton=1", None),
            ("invalid", "scoped_grant_invalid_state", "revision", "singleton=1", None),
            ("clock", "sqlserver_storage_changes", "revision", "singleton=1", None),
        )
        for family, table, column, predicate, parameters in cases:
            for damage in ("missing", "overflow"):
                with self.subTest(family=family, damage=damage):
                    before = snapshot()
                    with open_connection(self.operator) as connection:
                        original = row(
                            connection, "SELECT * FROM " + table + " WHERE " + predicate, parameters
                        )
                        execute(
                            connection,
                            (
                                "DELETE FROM " + table + " WHERE " + predicate
                                if damage == "missing"
                                else "UPDATE "
                                + table
                                + " SET "
                                + column
                                + "=9223372036854775807 WHERE "
                                + predicate
                            ),
                            parameters,
                        )
                    scope = None
                    try:
                        # Swallowing the native error must not permit owner commit.
                        # SQL Server ended this transaction; preserve the owner's
                        # conservative unknown outcome rather than inventing proof.
                        with (
                            self.assertRaises(TransactionRollbackOutcomeUnknownError),
                            provider.session() as session,
                            session.transaction() as scope,
                        ):
                            with self.assertRaises(pyodbc.Error):
                                mutate(session, family)
                            self.assertEqual(
                                row(
                                    session._connection,
                                    "SELECT XACT_STATE() AS state,@@TRANCOUNT AS depth",
                                ),
                                {"state": 0, "depth": 0},
                            )
                        self.assertEqual(scope.outcome, "unknown")
                        self.assertEqual(snapshot(), before)
                    finally:
                        with open_connection(self.operator) as connection:
                            execute(
                                connection,
                                "DELETE FROM " + table + " WHERE " + predicate,
                                parameters,
                            )
                            columns = tuple(original)
                            execute(
                                connection,
                                "INSERT INTO "
                                + table
                                + " ("
                                + ",".join(columns)
                                + ") VALUES ("
                                + ",".join(
                                    "%(" + str(index) + ")s" for index in range(len(columns))
                                )
                                + ")",
                                {str(index): original[name] for index, name in enumerate(columns)},
                            )


def verify_archived_fact_heads(test, *, restore):
    """Round-trip populated head projections and their future native writers."""
    from uuid import uuid4

    from branespace.data_layer.sqlserver.database.connection import open_connection
    from branespace.data_layer.sqlserver.database.statements import execute, row
    from branespace.data_layer.sqlserver.substrate.settings import _key

    coordinate = ("fixture", "archive", "heads")
    selector = json.dumps(
        {
            "caller_plugin_id": "fixture.archive",
            "capability_name": "fixture.effect",
            "risk_class": "low",
            "authority_scope_schema_id": "fixture.scope.v1",
            "authority_scope_digest": "sha256:" + "a" * 64,
        }
    )
    query = (
        "SELECT (SELECT revision FROM local_identity_fact_state) AS identity_revision,"
        "(SELECT revision FROM scoped_grant_fact_state) AS grant_revision,"
        "(SELECT revision FROM scoped_grant_invalid_state) AS invalid_revision,"
        "(SELECT revision FROM settings_fact_state WHERE coordinate_key=%(1)s) AS settings_revision"
    )

    def events(connection):
        for kind, payload in (
            ("kernel.permission.scoped_granted", selector),
            ("kernel.permission.scoped_revoked", "{}"),
            ("kernel.identity.local_initialized.v1", "{}"),
        ):
            execute(
                connection,
                "INSERT INTO events(id,event_type,source,payload_json) VALUES(%(1)s,%(2)s,'fixture',%(3)s)",
                (str(uuid4()), kind, payload),
            )

    with open_connection(test.runtime) as connection:
        events(connection)
        execute(
            connection,
            "INSERT INTO settings(coordinate_key,scope_key,document_key,scope_type,scope_id,"
            "setting_key,value_json) VALUES(%(1)s,%(2)s,%(3)s,%(4)s,%(5)s,%(6)s,'0')",
            (
                _key(coordinate),
                _key(coordinate[:2]),
                _key((coordinate[0], coordinate[2])),
                *coordinate,
            ),
        )
        before = row(connection, query, (_key(coordinate),))

    def change():
        with open_connection(test.operator) as connection:
            events(connection)
            execute(
                connection,
                "UPDATE settings SET value_json='1' WHERE coordinate_key=%(1)s",
                (_key(coordinate),),
            )
            test.assertEqual(
                row(connection, query, (_key(coordinate),)),
                {name: value + 1 for name, value in before.items()},
            )

    restore(before_restore=change)
    with open_connection(test.runtime) as connection:
        test.assertEqual(row(connection, query, (_key(coordinate),)), before)
        test.assertEqual(
            row(
                connection,
                "SELECT value_json FROM settings WHERE coordinate_key=%(1)s",
                (_key(coordinate),),
            ),
            {"value_json": "0"},
        )
        execute(connection, "BEGIN TRANSACTION")
        events(connection)
        execute(
            connection,
            "UPDATE settings SET value_json='2' WHERE coordinate_key=%(1)s",
            (_key(coordinate),),
        )
        test.assertEqual(
            row(connection, query, (_key(coordinate),)),
            {name: value + 1 for name, value in before.items()},
        )
        execute(connection, "ROLLBACK TRANSACTION")
        test.assertEqual(row(connection, query, (_key(coordinate),)), before)
