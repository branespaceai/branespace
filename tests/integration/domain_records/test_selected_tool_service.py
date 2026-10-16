"""Real plugin host-service effects retain selected storage and private authority."""

import os
import unittest
from contextlib import contextmanager
from dataclasses import replace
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
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLRecordToolTests(SelectedRecordToolContract, unittest.TestCase):
    def setUp(self):
        self.setup_records(test_profile.PostgreSQLProfileTests.setUp)

    reopen = test_profile.PostgreSQLProfileTests.reopen
