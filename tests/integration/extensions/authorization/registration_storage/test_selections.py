"""Explicit mounted client choice uses one selected canonical history."""

import os
import unittest
from contextlib import contextmanager
from unittest.mock import patch

from branespace.app.services.governance.authorizations.registration.clients import (
    ClientRegistrationDeclined,
    ClientRegistrationUnavailable,
)
from branespace.app.services.governance.authorizations.registration.selections import (
    ClientRegistrationRequired,
    ClientSelectionDeclined,
    ClientSelectionOutcomeUnknown,
    ClientSelectionUnavailable,
    inspect_oauth_registration_selection,
)
from branespace.app.services.governance.connections import update_connection
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from branespace.kernel.services.connections.oauth._journals.selection_events import (
    SELECTION_EVENTS,
)
from tests.integration.extensions.authorization.registration_storage.fixture import storage
from tests.integration.extensions.authorization.registration_storage.selection_fixture import (
    REVIEW,
    SelectionFixture,
)


class SelectionContract(SelectionFixture):
    def facts(self):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            return session.events.list_events_by_type(event_types=SELECTION_EVENTS)

    def edit_connection(self):
        return update_connection(
            home=self.home,
            plugin_source_roots=self.roots,
            connection_id=self.connection.connection_id,
            display_name="Changed connection",
            settings={"endpoint": "https://mcp.example/mcp"},
            secret_refs={},
            command_origin="local.cli",
            storage_provider=self.provider,
        )

    def test_plugin_client_choice_reopens_with_exact_connection_and_registration(self):
        selected = self.select()
        self.assertEqual(selected.payload["connection_id"], self.connection.connection_id)
        self.assertEqual(selected.payload["consumer_class"], "remote_mcp")
        reopened = inspect_oauth_registration_selection(
            home=self.home,
            selection_id=selected.payload["selection_id"],
            storage_provider=self.reopen(),
        )
        self.assertEqual(reopened, selected)

    def test_operator_decline_and_connection_drift_during_review_publish_nothing(self):
        commands, query, arguments = self.custom()
        with patch(REVIEW, return_value=False), self.assertRaises(ClientRegistrationDeclined):
            commands.register_from_controlling_terminal(**arguments)

        def drift(**_):
            self.edit_connection()
            return True

        with patch(REVIEW, side_effect=drift), self.assertRaises(ClientRegistrationUnavailable):
            commands.register_from_controlling_terminal(**arguments)
        with self.assertRaises(ClientRegistrationRequired):
            self.select(query=query)
        self.assertEqual(self.facts(), ())

    def test_declined_or_invalid_option_does_not_default_to_only_available_client(self):
        with self.assertRaises(ClientSelectionDeclined):
            self.select(choose=lambda **_: None)
        with self.assertRaises(ClientSelectionUnavailable):
            self.select(choose=lambda **_: "unissued-option")
        self.assertEqual(self.facts(), ())

    def test_competing_options_consume_once_and_stale_choice_adds_no_event(self):
        commands = self.selection_commands()
        with self.mounted.open_operation_scope() as scope:
            first = commands.prepare(runtime_scope=scope, **self.query)
            second = commands.prepare(runtime_scope=scope, **self.query)
            result = commands.select_prepared(
                first, first.snapshot["options"][0]["option_id"], runtime_scope=scope
            )
            for prepared in (first, second, second):
                with self.assertRaises(ClientSelectionUnavailable):
                    commands.select_prepared(
                        prepared, prepared.snapshot["options"][0]["option_id"], runtime_scope=scope
                    )
            self.assertTrue(first.closed)
            self.assertTrue(second.closed)
        self.assertEqual(len(self.facts()), 1)
        self.assertEqual(self.facts()[0].payload["selection_id"], result.payload["selection_id"])

    def test_lost_commit_acknowledgement_consumes_request_and_readback_does_not_retry(self):
        provider = self.provider

        class LostAcknowledgement:
            lose = False

            @contextmanager
            def session(owner, *, readonly=False):
                with provider.session(readonly=readonly) as storage:
                    transaction = storage.transaction

                    @contextmanager
                    def lose_commit():
                        with transaction() as scope:
                            yield scope
                        if owner.lose:
                            owner.lose = False
                            raise TransactionCommitOutcomeUnknownError("synthetic_lost_ack")

                    with patch.object(storage, "transaction", lose_commit):
                        yield storage

        faulty = LostAcknowledgement()
        commands = self.selection_commands(storage_provider=faulty)
        with self.mounted.open_operation_scope() as scope:
            prepared = commands.prepare(runtime_scope=scope, **self.query)
            faulty.lose = True
            with self.assertRaises(ClientSelectionOutcomeUnknown) as failure:
                commands.select_prepared(
                    prepared, prepared.snapshot["options"][0]["option_id"], runtime_scope=scope
                )
            with self.assertRaises(ClientSelectionUnavailable):
                commands.select_prepared(
                    prepared, prepared.snapshot["options"][0]["option_id"], runtime_scope=scope
                )
        self.assertTrue(prepared.closed)
        self.assertIsNotNone(
            inspect_oauth_registration_selection(
                home=self.home,
                selection_id=failure.exception.selection_id,
                storage_provider=self.reopen(),
            )
        )
        self.assertEqual(len(self.facts()), 1)


class SQLiteClientSelectionTests(SelectionContract, unittest.TestCase):
    setUp = SelectionFixture.sqlite_setup
    reopen = storage.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "disposable PostgreSQL was not explicitly supplied",
)
class PostgreSQLClientSelectionTests(SelectionContract, unittest.TestCase):
    setUp = SelectionFixture.postgres_setup
    reopen = storage.PostgreSQLConversationStorageTests.reopen
