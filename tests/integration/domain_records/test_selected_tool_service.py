"""Real plugin host-service effects retain selected storage and private authority."""

import asyncio
import os
import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.extensions.domain_records import authority, tool_service
from branespace.app.services.extensions.domain_records.tool_service import (
    DomainRecordServiceUnavailable,
)
from branespace.app.services.extensions.management.settings import replace_plugin_settings
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.domain_records.selected_tool_fixture import (
    SelectedRecordToolFixture,
    insert_contact,
)
from tests.integration.domain_records.test_domain_record_tool_service import (
    GenericApplicationContract,
    _open,
)
from tests.integration.substrate.persistence.test_conversation_storage import (
    ConversationStorageContract,
)


class SelectedRecordToolContract(SelectedRecordToolFixture):
    def test_actual_crm_worker_creates_and_reads_private_record(self):
        turn = self.run_statements(
            [
                insert_contact(),
                {
                    "operation": "select",
                    "record_type_id": "crm.contact.v2",
                    "fields": ["full_name"],
                },
            ]
        )
        self.assertEqual(turn.state.value, "completed")
        self.assertEqual(len(self.model_responses), 3)
        self.assertEqual(len(self.displays), 2)
        (record,) = self.read_contacts().records
        self.assertEqual(
            self.read_contact(record.record_id).document["full_name"], "Selected private contact"
        )
        self.assertEqual(
            [e.payload["effect_certainty"] for e in self.tool_settlements()],
            ["confirmed", "no_effect"],
        )
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertIsNotNone(
                session.ownership.get_owned(record.record_id, self.records.principal)
            )

    def test_actual_crm_updates_conflicts_and_tombstones_without_extra_effects(self):
        def update():
            (record,) = self.read_contacts().records
            return dict(
                operation="update",
                record_type_id="crm.contact.v2",
                record_id=record.record_id,
                expected_revision=1,
                document=insert_contact()["document"] | {"notes": "Revised"},
            )

        def remove():
            (record,) = self.read_contacts().records
            self.assertEqual(record.revision, 2)
            self.assertEqual(self.read_contact(record.record_id).document["notes"], "Revised")
            return dict(
                operation="delete",
                record_type_id="crm.contact.v2",
                record_id=record.record_id,
                expected_revision=2,
            )

        turn = self.run_statements([insert_contact(), update, update, remove])
        self.assertEqual(turn.state.value, "completed")
        self.assertEqual(self.read_contacts().records, ())
        self.assertEqual(len(self.displays), 4)
        self.assertEqual(len(self.model_responses), 5)
        self.assertEqual(
            [e.payload["effect_certainty"] for e in self.tool_settlements()],
            ["confirmed", "confirmed", "no_effect", "confirmed"],
        )

    def test_captured_contact_revision_resolves_after_replacement_and_tombstone(self):
        captured = []

        def update():
            (record,) = self.read_contacts().records
            captured.append(record.record_id)
            return dict(
                operation="update",
                record_type_id="crm.contact.v2",
                record_id=record.record_id,
                expected_revision=1,
                document=insert_contact()["document"] | {"full_name": "Revised contact"},
            )

        def remove():
            return dict(
                operation="delete",
                record_type_id="crm.contact.v2",
                record_id=captured[0],
                expected_revision=2,
            )

        turn = self.run_statements([insert_contact(), update, remove])
        self.assertEqual(turn.state.value, "completed")
        self.assertEqual(self.read_contacts().records, ())
        request = self.record_type.schema_request
        arguments = dict(request=request, record_type_id="crm.contact.v2", record_id=captured[0])
        with self.records.snapshot() as session:
            first = session.record_fields.resolve_version(**arguments, revision=1)
            second = session.record_fields.resolve_version(**arguments, revision=2)
            self.assertNotEqual(first.version_id, second.version_id)
            self.assertNotEqual(first.lifecycle_event_id, second.lifecycle_event_id)
            for version, name in ((first, "Selected private contact"), (second, "Revised contact")):
                document = session.record_fields.read(
                    request=request, record_type_id="crm.contact.v2", version=version.key
                )
                self.assertEqual(document["full_name"], name)
            self.assertIsNone(session.record_fields.resolve_version(**arguments, revision=3))
            self.assertIsNone(
                session.record_fields.resolve_version(
                    **(arguments | {"record_type_id": "crm.account.v1"}), revision=1
                )
            )
            for revision in (0, -1, True, "1"):
                with self.subTest(revision=revision), self.assertRaises(ValueError):
                    session.record_fields.resolve_version(**arguments, revision=revision)
        with self.records.snapshot() as reopened:
            self.assertEqual(reopened.record_fields.resolve_version(**arguments, revision=1), first)

    def test_actual_crm_report_preserves_typed_query_and_exact_source_version(self):
        from branespace.app.services.agents.tools.preparation.profile import (
            _UncachedProfileMetadata,
        )
        from branespace.app.services.extensions.domain_records.queries import (
            query_domain_records,
            read_domain_record,
        )
        from branespace.kernel.domain.extensions.domain_records import (
            domain_record_declaration_digest,
        )

        with patch.object(
            _UncachedProfileMetadata,
            "materialize",
            side_effect=AssertionError(
                "Historical references unexpectedly bypassed the metadata cache"
            ),
        ):
            turn, captured = self.capture_contact_report_history()
        self.assertEqual(turn.state.value, "completed")
        self.assertEqual(
            [e.payload["effect_certainty"] for e in self.tool_settlements()],
            ["confirmed", "confirmed", "confirmed", "confirmed"],
        )
        self.assertEqual(self.read_contacts().records, ())
        declaration = next(
            item
            for item in self.record_type.schema_request.declarations
            if item.record_type_id == "crm.query_report.v2"
        )
        arguments = self.record_arguments() | {
            "record_type_id": declaration.record_type_id,
            "declaration_digest": domain_record_declaration_digest(
                self.record_type.declaring_plugin_id, declaration
            ),
        }
        (saved,) = query_domain_records(**arguments, limit=50, cursor=None).records
        report = read_domain_record(**arguments, record_id=saved.record_id)
        document = report.document
        self.assertEqual(document["schema_version"], 2)
        self.assertNotIn("query_json", document)
        self.assertEqual(document["row_projection"], "crm.contact.summary.v1")
        self.assertEqual(document["rows"][0]["record_id"], captured[0])
        self.assertEqual(document["rows"][0]["revision"], 1)
        self.assertEqual(document["rows"][0]["full_name"], "Selected private contact")
        predicate = document["query"]["conditions"][0]
        self.assertEqual(predicate["field"], "full_name")
        self.assertEqual(predicate["values"][0]["string_value"], "Selected")
        self.assertEqual(document["query"]["order_by"][0]["direction"], "asc")
        with self.records.snapshot() as session:
            source = session.record_fields.resolve_version(
                request=self.record_type.schema_request,
                record_type_id="crm.contact.v2",
                record_id=captured[0],
                revision=1,
            )
            self.assertIsNotNone(source)
            self.assertEqual(
                session.record_fields.read(
                    request=self.record_type.schema_request,
                    record_type_id="crm.contact.v2",
                    version=source.key,
                )["full_name"],
                document["rows"][0]["full_name"],
            )

    def test_denied_tool_never_enters_record_commands(self):
        with patch.object(
            tool_service, "create_domain_record", side_effect=AssertionError("Unapproved mutation")
        ):
            turn = self.run_statements([insert_contact()], decision=False)
        self.assertEqual(turn.state.value, "completed")
        self.assertEqual(self.read_contacts().records, ())
        self.assertEqual(self.tool_settlements(), ())
        self.assertEqual(len(self.displays), 1)

    def test_lost_actual_record_commit_acknowledgement_stops_without_replay(self):
        original = tool_service.create_domain_record
        injected = []

        def create(**values):
            storage = values["storage"]
            transaction = storage.transaction

            @contextmanager
            def lose_acknowledgement(session):
                with transaction(session) as scope:
                    yield scope
                injected.append("committed")
                raise TransactionCommitOutcomeUnknownError("Synthetic lost record acknowledgement")

            with patch.object(storage, "transaction", lose_acknowledgement):
                return original(**values)

        with patch.object(tool_service, "create_domain_record", create):
            turn = self.run_statements([insert_contact()])
        self.assertEqual(injected, ["committed"])
        self.assertEqual(turn.state.value, "outcome_unknown")
        self.assertEqual(len(self.read_contacts().records), 1)
        self.assertEqual(len(self.model_responses), 1)
        self.assertEqual(self.tool_settlements(), ())
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            (invocation,) = session.tool_invocations.list_for_run(turn.run_id)
            self.assertIsNotNone(invocation.dispatch_event_id)
            self.assertIsNone(invocation.settlement)
            self.assertIsNone(invocation.settlement_event_id)
            self.assertEqual(invocation.move.state.value, "running")
            self.assertEqual(
                len(session.runtime.read_moves_for_run(run_id=turn.run_id, limit=10)), 2
            )

    def test_prepared_service_retains_false_valued_provider_and_history(self):
        provider = self.reopen()

        class Provider:
            def __bool__(self):
                return False

            def session(self, **values):
                return provider.session(**values)

            def phase_session(self, **values):
                return provider.phase_session(**values)

        selected = Provider()
        prepared = self.prepare_record_service(provider=selected)
        self.assertIs(prepared._storage.provider, selected)
        adapter, sdk, effects, _ = _open(prepared)
        self.addCleanup(adapter.close)
        self.assertEqual(sdk.query(record_type_id="crm.contact.v2")["records"], ())
        wrong = replace(
            prepared._storage.history,
            identity=replace(prepared._storage.history.identity, store_id=str(uuid4())),
        )
        with (
            patch.object(prepared._storage, "history", wrong),
            self.assertRaises(DomainRecordServiceUnavailable),
        ):
            sdk.query(record_type_id="crm.contact.v2")
        self.assertEqual(effects, [])

    def test_changed_personal_principal_cannot_retarget_live_record_service(self):
        prepared = self.prepare_record_service()
        adapter, sdk, effects, _ = _open(prepared)
        self.addCleanup(adapter.close)
        foreign = ConversationStorageContract.provision_scope(self)
        provider = prepared._storage.provider

        class ChangedIdentity:
            @contextmanager
            def session(self, **values):
                with provider.session(**values) as session:
                    identity = replace(
                        session.local_identity.read(),
                        principal_id=foreign.principal_id,
                        private_space_id=foreign.private_space_id,
                    )
                    with (
                        patch.object(session.local_identity, "read", return_value=identity),
                        patch.object(
                            session.structured_content,
                            "read",
                            side_effect=AssertionError("Private content read"),
                        ),
                    ):
                        yield session

            @contextmanager
            def phase_session(self, **values):
                with provider.phase_session(**values) as owner:

                    class ChangedPhase:
                        @contextmanager
                        def admitted_read(self):
                            with owner.admitted_read() as (session, history):
                                identity = replace(
                                    session.local_identity.read(),
                                    principal_id=foreign.principal_id,
                                    private_space_id=foreign.private_space_id,
                                )
                                with (
                                    patch.object(
                                        session.local_identity, "read", return_value=identity
                                    ),
                                    patch.object(
                                        session.structured_content,
                                        "read",
                                        side_effect=AssertionError("Private content read"),
                                    ),
                                ):
                                    yield session, history

                    yield ChangedPhase()

        with patch.object(prepared._storage, "provider", ChangedIdentity()):
            with self.assertRaises(DomainRecordServiceUnavailable):
                sdk.query(record_type_id="crm.contact.v2")
            with self.assertRaises(DomainRecordServiceUnavailable):
                sdk.create(record_type_id="crm.contact.v2", document=insert_contact()["document"])
        self.assertEqual(effects, [])
        self.assertEqual(self.read_contacts().records, ())

    def test_local_legacy_binding_uses_selected_settings_history(self):
        settings = dict(
            home=self.home,
            plugin_source_roots=(self.root,),
            plugin_id=self.record_type.declaring_plugin_id,
            settings={"storage_mode": "local"},
            command_origin="local.cli",
            storage_provider=self.provider,
        )
        first = replace_plugin_settings(**settings, expected_revision=None)

        def legacy(records, *, selected):
            return authority._local_coordinate_digest(
                records, selected=selected, settings_revision=selected.settings_revision
            )

        with patch.object(tool_service, "local_domain_record_authority_coordinate_digest", legacy):
            fingerprint = self.prepare_record_service().fingerprint
        replace_plugin_settings(**settings, expected_revision=first.revision)
        current = self.prepare_record_service()
        self.assertNotEqual(fingerprint, current.fingerprint)
        self.assertTrue(current.accepts_binding_fingerprint(fingerprint))
        current.require_current()
        self.assertFalse(current.accepts_binding_fingerprint("sha256:" + "f" * 64))


