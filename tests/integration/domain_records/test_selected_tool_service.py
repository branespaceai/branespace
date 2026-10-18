"""Real plugin host-service effects retain selected storage and private authority."""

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
from tests.integration.domain_records.test_domain_record_tool_service import _open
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

        captured = []

        def update():
            (record,) = self.read_contacts().records
            captured.append(record.record_id)
            return dict(
                operation="update",
                record_type_id="crm.contact.v2",
                record_id=record.record_id,
                expected_revision=1,
                document=insert_contact()["document"] | {"full_name": "Changed after report"},
            )

        def remove():
            return dict(
                operation="delete",
                record_type_id="crm.contact.v2",
                record_id=captured[0],
                expected_revision=2,
            )

        with patch.object(
            _UncachedProfileMetadata,
            "materialize",
            side_effect=AssertionError(
                "Historical references unexpectedly bypassed the metadata cache"
            ),
        ):
            turn = self.run_statements(
                [
                    insert_contact(),
                    {
                        "operation": "report",
                        "title": "Captured contacts",
                        "query_description": "The original contact names",
                        "select": {
                            "record_type_id": "crm.contact.v2",
                            "limit": 5,
                            "where": {"field": "full_name", "op": "contains", "value": "Selected"},
                            "order_by": [{"field": "full_name", "direction": "asc"}],
                        },
                    },
                    update,
                    remove,
                ]
            )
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
        from branespace.bootstrap.home.paths import ensure_home
        from tests.integration.agents.function_tool_preparation.storage.fixture import arrange
        from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture

        test.native_records = PostgreSQLRestoreFixture()
        test.addCleanup(test.native_records.doCleanups)
        test.native_records.setUp()
        test.home = ensure_home(Path(test.enterContext(tempfile.TemporaryDirectory())))
        test.provider = test.reopen()
        arrange(test)

    def reopen(self):
        return self.native_records.provider()
