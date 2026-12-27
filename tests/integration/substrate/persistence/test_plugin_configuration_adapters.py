"""Plugin configuration parity against real SQLite and disposable PostgreSQL.

The PostgreSQL lane needs the same explicit private env-file path and loopback
port as test_conversation_storage. No credential values are emitted.
"""

from __future__ import annotations

import inspect
import os
import tempfile
import unittest
import uuid
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.extensions.plugin_settings.schema_current import (
    SQLitePluginSettingsSchemaCurrentReader,
)
from branespace.data_layer.sqlite.extensions.plugin_settings.store import (
    SQLitePluginSettingsStore,
)
from branespace.data_layer.sqlite.extensions.plugins.store import SQLitePluginLifecycleStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.plugin_settings import (
    PLUGIN_SETTINGS_EVENT_SOURCE,
    PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
    PluginSettingsSchemaArtifact,
    validate_plugin_settings_document,
)
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
    PluginLifecycleState,
    PluginLifecycleValidationError,
    PluginManifest,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.services.extensions.plugin_settings.service import (
    PluginSettingsRevisionConflictError,
    PluginSettingsSchemaDriftError,
    PluginSettingsService,
)
from branespace.kernel.services.extensions.plugins.lifecycle import PluginLifecycleService
from branespace.kernel.services.extensions.plugins.source_catalog import (
    SourcePluginDiscovery,
    SourcePluginRecord,
)
from tests.integration.substrate.persistence.test_conversation_storage import command_events
from tests.support.substrate.home import sqlite_schema_home
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED

PLUGIN = "ai.branespace.fixture.configuration"
DIGEST = "sha256:" + "a" * 64
SCHEMA = {
    "type": "object",
    "properties": {"mode": {"type": "string", "enum": ["local", "remote"]}},
    "required": ["mode"],
    "additionalProperties": False,
}
ARTIFACT = PluginSettingsSchemaArtifact(
    plugin_id=PLUGIN, plugin_version="1.0.0", manifest_digest=DIGEST, schema=SCHEMA
)


