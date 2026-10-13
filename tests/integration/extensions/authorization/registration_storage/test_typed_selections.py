"""A typed consumer joins its selected registration, connection and active steward."""

import os
import unittest

from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.governance.authorizations.registration.selections import (
    ClientSelectionUnavailable,
    inspect_oauth_registration_selection,
)
from tests.integration.extensions.authorization.registration_storage.fixture import storage
from tests.integration.extensions.authorization.registration_storage.typed_selection_fixture import (
    STEWARD,
    TypedSelectionFixture,
)


class TypedSelectionContract(TypedSelectionFixture):
    def test_typed_choice_reopens_with_exact_steward_contract_and_registration(self):
        selected = self.select()
        self.assertEqual(selected.payload["consumer_class"], "typed_capability")
        self.assertEqual(
            selected.payload["consumer_binding"]["contract_steward_plugin_id"], STEWARD
        )
        self.assertEqual(selected.payload["consumer_binding"]["provider_id"], self.source_id)
        self.assertEqual(
            inspect_oauth_registration_selection(
                home=self.home,
                selection_id=selected.payload["selection_id"],
                storage_provider=self.reopen(),
            ),
            selected,
        )

    def test_steward_deactivation_invalidates_a_prepared_choice(self):
        def revoke(*, snapshot):
            disable_plugin(
                home=self.home,
                plugin_id=STEWARD,
                command_origin="local.cli",
                storage_provider=self.provider,
            )
            return snapshot["options"][0]["option_id"]

        with self.assertRaises(ClientSelectionUnavailable):
            self.select(choose=revoke)

    def test_consumer_class_cannot_reinterpret_a_typed_provider_as_remote_mcp(self):
        with self.assertRaises(ClientSelectionUnavailable):
            self.select(query=self.query | {"consumer_class": "remote_mcp"})


class SQLiteTypedSelectionTests(TypedSelectionContract, unittest.TestCase):
    setUp = TypedSelectionFixture.sqlite_setup
    reopen = storage.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "disposable PostgreSQL was not explicitly supplied",
)
class PostgreSQLTypedSelectionTests(TypedSelectionContract, unittest.TestCase):
    setUp = TypedSelectionFixture.postgres_setup
    reopen = storage.PostgreSQLConversationStorageTests.reopen
