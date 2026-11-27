"""Oracle record activation, interrupted preparation and native archive recovery."""

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.managed_history import HistoryBoundStorage
from branespace.app.runtime.storage.selection import (
    _initialize_admitted_core,
    admitted_provider,
    select_core_storage,
)
from branespace.app.services.extensions.management.lifecycle import (
    record_handoff,
    record_preparation,
)
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.runtime.loading.runtime_loading import (
    load_plugin_runtime_providers,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.bootstrap.storage.runtime import (
    personal_storage_maintenance,
    personal_storage_runtime,
)
from branespace.data_layer.oracle.database.destination import OracleCoreDestination
from branespace.data_layer.oracle.extensions import record_preparation as native_preparation
from branespace.kernel.domain.domain_records.storage import (
    RecordSchemaRequest,
    RecordSchemaUnavailable,
)
from branespace.kernel.domain.extensions.plugins import PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.services.extensions.plugins.activation import (
    ACTIVATION_RECORD_SCHEMA_REQUIRED,
)
from tests.integration.domain_records.test_domain_record_commands import PLUGIN_ID, _write_plugin
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.oracle.test_record_fields import (
    OracleNativeRecordFieldFixture,
)
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED
from tests.support.substrate.oracle_identity import initialize_fixture
from tests.unit.extensions.test_native_record_fields import (
    PLUGIN,
    record_declaration,
    sample_document,
)


def disposable_profile(test):
    from branespace.data_layer.oracle.database import catalog
    from branespace.data_layer.oracle.database.connection import open_connection

    directory = Path(test.enterContext(tempfile.TemporaryDirectory()))
    with open_connection(test.operator) as connection:
        expected = catalog.catalog_profile(catalog.read_catalog(connection))
    (directory / "fingerprint_profile.json").write_text(json.dumps(expected))
    real_files = catalog.resources.files
    test.enterContext(
        patch.object(
            catalog.resources,
            "files",
            side_effect=lambda package: (
                directory
                if package == "branespace.data_layer.oracle.database"
                else real_files(package)
            ),
        )
    )


class OracleRecordPreparationTests(OracleRestoreFixture):
    def request(self, name="entry"):
        return RecordSchemaRequest(
            PLUGIN, "1.0.0", "sha256:" + "a" * 64, None, (record_declaration(name),)
        )

    def prepare(self, request, *, repair=False):
        if not repair:
            self.namespace.drain()
        with self.namespace.maintenance(repair=repair) as custody:
            return custody.prepare_record_schema(request)

    def test_exact_receipt_and_native_role_checks_survive_reuse(self):
        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.statements import rows
        from branespace.data_layer.oracle.runtime.privileges import grant_runtime_access

        request = self.request()
        first = self.prepare(request)
        self.assertEqual(first, self.prepare(request))
        with open_connection(self.operator) as connection:
            grant_runtime_access(connection, self.runtime)
            actual = rows(
                connection,
                "SELECT privilege FROM user_tab_privs_made WHERE grantee=:1 AND table_name IN "
                "(SELECT object_name FROM plugin_record_field_objects WHERE object_kind='table')",
                (self.runtime.user,),
            )
            self.assertEqual({value["privilege"] for value in actual}, {"SELECT", "INSERT"})
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.record_fields.require_prepared(request), first)
        revised = replace(request, plugin_version="1.0.1", manifest_digest="sha256:" + "b" * 64)
        with patch.object(
            native_preparation.SchemaJournal,
            "perform_step",
            side_effect=AssertionError("settled layout entered the DDL dispatch loop"),
        ):
            second = self.prepare(revised)
        self.assertNotEqual(first, second)

        from branespace.data_layer.oracle.extensions.record_recovery import (
            SchemaCatalog,
            read_record_objects,
        )

        with (
            open_connection(self.operator) as connection,
            patch.object(
                SchemaCatalog,
                "native_states",
                autospec=True,
                side_effect=SchemaCatalog.native_states,
            ) as inspect,
        ):
            inventory = read_record_objects(connection)
        self.assertEqual(len(inventory), 2)
        self.assertEqual(inspect.call_count, 1)
        self.assertEqual(inventory[0]["states"], inventory[1]["states"])
        self.assertIsNot(inventory[0]["states"][0], inventory[1]["states"][0])

    def test_lost_ddl_acknowledgement_reconciles_exact_effect_without_replay(self):
        from branespace.data_layer.oracle.extensions import record_preparation as native

        request = self.request()
        original = native.execute
        attempted = []

        def lose(connection, statement, parameters=None, **kwargs):
            result = original(connection, statement, parameters, **kwargs)
            if statement.startswith("CREATE TABLE") and not attempted:
                attempted.append(statement)
                raise TimeoutError("synthetic lost acknowledgement")
            return result

        with patch.object(native, "execute", side_effect=lose), self.assertRaises(TimeoutError):
            self.prepare(request)
        self.assertEqual(len(attempted), 1)

        def do_not_repeat(connection, statement, parameters=None, **kwargs):
            if statement == attempted[0]:
                raise AssertionError("uncertain DDL replay")
            return original(connection, statement, parameters, **kwargs)

        with patch.object(native, "execute", side_effect=do_not_repeat):
            self.assertEqual(self.prepare(request, repair=True).request_digest, request.digest)

    def test_absent_effect_after_entered_ddl_refuses_automatic_retry(self):
        from branespace.data_layer.oracle.extensions import record_preparation as native

        request = self.request()
        original = native.execute

        def lose(connection, statement, parameters=None, **kwargs):
            if statement.startswith("CREATE TABLE"):
                raise TimeoutError("synthetic uncertain dispatch")
            return original(connection, statement, parameters, **kwargs)

        with patch.object(native, "execute", side_effect=lose), self.assertRaises(TimeoutError):
            self.prepare(request)

        def no_ddl(connection, statement, parameters=None, **kwargs):
            if statement.startswith(("CREATE", "GRANT")):
                raise AssertionError("uncertain DDL replay")
            return original(connection, statement, parameters, **kwargs)

        with (
            patch.object(native, "execute", side_effect=no_ddl),
            self.assertRaisesRegex(RecordSchemaUnavailable, "absence does not authorize replay"),
        ):
            self.prepare(request, repair=True)

    def test_changed_trigger_and_deleted_journal_projection_refuse_admission(self):
        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.statements import execute
        from branespace.data_layer.oracle.extensions.record_recovery import read_record_objects
        from branespace.data_layer.oracle.extensions.record_schema import identifier, schema_plan

        request = self.request()
        self.prepare(request)
        plan = schema_plan(request)
        trigger = next(obj for obj in plan.objects[0] if obj.kind == "trigger")
        with open_connection(self.operator) as connection:
            execute(connection, f"ALTER TRIGGER {identifier(trigger.name)} DISABLE")
        with (
            self.provider().session(readonly=True) as session,
            session.read_snapshot(),
            self.assertRaises(RecordSchemaUnavailable),
        ):
            session.record_fields.require_prepared(request)
        with open_connection(self.operator) as connection:
            execute(connection, f"ALTER TRIGGER {identifier(trigger.name)} ENABLE")
            execute(
                connection,
                "DELETE FROM plugin_record_field_steps WHERE layout_digest=:1 AND ordinal=0",
                (plan.layouts[0].layout_digest,),
            )
            connection.commit()
            with self.assertRaises(RecordSchemaUnavailable):
                read_record_objects(connection)