class SQLiteRecordToolTests(SelectedRecordToolContract, unittest.TestCase):
    def setUp(self):
        self.setup_records(test_profile.SQLiteProfileTests.setUp)

    def test_personal_snapshot_restores_report_history_from_one_database(self):
        from branespace.app.services.backups.commands import (
            create_node_snapshot,
            restore_node_snapshot,
        )
        from branespace.app.services.backups.queries import verify_node_snapshot
        from branespace.app.services.extensions.domain_records.queries import (
            query_domain_records,
            read_domain_record,
        )
        from branespace.kernel.domain.extensions.domain_records import (
            domain_record_declaration_digest,
        )

        turn, (contact_id,) = self.capture_contact_report_history()
        self.assertEqual(turn.state.value, "completed")
        request = self.record_type.schema_request
        declaration = next(
            item for item in request.declarations if item.record_type_id == "crm.query_report.v2"
        )
        arguments = self.record_arguments() | {
            "record_type_id": declaration.record_type_id,
            "declaration_digest": domain_record_declaration_digest(request.plugin_id, declaration),
        }
        (saved,) = query_domain_records(**arguments, limit=50, cursor=None).records
        original = read_domain_record(**arguments, record_id=saved.record_id)
        with self.records.snapshot() as session:
            source = session.record_fields.resolve_version(
                request=request, record_type_id="crm.contact.v2", record_id=contact_id, revision=1
            )
        asyncio.run(self.mounted.stop())
        directory = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        snapshot, restored = directory / "snapshot", directory / "restored"
        create_node_snapshot(app_home=self.home, destination=snapshot, node_is_stopped=True)
        verified = verify_node_snapshot(snapshot)
        self.assertEqual([entry.path for entry in verified.databases], ["data/branespace.sqlite3"])
        restore_node_snapshot(snapshot_path=snapshot, app_home=restored)
        reader = self.enterContext(authority.CoreLocalRecordStorage(restored))
        arguments.update(app_home=restored, storage=reader)
        recovered = read_domain_record(**arguments, record_id=saved.record_id)
        self.assertEqual(recovered.document, original.document)
        self.assertEqual(recovered.record.record_id, saved.record_id)
        with reader.snapshot() as session:
            session.record_fields.require_prepared(request)
            self.assertEqual(
                session.record_fields.resolve_version(
                    request=request,
                    record_type_id="crm.contact.v2",
                    record_id=contact_id,
                    revision=1,
                ),
                source,
            )
            self.assertEqual(
                session.record_fields.read(
                    request=request, record_type_id="crm.contact.v2", version=source.key
                )["full_name"],
                recovered.document["rows"][0]["full_name"],
            )
        self.assertEqual(reader.principal, self.records.principal)

    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "disposable PostgreSQL required",
)
class PostgreSQLRecordToolTests(SelectedRecordToolContract, unittest.TestCase):
    def setUp(self):
        self.setup_records(self.setup_native_records)

    @staticmethod
    def setup_native_records(test):
        from tests.integration.domain_records.selected_tool_fixture import (
            setup_selected_native_records,
        )
        from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture

        setup_selected_native_records(test, PostgreSQLRestoreFixture())

    def reopen(self):
        return self.native_records.provider()

    def test_native_restore_preserves_report_history_and_removes_later_prepared_tables(self):
        from branespace.app.services.extensions.domain_records.queries import (
            query_domain_records,
            read_domain_record,
        )
        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.data_layer.postgresql.database.native_tools import (
            export_core,
            prepare_replacement,
        )
        from branespace.data_layer.postgresql.database.object_manifest import capture_object_roster
        from branespace.data_layer.postgresql.extensions.record_schema import schema_plan
        from branespace.kernel.domain.domain_records.storage import RecordSchemaRequest
        from branespace.kernel.domain.extensions.domain_records import (
            domain_record_declaration_digest,
        )
        from tests.integration.substrate.restore.native.native_tools_fixture import (
            DockerPostgreSQLTools,
        )
        from tests.unit.extensions.test_native_record_fields import PLUGIN, record_declaration

        turn, (contact_id,) = self.capture_contact_report_history()
        self.assertEqual(turn.state.value, "completed")
        request = self.record_type.schema_request
        declaration = next(
            item for item in request.declarations if item.record_type_id == "crm.query_report.v2"
        )
        arguments = self.record_arguments() | {
            "record_type_id": declaration.record_type_id,
            "declaration_digest": domain_record_declaration_digest(request.plugin_id, declaration),
        }
        (saved,) = query_domain_records(**arguments, limit=50, cursor=None).records
        original = read_domain_record(**arguments, record_id=saved.record_id)
        with self.records.snapshot() as session:
            source = session.record_fields.resolve_version(
                request=request, record_type_id="crm.contact.v2", record_id=contact_id, revision=1
            )
        self.assertEqual(original.document["rows"][0]["revision"], 1)
        self.assertEqual(self.read_contacts().records, ())
        asyncio.run(self.mounted.stop())

        native = self.native_records
        history = native.enroll()
        old_reader = authority.CoreLocalRecordStorage(
            self.home, provider=native.provider(history), expected_history=history
        )
        arguments["storage"] = old_reader
        self.assertEqual(
            read_domain_record(**arguments, record_id=saved.record_id).document, original.document
        )
        namespace = native.bound_namespace(history)
        departed = namespace.drain()
        directory = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        archive = directory / "crm.dump"
        tools = DockerPostgreSQLTools(native.operator)
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            self.assertEqual(capture_object_roster(snapshot), ())
            artifact = export_core(snapshot, tools, native.operator, archive)
        self.assertTrue(
            any(name.startswith("dr_") for name, _ in artifact.fingerprint.table_counts)
        )

        # A later plugin preparation must disappear when restoring this older
        # archive; it cannot survive as an unowned table or stale runtime grant.
        later = RecordSchemaRequest(
            PLUGIN, "1.0.0", "sha256:" + "b" * 64, None, (record_declaration("after_backup"),)
        )
        later_tables = {
            item.name
            for group in schema_plan(later).objects
            for item in group
            if item.kind == "table"
        }
        with namespace.maintenance() as custody:
            custody.prepare_record_schema(later)
        departed = namespace.drain()
        transition = replace(
            native.transition(history, departed),
            backup_digest=artifact.archive_digest,
            fingerprint_digest=artifact.fingerprint.digest,
            backup_event_id=artifact.fingerprint.event_id,
            backup_event_sequence=artifact.fingerprint.event_sequence,
        )
        with namespace.restoration(expected_history=history, departed=departed) as lease:
            with prepare_replacement(
                lease,
                tools,
                native.operator,
                archive,
                artifact.archive_digest,
                artifact.fingerprint,
            ) as prepared:
                self.assertEqual(prepared.replace(), artifact.fingerprint)
            with lease.transaction() as (_session, scope):
                restored = lease.publish_history(transition, scope=scope)
        namespace.finish_restoration(transition, restored)
        with self.assertRaises(authority.DomainRecordAuthorityUnavailable):
            read_domain_record(**arguments, record_id=saved.record_id)
        reader = authority.CoreLocalRecordStorage(
            self.home, provider=native.provider(restored), expected_history=restored
        )
        arguments["storage"] = reader
        recovered = read_domain_record(**arguments, record_id=saved.record_id)
        self.assertEqual(recovered.document, original.document)
        self.assertEqual(recovered.record.record_id, saved.record_id)
        with reader.snapshot() as session:
            session.record_fields.require_prepared(request)
            self.assertEqual(
                session.record_fields.resolve_version(
                    request=request,
                    record_type_id="crm.contact.v2",
                    record_id=contact_id,
                    revision=1,
                ),
                source,
            )
            self.assertEqual(
                session.record_fields.read(
                    request=request, record_type_id="crm.contact.v2", version=source.key
                )["full_name"],
                recovered.document["rows"][0]["full_name"],
            )
        with open_connection(native.operator) as connection:
            names = {
                row["tablename"]
                for row in connection.execute(
                    "SELECT tablename FROM pg_tables WHERE schemaname=current_schema()"
                )
            }
        self.assertFalse(names & later_tables)
        with native.provider(restored).session(readonly=True) as session, session.read_snapshot():
            # Opening the runtime session revalidates its exact grants, including
            # removal of permissions for the later preparation.
            session.record_fields.require_prepared(request)
        self.assertEqual(reader.principal, old_reader.principal)