class PluginConfigurationContract:
    def test_current_activation_returns_latest_failure_and_exact_scope(self):
        with self.transactions.transaction():
            installed = self.lifecycle.install(
                plugin_id=PLUGIN,
                name="Fixture",
                version="1.0.0",
                source_root="/fixture",
                manifest_path="/fixture/plugin.json",
            )
            self.assertEqual(self.lifecycle.current_activation_facts()[0].lifecycle, installed)
            self.assertIsNone(self.lifecycle.current_activation_facts()[0].activation_event)
            payload = dict(
                plugin_id=PLUGIN,
                name="Fixture",
                version="1.0.0",
                manifest_path="/fixture/plugin.json",
                manifest_digest=DIGEST,
            )
            success = self.events.append(
                event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                source=PLUGIN_EVENT_SOURCE,
                actor_id=None,
                payload=payload,
            )
            self.assertEqual(self.lifecycle.current_activation_facts()[0].activation_event, success)
            failure = self.events.append(
                event_type=PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
                source=PLUGIN_EVENT_SOURCE,
                actor_id=None,
                payload=payload | {"failure_code": "fixture", "failure_detail": "Fixture failure"},
            )
            selected = self.lifecycle.current_activation_facts(
                plugin_ids=(PLUGIN, "ai.branespace.absent")
            )
            self.assertEqual(len(selected), 1)
            self.assertEqual(selected[0].activation_event, failure)
            self.assertEqual(self.lifecycle.current_activation_facts(plugin_ids=()), ())
            self.assertEqual(
                self.lifecycle.current_activation_facts(plugin_ids=("ai.branespace.absent",)), ()
            )

    def test_install_recovers_prior_canonical_activation_and_rollback_preserves_head(self):
        payload = dict(
            plugin_id=PLUGIN,
            name="Fixture",
            version="1.0.0",
            manifest_path="/fixture/plugin.json",
            manifest_digest=DIGEST,
        )
        with self.transactions.transaction():
            event = self.events.append(
                event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                source=PLUGIN_EVENT_SOURCE,
                actor_id=None,
                payload=payload,
            )
            self.lifecycle.install(
                plugin_id=PLUGIN,
                name="Fixture",
                version="1.0.0",
                source_root="/fixture",
                manifest_path="/fixture/plugin.json",
            )
            self.assertEqual(self.lifecycle.current_activation_facts()[0].activation_event, event)
        with self.assertRaisesRegex(RuntimeError, "rollback"), self.transactions.transaction():
            self.events.append(
                event_type=PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
                source=PLUGIN_EVENT_SOURCE,
                actor_id=None,
                payload=payload,
            )
            raise RuntimeError("rollback")
        self.assertEqual(self.lifecycle.current_activation_facts()[0].activation_event, event)

    def test_activation_projection_failure_rolls_back_event_even_if_caller_catches(self):
        module = inspect.getmodule(type(self.events))
        payload = dict(
            plugin_id=PLUGIN,
            name="Fixture",
            version="1.0.0",
            manifest_path="/fixture/plugin.json",
            manifest_digest=DIGEST,
        )
        with self.transactions.transaction():
            self.lifecycle.install(
                plugin_id=PLUGIN,
                name="Fixture",
                version="1.0.0",
                source_root="/fixture",
                manifest_path="/fixture/plugin.json",
            )
            before = self.events.head_sequence()
            with (
                patch.object(
                    module, "project_activation_event", side_effect=LookupError("fixture")
                ),
                self.assertRaises(LookupError),
            ):
                self.events.append(
                    event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                    source=PLUGIN_EVENT_SOURCE,
                    actor_id=None,
                    payload=payload,
                )
            self.assertEqual(self.events.head_sequence(), before)
            self.assertIsNone(self.lifecycle.current_activation_facts()[0].activation_event)

    def corrupt_settings_document(self, value):
        with self.transactions.transaction():
            self.connection.execute(
                "UPDATE settings SET value_json = "
                + self.parameter
                + " WHERE scope_id = "
                + self.parameter,
                (value, PLUGIN),
            )

    def lifecycle_service(self):
        return PluginLifecycleService(
            lifecycle=self.lifecycle, events=self.events, transactions=self.transactions
        )

    def settings_service(self):
        return PluginSettingsService(
            settings=self.settings, events=self.events, transactions=self.transactions
        )

    def save(self, *, mode="local", expected=None, artifact=ARTIFACT):
        return self.settings_service().replace(
            schema_artifact=artifact,
            document=validate_plugin_settings_document({"mode": mode}, SCHEMA),
            expected_revision=expected,
            actor_id="local.node.operator",
            current_schema_artifact=lambda: artifact,
        )

    def test_release_lifecycle_preserves_install_time_and_requires_reenable(self):
        service = self.lifecycle_service()
        installed = service.install_from_source_catalog(
            plugin_id=PLUGIN, source_catalog=_catalog(), actor_id="local.node.operator"
        )
        same = service.install_from_source_catalog_with_outcome(
            plugin_id=PLUGIN, source_catalog=_catalog(), actor_id="local.node.operator"
        )
        self.assertTrue(same.already_installed)
        self.assertEqual(same.record, installed)
        enabled = service.enable_plugin(plugin_id=PLUGIN, actor_id="local.node.operator")
        replacement = service.install_from_source_catalog_with_outcome(
            plugin_id=PLUGIN, source_catalog=_catalog(version="2.0.0"), actor_id=None
        )
        self.assertTrue(replacement.release_replaced)
        self.assertEqual(replacement.record.installed_at, installed.installed_at)
        self.assertGreater(replacement.record.updated_at, enabled.updated_at)
        self.assertEqual(replacement.record.state, PluginLifecycleState.INSTALLED)
        self.assertEqual(replacement.record.version, "2.0.0")
        self.assertEqual(self.lifecycle.get(PLUGIN), replacement.record)
        service.enable_plugin(plugin_id=PLUGIN, actor_id=None)
        service.disable_plugin(plugin_id=PLUGIN, actor_id=None)
        self.assertEqual(self.lifecycle.get(PLUGIN).state, PluginLifecycleState.DISABLED)
        self.assertEqual(
            [event.event_type for event in command_events(self.events)],
            [
                "kernel.plugin.installed",
                "kernel.plugin.enabled",
                "kernel.plugin.release.replaced",
                "kernel.plugin.enabled",
                "kernel.plugin.disabled",
            ],
        )

    def test_release_event_failure_rolls_back_projection(self):
        service = self.lifecycle_service()
        installed = service.install_from_source_catalog(
            plugin_id=PLUGIN, source_catalog=_catalog(), actor_id=None
        )
        with (
            patch.object(self.events, "append", side_effect=LookupError("injected")),
            self.assertRaises(LookupError),
        ):
            service.install_from_source_catalog(
                plugin_id=PLUGIN, source_catalog=_catalog(version="2.0.0"), actor_id=None
            )
        self.assertEqual(self.lifecycle.get(PLUGIN), installed)
        self.assertEqual(len(command_events(self.events)), 1)

    def test_lifecycle_invalid_fields_and_missing_row_do_not_write(self):
        values = dict(
            plugin_id=PLUGIN,
            name="Fixture",
            version="1.0.0",
            source_root="/fixture",
            manifest_path="/fixture/plugin.json",
        )
        with self.transactions.transaction():
            with self.assertRaisesRegex(PluginLifecycleValidationError, "not installed"):
                self.lifecycle.replace_release(**values)
            installed = self.lifecycle.install(**values)
            for field, invalid in (
                ("plugin_id", "invalid id"),
                ("name", " "),
                ("version", "latest"),
                ("source_root", ""),
                ("manifest_path", " padded "),
            ):
                with self.subTest(field=field), self.assertRaises(PluginLifecycleValidationError):
                    self.lifecycle.replace_release(**{**values, field: invalid})
        self.assertEqual(self.lifecycle.get(PLUGIN), installed)

    def test_settings_compare_and_set_release_identity_and_history(self):
        first = self.save()
        second = self.save(mode="remote", expected=first.revision)
        with self.assertRaises(PluginSettingsRevisionConflictError):
            self.save(expected=first.revision)
        new_artifact = replace(
            ARTIFACT, plugin_version="2.0.0", manifest_digest="sha256:" + "b" * 64
        )
        third = self.save(mode="remote", expected=second.revision, artifact=new_artifact)
        self.assertEqual(third.plugin_version, "2.0.0")
        self.assertEqual(third.manifest_digest, new_artifact.manifest_digest)
        self.assertNotEqual(third.revision, second.revision)
        self.assertEqual(third.created_at, first.created_at)
        self.assertEqual(self.settings.get(plugin_id=PLUGIN), third)
        history = tuple(self.settings.history(plugin_id=PLUGIN))
        self.assertEqual(
            [row.revision for row in history], [first.revision, second.revision, third.revision]
        )
        self.assertEqual([row.settings["mode"] for row in history], ["local", "remote", "remote"])
        self.assertEqual(len(command_events(self.events)), 3)

    def test_settings_schema_drift_and_failed_upsert_publish_nothing(self):
        first = self.save()
        with self.assertRaises(PluginSettingsSchemaDriftError):
            self.settings_service().replace(
                schema_artifact=ARTIFACT,
                document=validate_plugin_settings_document({"mode": "remote"}, SCHEMA),
                expected_revision=first.revision,
                actor_id=None,
                current_schema_artifact=lambda: None,
            )
        with (
            patch.object(self.settings, "upsert", side_effect=LookupError("injected")),
            self.assertRaises(LookupError),
        ):
            self.save(mode="remote", expected=first.revision)
        self.assertEqual(self.settings.get(plugin_id=PLUGIN), first)
        self.assertEqual(len(command_events(self.events)), 1)

    def test_history_rejects_fork_even_when_current_projection_is_valid(self):
        first = self.save()
        with self.transactions.transaction():
            self.events.append(
                event_type=PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
                source=PLUGIN_SETTINGS_EVENT_SOURCE,
                actor_id=None,
                payload={
                    "plugin_id": PLUGIN,
                    "plugin_version": "1.0.0",
                    "manifest_digest": DIGEST,
                    "previous_revision": None,
                    "settings": {"mode": "remote"},
                },
            )
        self.assertEqual(self.settings.get(plugin_id=PLUGIN), first)
        with self.assertRaisesRegex(ValueError, "history is invalid"):
            tuple(self.settings.history(plugin_id=PLUGIN))

    def test_history_rejects_wrong_event_source(self):
        with self.transactions.transaction():
            self.events.append(
                event_type=PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
                source="fixture.untrusted",
                actor_id=None,
                payload={
                    "plugin_id": PLUGIN,
                    "plugin_version": "1.0.0",
                    "manifest_digest": DIGEST,
                    "previous_revision": None,
                    "settings": {"mode": "local"},
                },
            )
        with self.assertRaisesRegex(ValueError, "history is invalid"):
            tuple(self.settings.history(plugin_id=PLUGIN))

    def test_settings_list_filters_namespace_and_validates_limit(self):
        self.save(artifact=replace(ARTIFACT, plugin_id="ai.branespace.z"))
        first = self.save(artifact=replace(ARTIFACT, plugin_id="ai.branespace.a"))
        self.assertEqual(self.settings.list(limit=1), (first,))
        for limit in (True, 0, -1, 1001, "1"):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                self.settings.list(limit=limit)

    def test_projection_duplicate_keys_are_rejected_instead_of_reinterpreted(self):
        self.save()
        # SQL accepts JSON with duplicate members; decoding must not select a
        # different revision according to a particular engine's JSON rules.
        value = (
            '{"revision":"first","revision":"second","plugin_version":"1.0.0",'
            '"manifest_digest":"' + DIGEST + '","settings":{"mode":"local"}}'
        )
        self.corrupt_settings_document(value)
        with self.assertRaisesRegex(ValueError, "valid JSON"):
            self.settings.get(plugin_id=PLUGIN)

    def test_schema_reader_uses_transaction_lifecycle_and_activation_facts(self):
        seen = []

        def resolve(**facts):
            seen.append(facts)
            return ARTIFACT

        reader = self.reader(resolve)
        self.assertIsNone(reader())
        with self.transactions.transaction():
            self.lifecycle.install(
                plugin_id=PLUGIN,
                name="Fixture",
                version="1.0.0",
                source_root="/fixture",
                manifest_path="/fixture/plugin.json",
            )
            self.events.append(
                event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                source=PLUGIN_EVENT_SOURCE,
                actor_id=None,
                payload={
                    "plugin_id": PLUGIN,
                    "name": "Fixture",
                    "version": "1.0.0",
                    "manifest_path": "/fixture/plugin.json",
                    "manifest_digest": DIGEST,
                },
            )
            self.assertEqual(reader(), ARTIFACT)
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0]["lifecycle_records"][0].plugin_id, PLUGIN)
        self.assertEqual(seen[0]["activation_events"][0].payload["plugin_id"], PLUGIN)
        self.assertIsNone(reader())


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OraclePluginConfigurationTests(PluginConfigurationContract, unittest.TestCase):
    def setUp(self):
        from tests.support.substrate.oracle_identity import initialize_fixture

        self.native = initialize_fixture(self)
        session = self.enterContext(self.native.session())
        self.connection, self.transactions, self.events = (
            session.connection,
            session.transactions,
            session.events,
        )
        self.lifecycle, self.settings = self.participants(self.connection, self.transactions)

    @staticmethod
    def participants(connection, transactions):
        from branespace.data_layer.oracle.extensions.plugins import OraclePluginLifecycleStore
        from branespace.data_layer.oracle.extensions.settings import OraclePluginSettingsStore

        return (
            OraclePluginLifecycleStore(connection, transactions),
            OraclePluginSettingsStore(connection, transactions),
        )

    def reader(self, resolver):
        from branespace.data_layer.oracle.extensions.settings import (
            OraclePluginSettingsSchemaCurrentReader,
        )

        return OraclePluginSettingsSchemaCurrentReader(
            connection=self.connection, transactions=self.transactions, resolver=resolver
        )

    def corrupt_settings_document(self, value):
        with self.transactions.transaction(), self.connection.cursor() as cursor:
            cursor.execute(
                "UPDATE settings SET value_json=:value WHERE DBMS_LOB.COMPARE(scope_id,:id)=0",
                value=value,
                id=PLUGIN,
            )

    def test_large_values_and_long_identifiers_preserve_exact_order_and_reopen(self):
        prefix = "a" * 40000
        identifiers = (prefix + "z", prefix + "aa", prefix + "a", "z")
        with self.transactions.transaction():
            for plugin_id in identifiers:
                self.lifecycle.install(
                    plugin_id=plugin_id,
                    name="東京🙂" * 12000,
                    version="1.0.0",
                    source_root="/" + "path" * 12000,
                    manifest_path="/fixture/plugin.json",
                )
        with self.native.session() as session:
            lifecycle, settings = self.participants(session.connection, session.transactions)
            self.assertEqual(
                [item.plugin_id for item in lifecycle.list_records(limit=2)],
                sorted(identifiers)[:2],
            )
            self.assertEqual(lifecycle.get(identifiers[0]).name, "東京🙂" * 12000)
        for plugin_id in identifiers:
            self.save(artifact=replace(ARTIFACT, plugin_id=plugin_id))
        self.assertEqual(
            [item.plugin_id for item in self.settings.list(limit=2)], sorted(identifiers)[:2]
        )
        self.assertEqual(len(tuple(self.settings.history(plugin_id=identifiers[0]))), 1)

    def test_settings_large_unicode_null_empty_and_nested_values_round_trip(self):
        schema = {
            "type": "object",
            "properties": {
                "large": {"type": "string"},
                "empty": {"type": "string"},
                "null": {"type": "null"},
                "flag": {"type": "boolean"},
                "nested": {"type": "array", "items": {"type": "integer"}},
            },
            "required": ["large", "empty", "null", "flag", "nested"],
            "additionalProperties": False,
        }
        artifact = replace(ARTIFACT, schema=schema)
        value = {
            "large": "東京🙂" * 17000,
            "empty": "",
            "null": None,
            "flag": True,
            "nested": [1, 42],
        }
        written = self.settings_service().replace(
            schema_artifact=artifact,
            document=validate_plugin_settings_document(value, schema),
            expected_revision=None,
            actor_id=None,
            current_schema_artifact=lambda: artifact,
        )
        with self.native.session() as session:
            _, settings = self.participants(session.connection, session.transactions)
            self.assertEqual(settings.get(plugin_id=PLUGIN), written)
            self.assertEqual(
                tuple(settings.history(plugin_id=PLUGIN))[0].settings, written.settings
            )

    def test_schema_reader_requires_own_snapshot_and_retains_it_across_another_commit(self):
        from branespace.data_layer.oracle.extensions.settings import (
            OraclePluginSettingsSchemaCurrentReader,
        )

        values = dict(
            plugin_id=PLUGIN,
            name="Fixture",
            version="1.0.0",
            source_root="/fixture",
            manifest_path="/fixture/plugin.json",
        )
        with self.transactions.transaction():
            self.lifecycle.install(**values)
        seen = []

        def resolve(**facts):
            seen.append(facts)
            return ARTIFACT

        reader = self.reader(resolve)
        with self.connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION READ ONLY")
        self.assertIsNone(reader())
        self.connection.rollback()
        with self.transactions.read_snapshot():
            self.assertEqual(reader(), ARTIFACT)
            with self.native.session() as other:
                lifecycle, _ = self.participants(other.connection, other.transactions)
                with other.transactions.transaction():
                    lifecycle.update_state(plugin_id=PLUGIN, state=PluginLifecycleState.ENABLED)
                foreign = OraclePluginSettingsSchemaCurrentReader(
                    connection=other.connection, transactions=self.transactions, resolver=resolve
                )
                self.assertIsNone(foreign())
            self.assertEqual(reader(), ARTIFACT)
        self.assertEqual(
            [f["lifecycle_records"][0].state for f in seen], [PluginLifecycleState.INSTALLED] * 2
        )
        self.assertEqual(self.lifecycle.get(PLUGIN).state, PluginLifecycleState.ENABLED)
        self.assertIsNone(reader())

    def test_forced_identifier_collision_refuses_read_and_replacement(self):
        values = dict(
            name="Fixture",
            version="1.0.0",
            source_root="/fixture",
            manifest_path="/fixture/plugin.json",
        )
        with patch(
            "branespace.data_layer.oracle.extensions.plugins._plugin_key", return_value=b"x" * 32
        ):
            with self.transactions.transaction():
                self.lifecycle.install(plugin_id="first", **values)
            with self.assertRaises(PluginLifecycleValidationError):
                self.lifecycle.get("second")
            with self.transactions.transaction():
                for operation in (self.lifecycle.install, self.lifecycle.replace_release):
                    with self.assertRaises(PluginLifecycleValidationError):
                        operation(plugin_id="second", **values)
            self.assertEqual(self.lifecycle.get("first").version, "1.0.0")

    def test_corrupt_inventory_key_cannot_alias_a_valid_projection(self):
        with self.transactions.transaction():
            self.lifecycle.install(
                plugin_id=PLUGIN,
                name="Fixture",
                version="1.0.0",
                source_root="/fixture",
                manifest_path="/fixture/plugin.json",
            )
            with self.connection.cursor() as cursor:
                cursor.execute(
                    "INSERT INTO plugin_lifecycle (plugin_key, plugin_id, name, version, "
                    "source_root, manifest_path, state, installed_at, updated_at) "
                    "SELECT :forged_key, plugin_id, name, version, source_root, manifest_path, "
                    "state, installed_at, updated_at FROM plugin_lifecycle",
                    forged_key=b"x" * 32,
                )
        for limit in (None, 1):
            with self.assertRaises(PluginLifecycleValidationError):
                self.lifecycle.list_records(limit=limit)

    def test_every_mutation_requires_its_own_live_transaction(self):
        from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork

        values = dict(
            plugin_id=PLUGIN,
            name="Fixture",
            version="1.0.0",
            source_root="/fixture",
            manifest_path="/fixture/plugin.json",
        )

        def attempts(lifecycle, settings):
            return (
                lambda: lifecycle.install(**values),
                lambda: lifecycle.replace_release(**values),
                lambda: lifecycle.update_state(
                    plugin_id=PLUGIN, state=PluginLifecycleState.ENABLED
                ),
                lambda: settings.upsert(
                    plugin_id=PLUGIN,
                    plugin_version="1.0.0",
                    manifest_digest=DIGEST,
                    revision="rev",
                    settings={},
                ),
            )

        for operation in attempts(self.lifecycle, self.settings):
            with self.assertRaises(TransactionScopeError):
                operation()
        foreign = self.participants(self.connection, OracleUnitOfWork(self.connection))
        with self.transactions.transaction():
            for operation in attempts(*foreign):
                with self.assertRaises(TransactionScopeError):
                    operation()

    def test_lost_commit_ack_does_not_replay_settings_replacement(self):
        from branespace.kernel.ports.substrate.transactions import (
            TransactionCommitOutcomeUnknownError,
        )

        with self.native.session(lost="commit") as session:
            _, settings = self.participants(session.connection, session.transactions)
            service = PluginSettingsService(
                settings=settings, events=session.events, transactions=session.transactions
            )
            with self.assertRaises(TransactionCommitOutcomeUnknownError):
                service.replace(
                    schema_artifact=ARTIFACT,
                    document=validate_plugin_settings_document({"mode": "local"}, SCHEMA),
                    expected_revision=None,
                    actor_id=None,
                    current_schema_artifact=lambda: ARTIFACT,
                )
        self.assertEqual(len(tuple(self.settings.history(plugin_id=PLUGIN))), 1)
        self.assertEqual(self.settings.get(plugin_id=PLUGIN).settings["mode"], "local")

    def test_existing_port_parameter_contracts_match(self):
        from branespace.kernel.ports.extensions.configuration import PluginConfigurationSettings
        from branespace.kernel.ports.extensions.plugin_settings import PluginSettingsStore
        from branespace.kernel.ports.extensions.plugins import PluginLifecycleStore

        def shape(method):
            return tuple(
                (key, value.kind, value.default)
                for key, value in inspect.signature(method).parameters.items()
                if key != "self"
            )

        for port, adapter in (
            (PluginLifecycleStore, self.lifecycle),
            (PluginSettingsStore, self.settings),
            (PluginConfigurationSettings, self.settings),
        ):
            for name, method in vars(port).items():
                if not name.startswith("_") and callable(method):
                    with self.subTest(port=port.__name__, method=name):
                        self.assertEqual(shape(getattr(adapter, name)), shape(method))