class OraclePersonalRecordPreparationTests(OracleRestoreFixture):
    def test_factory_is_inert_and_preparation_requires_current_selected_revision(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from uuid import uuid4

        from branespace.data_layer.oracle.database.destination import OracleCoreDestination
        from branespace.data_layer.oracle.runtime.provider import compose_core_storage
        from branespace.kernel.domain.substrate.secrets import SecretValue
        from branespace.kernel.domain.substrate.storage import (
            CoreStorageRevision,
            CoreStorageUnavailable,
            CoreStoreIdentity,
        )
        from branespace.plugin_api.infrastructure.core_storage_v1 import CoreStorageContext
        from tests.integration.substrate.restore.oracle.test_startup import OracleFreshStartupTests

        operator, runtime = OracleFreshStartupTests.fresh_destinations(self)
        identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "1" * 64)
        revision = CoreStorageRevision(identity, 1, "2" * 64, "1" * 64)
        target = OracleCoreDestination(
            host=operator.host,
            port=operator.port,
            service_name=operator.service_name,
            namespace=operator.namespace,
            operator_user=operator.user,
            runtime_user=runtime.user,
            operator_secret_ref="fixture:operator",
            runtime_secret_ref="fixture:runtime",
            transport="local-tcp",
        )
        readers = {"fixture:operator": operator.password, "fixture:runtime": runtime.password}
        vault = SimpleNamespace(
            read_secret=Mock(side_effect=lambda ref: SecretValue(readers[str(ref)]()))
        )
        context = CoreStorageContext(revision, target.to_bytes(), vault)
        with patch(
            "branespace.data_layer.oracle.database.connection.oracledb.connect",
            side_effect=AssertionError("Factory cannot connect"),
        ):
            services = compose_core_storage(context)
        self.addCleanup(services.conversations.close)
        vault.read_secret.assert_not_called()
        services.probe_initialization()
        services.bootstrap.initialize(identity)
        request = RecordSchemaRequest(
            PLUGIN, "1.0.0", "sha256:" + "a" * 64, None, (record_declaration(),)
        )
        receipt = services.record_schemas.prepare(request)
        with services.conversations.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.record_fields.require_prepared(request), receipt)
        stale = compose_core_storage(replace(context, revision=replace(revision, revision=2)))
        self.addCleanup(stale.conversations.close)
        with self.assertRaises(CoreStorageUnavailable):
            stale.record_schemas.prepare(request)


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleRecordPreparationHandoffTests(unittest.TestCase):
    def setUp(self):
        self.native = initialize_fixture(self, initialize=False)
        operator, runtime = self.native.owner, self.native.runtime
        # Every native target belongs to this fixture's generated schema pair.
        for name in (operator.namespace, operator.user, runtime.user):
            self.assertIn(name, self.native.created_users)
            self.assertRegex(name, r"^BRANE_[TR]_[0-9A-F]{12}$")
            self.assertNotIn(name, {"BRANE_CORE", "BRANE_RUNTIME"})
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = ensure_home(self.root / "home")
        target = OracleCoreDestination(
            host=operator.host,
            port=operator.port,
            service_name=operator.service_name,
            namespace=operator.namespace,
            operator_user=operator.user,
            runtime_user=runtime.user,
            operator_secret_ref="env:TEST_OPERATOR",
            runtime_secret_ref="env:TEST_RUNTIME",
            transport="local-tcp",
        )
        passwords = {"TEST_OPERATOR": operator.password, "TEST_RUNTIME": runtime.password}
        self.vault = SimpleNamespace(
            require_home=lambda home: self.assertEqual(home, self.home),
            read_secret=lambda ref: SimpleNamespace(reveal=passwords[ref.name]),
        )
        with personal_storage_runtime(self.home):
            _initialize_admitted_core(
                self.home,
                admitted_provider(engine="oracle"),
                destination=target.to_bytes(),
                vault=self.vault,
            )
        self.selected = self.select(self.home)
        self.provider = self.selected.conversation_storage()
        self.sources = self.root / "sources"
        _write_plugin(self.sources)
        manifest_path = self.sources / "catalog_item" / "plugin.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["entrypoints"] = {"python": "runtime_fixture:register"}
        manifest["runtime_artifacts"] = ["runtime_fixture.py"]
        (manifest_path.parent / "runtime_fixture.py").write_text(
            "def register(context):\n    pass\n"
        )
        manifest_path.write_text(json.dumps(manifest))
        self.arguments = dict(
            home=self.home,
            plugin_id=PLUGIN_ID,
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            actor_id="local.http.plugin.lifecycle",
            storage_provider=self.provider,
        )
        with personal_storage_runtime(self.home):
            install_plugin(**self.arguments, plugin_source_roots=(self.sources,))
            enable_plugin(**self.arguments)

    def select(self, home, *, vault=None):
        self.assertEqual(home, self.home)
        selected = select_core_storage(home, vault=self.vault)
        provider = selected.conversation_storage()
        if isinstance(provider, HistoryBoundStorage):
            provider = provider.native
        self.addCleanup(provider.close)
        return selected

    def activate(self):
        return activate_plugin(**self.arguments, plugin_source_roots=(self.sources,))

    def test_native_handoff_prepares_activates_and_loads_the_exact_oracle_release(self):
        # Supply only fixture vault custody; selected binding, Oracle adapter,
        # host maintenance, preparation and activation all remain real.
        with (
            patch.object(record_handoff, "select_core_storage", self.select),
            patch.object(record_preparation, "select_core_storage", self.select),
        ):
            with personal_storage_runtime(self.home):
                rejected = self.activate()
                self.assertFalse(rejected.activated)
                self.assertEqual(rejected.failure_code, ACTIVATION_RECORD_SCHEMA_REQUIRED)
                self.assertIsNotNone(rejected.runtime_artifact_revision)
                intent = record_handoff.capture_record_preparation_intent(
                    home=self.home,
                    plugin_source_roots=(self.sources,),
                    result=rejected,
                    core_generation_id=str(uuid4()),
                    actor_id=self.arguments["actor_id"],
                )
                received = record_handoff.RecordPreparationIntent.from_payload(intent.to_payload())
                self.assertEqual(received, intent)
                request = record_preparation.inspect_record_schema_preparation(
                    home=self.home,
                    plugin_id=PLUGIN_ID,
                    plugin_source_roots=(self.sources,),
                    selected=self.selected,
                )
            with personal_storage_maintenance(self.home) as custody:
                activated = record_handoff.execute_record_preparation_intent(
                    home=self.home,
                    plugin_source_roots=(self.sources,),
                    intent=received,
                    custody=custody,
                )
            self.assertTrue(activated.activated)
            self.assertEqual(activated.manifest_digest, intent.manifest_digest)
            self.assertEqual(activated.runtime_artifact_revision, intent.runtime_artifact_revision)
            with self.provider.session(readonly=True) as session, session.read_snapshot():
                receipt = session.record_fields.require_prepared(request)
                successes = session.events.list_events_by_type(
                    event_types=(PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,)
                )
            self.assertEqual(len(successes), 1)
            self.assertEqual(successes[0].actor_id, intent.actor_id)

            with personal_storage_runtime(self.home):
                loaded = load_plugin_runtime_providers(
                    home=self.home,
                    plugin_source_roots=(self.sources,),
                    included_plugin_ids=(PLUGIN_ID,),
                    storage_provider=self.provider,
                )
                self.assertEqual(
                    [(item.plugin_id, item.state) for item in loaded.plugin_results],
                    [(PLUGIN_ID, "loaded")],
                )
                self.assertTrue(self.activate().already_activated)

            original_execute = native_preparation.execute

            def refuse_repeated_ddl(connection, statement, *args, **kwargs):
                if statement.startswith(("CREATE ", "ALTER ", "DROP ", "GRANT ")):
                    self.fail("Exact explicit preparation reuse must not replay native DDL")
                return original_execute(connection, statement, *args, **kwargs)

            with (
                personal_storage_maintenance(self.home) as custody,
                patch.object(native_preparation, "execute", side_effect=refuse_repeated_ddl),
            ):
                reused = record_preparation.prepare_record_schema_under_maintenance(
                    home=self.home,
                    plugin_id=PLUGIN_ID,
                    plugin_source_roots=(self.sources,),
                    custody=custody,
                    expected_request=request,
                )
            self.assertEqual(reused, receipt)
            with self.provider.session(readonly=True) as session, session.read_snapshot():
                self.assertEqual(
                    session.events.list_events_by_type(
                        event_types=(PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,)
                    ),
                    successes,
                )


