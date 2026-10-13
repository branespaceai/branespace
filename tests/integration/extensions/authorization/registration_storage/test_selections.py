"""Explicit mounted client choice uses one selected canonical history."""

import os
import unittest
from contextlib import contextmanager
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.governance.authorizations.registration.clients import (
    ClientRegistrationDeclined,
    ClientRegistrationUnavailable,
    inspect_oauth_client_registration,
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
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.selection_events import (
    SELECTION_EVENTS,
)
from tests.integration.extensions.authorization.registration_storage.fixture import storage
from tests.integration.extensions.authorization.registration_storage.selection_fixture import (
    CHOOSE,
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

    def test_custom_source_requires_operator_registration_then_explicit_client_choice(self):
        commands, query, arguments = self.custom()
        with self.assertRaises(ClientRegistrationRequired), patch(CHOOSE) as choose:
            self.select(query=query, choose=choose)
        choose.assert_not_called()
        with patch(REVIEW, return_value=True):
            registration = commands.register_from_controlling_terminal(**arguments)
        self.assertEqual(self.facts(), ())
        selected = self.select(query=query)
        self.assertEqual(
            selected.payload["registration_id"], registration.payload["registration_id"]
        )
        self.assertEqual(
            inspect_oauth_client_registration(
                home=self.home,
                registration_id=registration.payload["registration_id"],
                storage_provider=self.reopen(),
            ),
            registration,
        )
        self.assertEqual(
            inspect_oauth_registration_selection(
                home=self.home,
                selection_id=selected.payload["selection_id"],
                storage_provider=self.reopen(),
            ),
            selected,
        )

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

    def test_expired_prepared_choice_cannot_publish(self):
        commands = self.selection_commands()
        with self.mounted.open_operation_scope() as scope:
            prepared = commands.prepare(runtime_scope=scope, **self.query)
            self.assertEqual(self.facts(), ())
            prepared.monotonic_end = 0
            with self.assertRaises(ClientSelectionUnavailable):
                commands.select_prepared(
                    prepared, prepared.snapshot["options"][0]["option_id"], runtime_scope=scope
                )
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

    def test_connection_change_between_review_and_choice_prevents_publication(self):
        def change(*, snapshot):
            self.edit_connection()
            return snapshot["options"][0]["option_id"]

        with self.assertRaises(ClientSelectionUnavailable):
            self.select(choose=change)
        self.assertEqual(self.facts(), ())

    def test_owner_deactivation_between_review_and_choice_prevents_publication(self):
        def change(*, snapshot):
            disable_plugin(
                home=self.home,
                plugin_id=self.data["id"],
                command_origin="local.cli",
                storage_provider=self.provider,
            )
            return snapshot["options"][0]["option_id"]

        with self.assertRaises(ClientSelectionUnavailable):
            self.select(choose=change)
        self.assertEqual(self.facts(), ())

    def test_callback_change_is_rejected_before_choice(self):
        with self.assertRaises(ClientSelectionUnavailable), patch(CHOOSE) as choose:
            self.selection_commands(core_port=8766).select_from_controlling_terminal(**self.query)
        choose.assert_not_called()
        self.assertEqual(self.facts(), ())

    def test_selected_provider_failure_is_explicit_and_never_uses_another_provider(self):
        class UnavailableProvider:
            calls = 0

            @contextmanager
            def session(owner, *, readonly=False):
                owner.calls += 1
                raise RuntimeError("private_driver_diagnostic")
                yield

        unavailable = UnavailableProvider()
        with self.assertRaises(ClientSelectionUnavailable) as failure, patch(CHOOSE) as choose:
            self.selection_commands(storage_provider=unavailable).select_from_controlling_terminal(
                **self.query
            )
        choose.assert_not_called()
        self.assertEqual(unavailable.calls, 1)
        self.assertNotIn("private_driver_diagnostic", str(failure.exception))
        self.assertEqual(self.facts(), ())

    def test_custom_source_change_invalidates_options_and_requires_new_registration_review(self):
        commands, query, arguments = self.custom()
        with patch(REVIEW, return_value=True):
            commands.register_from_controlling_terminal(**arguments)
        updated = []

        def change(*, snapshot):
            result = self.custom_commands.update(
                source_brane_id=query["source_id"],
                expected_revision=query["expected_source_revision"],
                connection_id=self.connection.connection_id,
                public_name="Changed source",
                endpoint_setting_field="endpoint",
                authentication_class="oauth_bearer",
                idempotency_key=str(uuid4()),
                command_origin="local.cli",
            )
            updated.append(result.source)
            return snapshot["options"][0]["option_id"]

        with self.assertRaises(ClientSelectionUnavailable):
            self.select(query=query, choose=change)
        with self.assertRaises(ClientRegistrationRequired):
            self.select(query=query | {"expected_source_revision": updated[0].revision})
        self.assertEqual(self.facts(), ())

    def test_registration_replacement_during_choice_cannot_substitute_an_unreviewed_client(self):
        commands, query, arguments = self.custom()
        with patch(REVIEW, return_value=True):
            commands.register_from_controlling_terminal(**arguments)

        def replace(*, snapshot):
            with patch(REVIEW, return_value=True):
                commands.register_from_controlling_terminal(
                    **(arguments | {"fields": arguments["fields"] | {"client_id": "replacement"}})
                )
            return snapshot["options"][0]["option_id"]

        with self.assertRaises(ClientSelectionUnavailable):
            self.select(query=query, choose=replace)
        self.assertEqual(self.facts(), ())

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