class SQLitePluginConfigurationTests(PluginConfigurationContract, unittest.TestCase):
    parameter = "?"

    def setUp(self):
        home = sqlite_schema_home(self.enterContext(tempfile.TemporaryDirectory()))
        self.connection = self.enterContext(closing(connect_database(database_path(home))))
        self.transactions = SQLiteUnitOfWork(self.connection)
        self.lifecycle = SQLitePluginLifecycleStore(self.connection)
        self.settings = SQLitePluginSettingsStore(self.connection)
        self.events = SQLiteEventStore(self.connection)

    def reader(self, resolver):
        return SQLitePluginSettingsSchemaCurrentReader(
            connection=self.connection, resolver=resolver
        )


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "disposable PostgreSQL was not explicitly supplied",
)
class PostgreSQLPluginConfigurationTests(PluginConfigurationContract, unittest.TestCase):
    parameter = "%s"

    def setUp(self):
        from branespace.data_layer.postgresql.database.connection import (
            PostgreSQLDestination,
            open_connection,
        )
        from branespace.data_layer.postgresql.database.schema import initialize_conversation_proof
        from branespace.data_layer.postgresql.extensions.plugins import (
            PostgreSQLPluginLifecycleStore,
        )
        from branespace.data_layer.postgresql.extensions.settings import (
            PostgreSQLPluginSettingsStore,
        )
        from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore
        from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork

        credentials = dict(
            line.split("=", 1)
            for line in Path(os.environ["BRANESPACE_TEST_POSTGRES_ENV"]).read_text().splitlines()
            if line and not line.startswith("#")
        )
        destination = PostgreSQLDestination(
            host="127.0.0.1",
            port=int(os.environ["BRANESPACE_TEST_POSTGRES_PORT"]),
            database=credentials["POSTGRES_DB"],
            user=credentials["POSTGRES_USER"],
            namespace="rd_plugin_configuration_" + uuid.uuid4().hex,
            password=lambda: credentials["POSTGRES_PASSWORD"],
            local_tcp=True,
        )
        initialize_conversation_proof(destination)
        self.connection = self.enterContext(open_connection(destination))
        self.transactions = PostgreSQLUnitOfWork(self.connection)
        self.lifecycle = PostgreSQLPluginLifecycleStore(self.connection, self.transactions)
        self.settings = PostgreSQLPluginSettingsStore(self.connection, self.transactions)
        self.events = PostgreSQLEventStore(self.connection, self.transactions)

    def reader(self, resolver):
        from branespace.data_layer.postgresql.extensions.settings import (
            PostgreSQLPluginSettingsSchemaCurrentReader,
        )

        return PostgreSQLPluginSettingsSchemaCurrentReader(
            connection=self.connection, transactions=self.transactions, resolver=resolver
        )

    def test_mutations_reject_missing_or_foreign_unit_of_work(self):
        from branespace.data_layer.postgresql.extensions.settings import (
            PostgreSQLPluginSettingsStore,
        )
        from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork

        release = dict(
            plugin_id=PLUGIN,
            name="Fixture",
            version="1.0.0",
            source_root="/fixture",
            manifest_path="/fixture/plugin.json",
        )
        calls = (
            lambda: self.lifecycle.install(**release),
            lambda: self.lifecycle.replace_release(**release),
            lambda: self.lifecycle.update_state(
                plugin_id=PLUGIN, state=PluginLifecycleState.ENABLED
            ),
            lambda: self.settings.upsert(
                plugin_id=PLUGIN,
                plugin_version="1.0.0",
                manifest_digest=DIGEST,
                revision="revision",
                settings={},
            ),
        )
        for call in calls:
            with self.assertRaises(TransactionScopeError):
                call()
        foreign = PostgreSQLPluginSettingsStore(
            self.connection, PostgreSQLUnitOfWork(self.connection)
        )
        with self.transactions.transaction(), self.assertRaises(TransactionScopeError):
            foreign.upsert(
                plugin_id=PLUGIN,
                plugin_version="1.0.0",
                manifest_digest=DIGEST,
                revision="revision",
                settings={},
            )

    def test_schema_reader_rejects_unserialized_read_committed_and_accepts_snapshot(self):
        from branespace.data_layer.postgresql.transactions.unit_of_work import (
            postgresql_read_snapshot,
        )

        reader = self.reader(lambda **facts: ARTIFACT)
        self.connection.execute("BEGIN ISOLATION LEVEL READ COMMITTED")
        try:
            self.assertIsNone(reader())
        finally:
            self.connection.execute("ROLLBACK")
        with postgresql_read_snapshot(self.connection):
            self.assertEqual(reader(), ARTIFACT)