class OracleRecordArchiveTests(OracleNativeRecordFieldFixture):
    def test_backup_restore_preserves_native_fields_without_plugin_sources(self):
        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.statements import execute
        from branespace.data_layer.oracle.extensions.record_schema import identifier
        from branespace.data_layer.oracle.runtime.archive import export_core, prepare_replacement
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        document = sample_document()
        document["label"] = "Archive"
        first = self.publish(document)
        empty = {"label": "Empty", "text": "", "detail": {}, "tags": []}
        second = self.publish(empty)
        disposable_profile(self)
        history = self.enroll()
        self.storage = self.provider(history)
        namespace = self.bound_namespace(history)
        departed = namespace.drain()
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        archive = directory / "oracle.archive"
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot(timeout=300) as snapshot,
        ):
            artifact = export_core(snapshot, archive)
        self.assertTrue(
            any(name.startswith("DR_") for name, _ in artifact.fingerprint.table_counts)
        )
        # No plugin manifest or source file is present anywhere in this fixture.
        with open_connection(self.operator) as connection:
            execute(connection, f"ALTER TRIGGER {identifier(self.layout.root.name + '_g')} DISABLE")
            label = next(field.column for field in self.layout.root.fields if field.name == "label")
            execute(
                connection,
                f"UPDATE {identifier(self.layout.root.name)} SET {identifier(label)}=TO_CLOB('Changed') "
                "WHERE version_id=:1",
                (first.version_id,),
            )
            connection.commit()
            execute(connection, f"ALTER TRIGGER {identifier(self.layout.root.name + '_g')} ENABLE")
        transition = replace(
            self.transition(history, departed),
            backup_digest=artifact.archive_digest,
            fingerprint_digest=artifact.fingerprint.digest,
        )
        with namespace.restoration(expected_history=history, departed=departed) as lease:
            with prepare_replacement(
                lease,
                archive_path=archive,
                expected_archive_digest=artifact.archive_digest,
                expected_fingerprint=artifact.fingerprint,
            ) as prepared:
                self.assertEqual(prepared.replace(), artifact.fingerprint)
            with lease.transaction() as (_session, scope):
                current = lease.publish_history(transition, scope=scope)
        namespace.finish_restoration(transition, current)
        self.assertNotEqual(current, history)
        with self.assertRaises(CoreStorageUnavailable), self.storage.session():
            self.fail("The provider pinned to the departed history admitted a session.")
        self.storage = self.provider(current)
        self.assertEqual(dict(self.read(first)), document)
        self.assertEqual(dict(self.read(second)), empty)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            session.record_fields.require_prepared(self.request)