@unittest.skipUnless(os.environ.get("BRANESPACE_TEST_ORACLE_FIXTURE"), "disposable Oracle required")
class OracleRecordToolTests(SelectedRecordToolContract, unittest.TestCase):
    def test_native_archive_restores_report_and_exact_contact_history(self):
        from branespace.data_layer.oracle.runtime import archive
        from tests.integration.substrate.restore.oracle.test_record_lifecycle import (
            disposable_profile,
        )

        # R&D capture from this fresh schema; the release profile stays unchanged.
        disposable_profile(self.native_records)
        self.assert_native_archive_preserves_report(archive)

    def setUp(self):
        self.setup_records(self.setup_native_records)

    @staticmethod
    def setup_native_records(test):
        from tests.integration.domain_records.selected_tool_fixture import (
            setup_selected_native_records,
        )
        from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture

        setup_selected_native_records(test, OracleRestoreFixture())

    def reopen(self):
        return self.native_records.provider()


@unittest.skipUnless(os.environ.get("BRANESPACE_TEST_MYSQL_FIXTURE"), "disposable MySQL required")
class MySQLRecordToolTests(SelectedRecordToolContract, unittest.TestCase):
    def test_native_archive_restores_report_and_exact_contact_history(self):
        from branespace.data_layer.mysql.runtime import archive
        from tests.integration.substrate.restore.mysql.test_record_lifecycle import (
            disposable_profile,
        )

        # R&D capture from this fresh schema; the release profile stays unchanged.
        disposable_profile(self.native_records)
        self.assert_native_archive_preserves_report(archive)

    def setUp(self):
        self.setup_records(self.setup_native_records)

    @staticmethod
    def setup_native_records(test):
        from tests.integration.domain_records.selected_tool_fixture import (
            setup_selected_native_records,
        )
        from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture

        setup_selected_native_records(test, MySQLRestoreFixture())

    def reopen(self):
        return self.native_records.provider()


