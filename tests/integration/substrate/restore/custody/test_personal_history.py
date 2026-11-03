"""Personal selected startup retains exact native and independently held history."""

import os
import tempfile
import unittest
from contextlib import ExitStack, closing, nullcontext
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.runtime.storage.maintenance import maintain_selected_core_under_maintenance
from branespace.app.runtime.storage.personal_history import bind_personal_history
from branespace.app.runtime.storage.selection import (
    admitted_provider,
    initialize_selected_core,
    select_core_storage,
)
from branespace.app.server.application.main import create_server_app
from branespace.app.services.governance.identity.local import initialize_local_identity_in_session
from branespace.bootstrap.storage.files import read_bindings
from branespace.bootstrap.storage.history import (
    exclusive_history,
    read_history_binding,
    stage_history_anchor,
)
from branespace.bootstrap.storage.runtime import personal_storage_maintenance
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.runtime.history import SQLiteHistoryStore
from branespace.data_layer.sqlite.runtime.provider import compose_core_storage
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.plugin_api.infrastructure.core_storage_v1 import (
    CoreStorageContext,
    CoreStorageServices,
)
from tests.integration.domain_records import test_selected_records as records


class PersonalHistoryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.root / "home"
        initialize_selected_core(self.home)
        self.selected = select_core_storage(self.home)
        self.revision = self.selected.binding.admitted_revision
        with (
            self.selected.conversation_storage().session() as session,
            session.transaction() as scope,
        ):
            self.identity = initialize_local_identity_in_session(session, scope=scope)
            self.event = session.events.append(
                event_type="test.personal.history",
                source="test",
                actor_id=None,
                payload={"value": "synthetic retained data"},
            )
        self.anchor = self.root / "admission"

    def enroll(self, *, publish=True):
        with personal_storage_maintenance(self.home) as custody:
            self.history_binding = stage_history_anchor(
                self.home, custody=custody, identity=self.revision.identity, directory=self.anchor
            )
            with exclusive_history(
                self.home, custody=custody, binding=self.history_binding
            ) as anchor:
                with closing(connect_existing_database(database_path(self.home))) as connection:
                    transactions = SQLiteUnitOfWork(connection)
                    with transactions.transaction() as scope:
                        history = SQLiteHistoryStore(connection, transactions).enroll_anchor(
                            self.history_binding.descriptor.enrollment, scope=scope
                        )
                if publish:
                    self.history_binding = anchor.publish_admission(history)
        return self.history_binding.admission

    def close_anchor(self):
        with (
            personal_storage_maintenance(self.home) as custody,
            exclusive_history(self.home, custody=custody, binding=self.history_binding) as anchor,
        ):
            anchor.close_admission(restore_id=str(uuid4()), intent_digest="a" * 64)

    def test_reopens_real_personal_storage_and_http_identity_after_enrollment(self):
        history = self.enroll()
        for _ in range(2):
            selected = select_core_storage(self.home)
            self.assertEqual(selected.binding, self.selected.binding)
            with (
                selected.conversation_storage().session(readonly=True) as session,
                session.read_snapshot(),
            ):
                self.assertEqual(session.history.current(), history)
                self.assertEqual(
                    session.events.get_event(self.event.id).payload["value"],
                    "synthetic retained data",
                )
            with (
                selected.plugin_configuration_storage().session(readonly=True) as session,
                session.read_snapshot(),
            ):
                self.assertEqual(session.history.current(), history)
            self.assertEqual(selected.native_statistics_repository().read_agent_runs(()), {})
            self.assertEqual(
                selected.browser_binding_storage().list_for_installation(str(uuid4())), ()
            )
        with (
            patch(
                "branespace.app.server.application.main._generate_http_command_authority_secret",
                return_value="synthetic-history-test",
            ),
            TestClient(
                create_server_app(app_home=self.home),
                headers={"Authorization": "Bearer synthetic-history-test"},
            ) as client,
        ):
            response = client.get("/api/v1/identity/local")
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["principal_id"], self.identity.principal_id)
        with closing(connect_existing_database(database_path(self.home))) as connection:
            self.assertIsNone(
                connection.execute(
                    "SELECT name FROM sqlite_master WHERE name='managed_namespace_history'"
                ).fetchone()
            )

    def test_closed_anchor_blocks_retained_ports_and_new_selection(self):
        self.enroll()
        selected = select_core_storage(self.home)
        reader = selected.plugin_configuration_storage().preparation_reader()
        self.addCleanup(reader.close)
        self.close_anchor()
        for action in (
            lambda: select_core_storage(self.home),
            lambda: selected.native_statistics_repository().read_agent_runs(()),
            lambda: selected.browser_binding_storage().get(str(uuid4())),
            lambda: selected.record_schema_maintenance().prepare(object()),
            lambda: selected._services.require_revision(),
            lambda: reader.read(),
        ):
            with self.subTest(action=action), self.assertRaises(CoreStorageUnavailable):
                action()
        for provider in (selected.conversation_storage(), selected.plugin_configuration_storage()):
            with self.assertRaises(CoreStorageUnavailable), provider.session():
                self.fail("Closed history reached a native session")

    def test_enrollment_publication_gap_and_missing_anchor_do_not_admit_startup(self):
        self.enroll(publish=False)
        with self.assertRaises(CoreStorageUnavailable):
            select_core_storage(self.home)
        self.enroll()
        select_core_storage(self.home)
        (self.anchor / "history.json").unlink()
        with self.assertRaises(CoreStorageUnavailable):
            select_core_storage(self.home)

    def test_missing_local_binding_cannot_make_enrolled_database_look_initial(self):
        self.enroll()
        (self.home / "config/core-history.json").unlink()
        with self.assertRaises(CoreStorageUnavailable):
            select_core_storage(self.home)

    def test_foreign_or_missing_native_history_is_rejected(self):
        history = self.enroll()
        credentials = Mock()
        for expected in (None, replace(history, anchor_digest="9" * 64)):
            services = compose_core_storage(
                CoreStorageContext(
                    self.revision, database_path(self.home), credentials, history=expected
                )
            )
            with (
                self.assertRaises((CoreStorageUnavailable, ConversationStorageError)),
                services.conversations.session(),
            ):
                self.fail("Native admission accepted another history")
        with self.assertRaises(CoreStorageUnavailable):
            CoreStorageContext(
                self.revision,
                database_path(self.home),
                credentials,
                history=replace(history, identity=replace(history.identity, store_id=str(uuid4()))),
            )
        credentials.read_secret.assert_not_called()

    def test_application_readers_use_captured_history_but_never_replace_an_explicit_pin(self):
        from branespace.app.services.extensions.runtime.loading.storage import (
            runtime_facts_in_snapshot,
        )
        from branespace.app.services.governance.notifications.storage import notification_session
        from branespace.app.services.operational_failures.storage import OperationalStorage
        from branespace.app.services.relevance.sources.storage import RelevanceSourceStorage

        with (
            self.selected.conversation_storage().session(readonly=True) as session,
            session.read_snapshot(),
        ):
            earlier = session.history.current()
        history = self.enroll()
        selected = select_core_storage(self.home)
        for provider in (selected.conversation_storage(), selected.plugin_configuration_storage()):
            with provider.session(readonly=True) as session, session.read_snapshot():
                self.assertEqual(session.admitted_history, history)
                with self.assertRaises(AttributeError):
                    session.admitted_history = earlier
                facts = runtime_facts_in_snapshot(session)
                self.assertEqual(facts[3], history)
                for explicit in (None, earlier):
                    with self.assertRaises(CoreStorageUnavailable):
                        session.history.require_current(explicit)
                with self.assertRaises(CoreStorageUnavailable):
                    runtime_facts_in_snapshot(session, expected_history=earlier)
        provider = selected.conversation_storage()
        with provider.session(readonly=True) as session:
            for reader in (RelevanceSourceStorage, OperationalStorage):
                self.assertEqual(reader(session=session).history, history)
                with self.assertRaises(CoreStorageUnavailable):
                    reader(session=session, expected_history=earlier)
        with notification_session(provider, readonly=True):
            pass
        with (
            self.assertRaises(CoreStorageUnavailable),
            notification_session(provider, readonly=True, expected_history=earlier),
        ):
            self.fail("Retained history was silently replaced")

    def test_native_maintenance_admission_joins_the_existing_read_transaction(self):
        from importlib import import_module

        history = self.enroll()
        for engine, prefix in (
            ("mysql", "MySQL"),
            ("oracle", "Oracle"),
            ("sqlserver", "SQLServer"),
        ):
            with self.subTest(engine=engine), ExitStack() as stack:
                module = import_module(f"branespace.data_layer.{engine}.runtime.personal")
                connection, transactions = Mock(), Mock()
                transactions.read_snapshot.return_value = nullcontext()
                stack.enter_context(
                    patch.object(module, "open_connection", return_value=nullcontext(connection))
                )
                factory = stack.enter_context(
                    patch.object(module, f"{prefix}UnitOfWork", return_value=transactions)
                )
                stack.enter_context(patch.object(module, "_require_personal_namespace"))
                stack.enter_context(patch.object(module, "require_migration_history"))
                stack.enter_context(
                    patch.object(module, "inspect_core_identity", return_value=history.identity)
                )
                inspector = stack.enter_context(
                    patch.object(module, "inspect_current_history", return_value=history)
                )
                adapter = getattr(module, f"{prefix}PersonalCoreStorageBootstrap")(
                    object(), object(), expected_history=history
                )
                adapter.require_maintenance_target(history.identity)
                factory.assert_called_once_with(connection, readonly=True)
                inspector.assert_called_once_with(
                    connection, transactions, expected_store_id=history.identity.store_id
                )

    def test_live_reader_excludes_recovery_until_its_session_closes(self):
        self.enroll()
        selected = select_core_storage(self.home)
        with (
            selected.conversation_storage().session(readonly=True) as session,
            session.read_snapshot(),
        ):
            with self.assertRaises(CoreStorageUnavailable):
                self.close_anchor()
            self.assertEqual(session.history.current(), self.history_binding.admission)
        self.close_anchor()

    def test_compatible_artifact_maintenance_preserves_enrolled_history(self):
        history = self.enroll()
        original = admitted_provider()
        candidate = replace(original, artifact_digest="4" * 64)
        with patch(
            "branespace.app.runtime.storage.selection.admitted_provider", return_value=candidate
        ):
            with personal_storage_maintenance(self.home) as custody:
                result = maintain_selected_core_under_maintenance(self.home, custody=custody)
            self.assertEqual(result.applied_count, 0)
            selected = select_core_storage(self.home)
            self.assertEqual(selected.binding.selection_revision, 2)
            with (
                selected.conversation_storage().session(readonly=True) as session,
                session.read_snapshot(),
            ):
                self.assertEqual(session.history.current(), history)
            self.assertEqual(
                read_history_binding(self.home, self.revision.identity), self.history_binding
            )
        self.assertEqual(read_bindings(self.home)[1].identity, self.revision.identity)

    def test_plugin_records_continue_through_normal_surface_after_enrollment(self):
        self.enroll()
        self.storage = select_core_storage(self.home).conversation_storage()
        records.SelectedRecordContract.prepare(self)
        created, _ = records.SelectedRecordContract.create(self, "Retained after backup enrollment")
        response = records.SelectedRecordContract.send(self, "read", record_id=created["record_id"])
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["document"]["title"], "Retained after backup enrollment")

    arrange = records.SelectedRecordContract.arrange
    send = records.SelectedRecordContract.send
    prepare_record_schema = records.SQLiteSelectedRecordTests.prepare_record_schema

    def test_method_ports_hold_history_through_the_native_operation(self):
        self.enroll()
        calls = []
        test = self

        def native(*args, **kwargs):
            with test.assertRaises(CoreStorageUnavailable):
                test.close_anchor()
            calls.append((args, kwargs))
            return "observed"

        implementation = Mock()
        for name in (
            "initialize",
            "require_ready",
            "record",
            "read_agent_runs",
            "read_daily",
            "get",
            "get_by_registration_request",
            "is_active",
            "list_for_installation",
            "register",
            "revoke",
            "record_last_used",
            "rebuild_projection",
            "prepare",
            "prepare_message_layout",
            "build_message_index",
            "retire_message_binding",
            "inspect_message_retirement",
            "list_pending_message_retirements",
            "prepare_initial_layout",
            "prepare_rebuild_layout",
            "build_rebuild_index",
        ):
            getattr(implementation, name).side_effect = native
        backup = object()
        original = CoreStorageServices(
            implementation,
            implementation,
            implementation,
            implementation,
            implementation,
            native,
            native,
            native,
            native,
            native,
            "synthetic",
            close=implementation.close,
            record_schemas=implementation,
            native_vector_layouts=implementation,
            memory_native_vector_layouts=implementation,
            inspect_maintenance=native,
            backup=backup,
        )
        services = bind_personal_history(original, self.history_binding)
        self.assertIs(services.backup, backup)
        actions = (
            lambda: services.bootstrap.require_ready(self.revision.identity),
            lambda: services.statistics.record("observation"),
            lambda: services.statistics.read_daily(
                start=1, end=2, metric_ids=("x",), attempt_sources=()
            ),
            lambda: services.browser_bindings.register("registration", active_binding_limit=16),
            lambda: services.browser_bindings.revoke("revocation"),
            lambda: services.browser_bindings.record_last_used(binding_id="bound"),
            lambda: services.browser_bindings.rebuild_projection(),
            lambda: services.record_schemas.prepare("record request"),
            lambda: services.native_vector_layouts.prepare_message_layout("request"),
            lambda: services.native_vector_layouts.build_message_index("request"),
            lambda: services.native_vector_layouts.retire_message_binding(
                "request", reconcile_only=True
            ),
            lambda: services.native_vector_layouts.list_pending_message_retirements(limit=7),
            lambda: services.memory_native_vector_layouts.prepare_initial_layout("request"),
            lambda: services.memory_native_vector_layouts.prepare_rebuild_layout("request"),
            lambda: services.memory_native_vector_layouts.build_rebuild_index("request"),
            lambda: services.maintain("before", "after", "digest"),
            lambda: services.inspect_maintenance("before", "after"),
        )
        for action in actions:
            self.assertEqual(action(), "observed")
        self.assertEqual(len(calls), len(actions))
        self.assertIn((("request",), {"reconcile_only": True}), calls)
        self.close_anchor()
        for action in actions:
            with self.assertRaises(CoreStorageUnavailable):
                action()
        self.assertEqual(len(calls), len(actions))


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_CONTAINER"),
    "owned native PostgreSQL fixture required",
)
class PersonalPostgreSQLHistoryTests(unittest.TestCase):
    def setUp(self):
        import os
        import secrets

        from psycopg import sql

        from branespace.data_layer.postgresql.database.connection import (
            PostgreSQLDestination,
            open_connection,
        )
        from branespace.data_layer.postgresql.database.destination import PostgreSQLCoreDestination
        from branespace.kernel.domain.substrate.secrets import SecretValue

        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.root / "home"
        settings = dict(
            line.split("=", 1)
            for line in Path(os.environ["BRANESPACE_TEST_POSTGRES_ENV"]).read_text().splitlines()
            if "=" in line
        )
        runtime_password = secrets.token_urlsafe(32)
        self.runtime_user = "history_runtime_" + uuid4().hex
        self.operator = PostgreSQLDestination(
            "127.0.0.1",
            int(os.environ["BRANESPACE_TEST_POSTGRES_PORT"]),
            settings["POSTGRES_DB"],
            settings["POSTGRES_USER"],
            "history_test_" + uuid4().hex,
            lambda: settings["POSTGRES_PASSWORD"],
            local_tcp=True,
        )
        with open_connection(self.operator, namespace_required=False) as connection:
            connection.execute(
                sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                    sql.Identifier(self.runtime_user), sql.Literal(runtime_password)
                )
            )
        self.addCleanup(self.cleanup_native)
        self.vault = Mock()
        self.vault.require_home.side_effect = lambda home: self.assertEqual(home, self.home)
        self.vault.read_secret.side_effect = lambda ref: SecretValue(
            runtime_password if ref.name == "runtime" else settings["POSTGRES_PASSWORD"]
        )
        self.enterContext(
            patch(
                "branespace.app.runtime.storage.selection.BootCredentialResolver",
                return_value=self.vault,
            )
        )
        destination = PostgreSQLCoreDestination(
            self.operator.host,
            self.operator.port,
            self.operator.database,
            self.operator.namespace,
            self.runtime_user,
            self.operator.user,
            "fixture:runtime",
            "fixture:operator",
            transport="local-tcp",
        )
        setup = self.root / "destination.json"
        setup.write_bytes(destination.to_bytes())
        setup.chmod(0o600)
        initialize_selected_core(self.home, engine="postgresql", destination=setup)
        self.selected = select_core_storage(self.home, vault=self.vault)
        self.anchor = self.root / "admission"

    def cleanup_native(self):
        from psycopg import sql

        from branespace.data_layer.postgresql.database.connection import open_connection

        with open_connection(self.operator, namespace_required=False) as connection:
            connection.execute(
                sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(
                    sql.Identifier(self.operator.namespace)
                )
            )
            connection.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(self.runtime_user)))

    def enroll(self):
        with personal_storage_maintenance(self.home) as custody:
            binding = stage_history_anchor(
                self.home,
                custody=custody,
                identity=self.selected.binding.identity,
                directory=self.anchor,
            )
            with exclusive_history(self.home, custody=custody, binding=binding) as anchor:
                history = self.selected._services.backup.enroll_anchor(
                    binding.descriptor.enrollment
                )
                self.history_binding = anchor.publish_admission(history)
        return history

    def test_compatible_artifact_maintenance_keeps_enrolled_native_history(self):
        history = self.enroll()
        candidate = replace(admitted_provider(engine="postgresql"), artifact_digest="4" * 64)
        with patch(
            "branespace.app.runtime.storage.selection.admitted_provider", return_value=candidate
        ):
            with personal_storage_maintenance(self.home) as custody:
                result = maintain_selected_core_under_maintenance(
                    self.home, custody=custody, vault=self.vault
                )
            self.assertEqual(result.applied_count, 0)
            selected = select_core_storage(self.home, vault=self.vault)
            self.assertEqual(selected.binding.selection_revision, 2)
            with (
                selected.conversation_storage().session(readonly=True) as session,
                session.read_snapshot(),
            ):
                self.assertEqual(session.admitted_history, history)
                self.assertEqual(session.history.current(), history)
        self.assertEqual(read_history_binding(self.home, history.identity), self.history_binding)

    def test_selected_factory_reopens_after_capture_with_native_vector_operations(self):
        from branespace.data_layer.postgresql.runtime.personal import PostgreSQLPersonalCoreBackup
        from tests.integration.memory.operations.native_vectors.postgresql_fixture import (
            PostgreSQLMemoryFixture,
        )
        from tests.integration.substrate.restore.native_vectors.fixture import VectorContainerTools

        history = self.enroll()
        # The previous handle was admitted before enrollment; it cannot silently renew itself.
        with (
            self.assertRaises(CoreStorageUnavailable),
            self.selected.conversation_storage().session(),
        ):
            self.fail("Unenrolled handle adopted anchor enrollment")
        selected = select_core_storage(self.home, vault=self.vault)
        self.provider = selected.conversation_storage()
        self.facts = PostgreSQLMemoryFixture.facts.__get__(self)
        request, items, _ = PostgreSQLMemoryFixture.initial_request(self)
        selected.memory_native_vector_layouts().prepare_initial_layout(request)
        PostgreSQLMemoryFixture.retain_initial(self, request, items)
        with (
            personal_storage_maintenance(self.home) as custody,
            exclusive_history(self.home, custody=custody, binding=self.history_binding),
            patch.object(
                PostgreSQLPersonalCoreBackup,
                "_tools",
                return_value=VectorContainerTools(self.operator),
            ),
            selected._services.backup.capture(
                expected_history=history,
                native_tool_directory=Path("/native/tools"),
                archive_path=self.root / "core.dump",
            ) as captured,
        ):
            self.assertEqual(captured.fingerprint.history, history)
            self.assertTrue(
                any(
                    name.startswith("bmo_") and count
                    for name, count in captured.fingerprint.table_counts
                )
            )
        reopened = select_core_storage(self.home, vault=self.vault)
        with (
            reopened.conversation_storage().session(readonly=True) as session,
            session.read_snapshot(),
        ):
            self.assertEqual(session.admitted_history, history)
            self.assertEqual(session.history.current(), history)
        with (
            reopened.plugin_configuration_storage().session(readonly=True) as session,
            session.read_snapshot(),
        ):
            self.assertEqual(session.admitted_history, history)
        self.assertEqual(reopened.browser_binding_storage().list_for_installation(str(uuid4())), ())
        with (
            personal_storage_maintenance(self.home) as custody,
            exclusive_history(self.home, custody=custody, binding=self.history_binding) as anchor,
        ):
            anchor.close_admission(restore_id=str(uuid4()), intent_digest="d" * 64)
        with self.assertRaises(CoreStorageUnavailable):
            select_core_storage(self.home, vault=self.vault)
        with self.assertRaises(CoreStorageUnavailable):
            reopened.memory_native_vector_layouts().prepare_initial_layout(request)