def _catalog(*, version="1.0.0"):
    return SourcePluginDiscovery(
        records=(
            SourcePluginRecord(
                source_root="/fixture",
                manifest_path="/fixture/plugin.json",
                manifest=PluginManifest.from_source_mapping(
                    {
                        "id": PLUGIN,
                        "name": "Fixture",
                        "version": version,
                        "type": "feature",
                        "entrypoints": {},
                        "capabilities": {"provides": [], "requires": []},
                        "brane_types": [],
                        "relation_types": [],
                        "event_types": [],
                        "projections": [],
                        "streams": [],
                        "migrations": [],
                        "settings_schema": SCHEMA,
                    }
                ),
            ),
        )
    )


class PreparationFrontierContract:
    """Current selected configuration ignores only proven irrelevant event suffixes."""

    def test_ordinary_activity_advances_the_frontier_without_reopening_configuration(self):
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        if type(self.provider).__module__.startswith("branespace.data_layer.postgresql"):
            from branespace.data_layer.postgresql.database.connection import (
                PostgreSQLConnectionOwner,
            )

            owner = PostgreSQLConnectionOwner(self.provider.destination)
            self.addCleanup(owner.close)
            self.provider = replace(self.provider, connection_owner=owner)
        reader = self.reader()
        cursor = reader.read().cursor
        # Establish the reserved confirmation transport outside the query-work
        # window. Each measured call still follows newly committed Run events.
        self.assertEqual(reader.read(cursor=cursor).cursor, cursor)
        for count in (1, 64):
            with self.provider.session() as session, session.transaction():
                for _ in range(count):
                    last = session.events.append(
                        event_type="fixture.run_activity",
                        source="fixture",
                        actor_id=None,
                        payload={},
                    )
            meter = PortableDriverCalls(root=Path(__file__).resolve().parents[4])
            with (
                patch.object(
                    reader, "_read_changes", side_effect=AssertionError("duplicate snapshot")
                ),
                meter.enabled(),
                meter.measure("empty_configuration_suffix"),
            ):
                changes = reader.read(cursor=cursor)
            self.assertFalse(changes.invalidate_all)
            self.assertEqual(changes.changed_keys, frozenset())
            self.assertEqual(changes.cursor.sequence, last.sequence)
            self.assertGreater(changes.cursor.sequence, cursor.sequence)
            report = meter.report()
            self.assertTrue(report["valid"])
            self.assertEqual(
                report["windows"]["empty_configuration_suffix"]["product"]["execute"], 1
            )
            cursor = changes.cursor
        with self.provider.session() as session, session.transaction():
            self.append(session)
        with patch.object(reader, "_read_changes", wraps=reader._read_changes) as complete:
            changed = reader.read(cursor=cursor)
        self.assertEqual(complete.call_count, 1)
        self.assertFalse(changed.invalidate_all)
        self.assertEqual(changed.changed_keys, frozenset({("plugin", "ai.fixture.plugin")}))
        # A replaced observation hook must retain its original dispatch.
        with patch.object(reader, "observe_current", wraps=reader.observe_current) as custom:
            self.assertEqual(reader.read(cursor=changed.cursor).cursor, changed.cursor)
        self.assertEqual(custom.call_count, 1)