@unittest.skipUnless(os.environ.get("BRANESPACE_TEST_MYSQL_FIXTURE"), "disposable MySQL required")
class MySQLGenericApplicationTests(GenericApplicationContract, unittest.TestCase):
    """Actual selected native owner running the unfamiliar public app contract."""

    def prepare_generic_apps(self, *, collide_declarations=False):
        from branespace.bootstrap.home.paths import ensure_home
        from branespace.data_layer.mysql.transactions.connections import MySQLRuntimeConnections
        from tests.integration.domain_records.selected_tool_fixture import GenericApplicationFixture
        from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture

        native = MySQLRestoreFixture()
        self.addCleanup(native.doCleanups)
        native.setUp()
        home = ensure_home(Path(self.enterContext(tempfile.TemporaryDirectory())))
        resources = MySQLRuntimeConnections(native.runtime, expected_revision=native.revision)
        self.addCleanup(resources.close)
        provider = replace(native.provider(), resources=resources)

        def prepare(request):
            native.namespace.drain()
            with native.namespace.maintenance() as custody:
                return custody.prepare_record_schema(request)

        return GenericApplicationFixture(
            self,
            home=home,
            provider=provider,
            prepare_schema=prepare,
            collide_declarations=collide_declarations,
        )


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_SQLSERVER_FIXTURE"), "disposable SQL Server required"
)
class SQLServerGenericApplicationTests(GenericApplicationContract, unittest.TestCase):
    def prepare_generic_apps(self, *, collide_declarations=False):
        from branespace.bootstrap.home.paths import ensure_home
        from tests.integration.domain_records.selected_tool_fixture import GenericApplicationFixture
        from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture
        from tests.support.substrate.sqlserver import restore_fixture_runtime_artifact_acls

        native = SQLServerRestoreFixture()
        self.addCleanup(native.doCleanups)
        native.setUp()
        home = ensure_home(Path(self.enterContext(tempfile.TemporaryDirectory())) / "home")
        self.addCleanup(restore_fixture_runtime_artifact_acls, home)

        def prepare(request):
            native.namespace.drain()
            with native.namespace.maintenance() as custody:
                return custody.prepare_record_schema(request)

        return GenericApplicationFixture(
            self,
            home=home,
            provider=native.provider(),
            prepare_schema=prepare,
            collide_declarations=collide_declarations,
        )


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "disposable PostgreSQL required",
)
class PostgreSQLGenericApplicationTests(GenericApplicationContract, unittest.TestCase):
    """Unfamiliar public apps share one pinned native owner across callbacks."""

    def prepare_generic_apps(self, *, collide_declarations=False):
        from branespace.bootstrap.home.paths import ensure_home
        from branespace.data_layer.postgresql.database.connection import PostgreSQLConnectionOwner
        from branespace.kernel.domain.substrate.storage import CoreStorageRevision
        from tests.integration.domain_records.selected_tool_fixture import GenericApplicationFixture
        from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture

        native = PostgreSQLRestoreFixture()
        self.addCleanup(native.doCleanups)
        native.setUp()
        history = native.enroll()
        revision = CoreStorageRevision(
            native.identity, 1, "2" * 64, native.identity.bootstrap_digest
        )
        resources = PostgreSQLConnectionOwner(
            native.runtime, expected_revision=revision, expected_history=history
        )
        self.addCleanup(resources.close)
        provider = replace(
            native.provider(history), expected_revision=revision, connection_owner=resources
        )
        namespace = native.bound_namespace(history)
        home = ensure_home(Path(self.enterContext(tempfile.TemporaryDirectory())))

        def prepare(request):
            namespace.drain()
            with namespace.maintenance() as custody:
                return custody.prepare_record_schema(request)

        return GenericApplicationFixture(
            self,
            home=home,
            provider=provider,
            prepare_schema=prepare,
            collide_declarations=collide_declarations,
        )


@unittest.skipUnless(os.environ.get("BRANESPACE_TEST_ORACLE_FIXTURE"), "disposable Oracle required")
class OracleGenericApplicationTests(GenericApplicationContract, unittest.TestCase):
    """Unfamiliar apps use one retained selected Oracle owner and public SDK."""

    def prepare_generic_apps(self, *, collide_declarations=False):
        from branespace.bootstrap.home.paths import ensure_home
        from tests.integration.domain_records.selected_tool_fixture import GenericApplicationFixture
        from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture

        native = OracleRestoreFixture()
        self.addCleanup(native.doCleanups)
        native.setUp()
        home = ensure_home(Path(self.enterContext(tempfile.TemporaryDirectory())))

        def prepare(request):
            native.namespace.drain()
            with native.namespace.maintenance() as custody:
                return custody.prepare_record_schema(request)

        return GenericApplicationFixture(
            self,
            home=home,
            provider=native.provider(),
            prepare_schema=prepare,
            collide_declarations=collide_declarations,
        )
