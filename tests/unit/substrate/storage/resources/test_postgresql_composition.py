"""Selected PostgreSQL ownership and logical borrowing without native connections."""

import importlib.util
import unittest
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.data_layer.common.transactions.admission import CurrentStorageObservation
from branespace.kernel.domain.extensions.preparation_changes import (
    ProfilePreparationChangeCursor,
    ProfilePreparationChangesUnavailable,
)
from branespace.kernel.domain.substrate.storage import (
    CoreHistoryAdmission,
    CoreStorageRevision,
    CoreStorageUnavailable,
    CoreStoreIdentity,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.extensions.configuration import PluginConfigurationStorageError
from branespace.plugin_api.infrastructure.core_storage_v1 import CoreStorageContext
from branespace.plugin_api.infrastructure.managed_storage_v1 import ManagedCoreStorageContext


@unittest.skipUnless(importlib.util.find_spec("psycopg"), "requires the optional PostgreSQL driver")
class PostgreSQLSelectedCompositionTests(unittest.TestCase):
    def setUp(self):
        from branespace.data_layer.postgresql.database import connection
        from branespace.data_layer.postgresql.database.destination import PostgreSQLCoreDestination

        self.credentials = SimpleNamespace(
            read_secret=Mock(side_effect=AssertionError("Unexpected credential resolution"))
        )
        self.connect = self.enterContext(
            patch.object(
                connection.psycopg,
                "connect",
                side_effect=AssertionError("Unexpected native connection"),
            )
        )
        self.destination = PostgreSQLCoreDestination(
            host="database.example.invalid",
            port=5432,
            database="composition_fixture",
            namespace="composition_fixture",
            runtime_user="fixture_runtime",
            operator_user="fixture_operator",
            runtime_secret_ref="fixture:runtime",
            operator_secret_ref="fixture:operator",
        )
        self.identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "a" * 64)
        self.revision = CoreStorageRevision(self.identity, 1, "b" * 64, "a" * 64)
        self.history = CoreHistoryAdmission(self.identity, self.identity.history_id)

    def context(self, context_type):
        return context_type(
            revision=self.revision,
            destination=self.destination.to_bytes(),
            credentials=self.credentials,
            history=self.history,
        )

    def assert_reader_binding(self, reader, owner):
        self.addCleanup(reader.close)
        self.assertIs(reader._connection_owner, owner)
        self.assertIs(reader._destination, owner.destination)
        self.assertIs(reader._expected_revision, self.revision)
        self.assertIs(reader._expected_history, self.history)
        self.assertIsNone(reader._connection)

    def assert_lazy_shutdown(self, services, owner):
        self.assertEqual(owner.state().owned, 0)
        self.assertEqual(owner.state().active, 0)
        self.credentials.read_secret.assert_not_called()
        self.connect.assert_not_called()
        services.close()
        services.close()
        self.assertTrue(owner.state().closed)
        with self.assertRaises(CoreStorageUnavailable), owner.connection(readonly=True):
            self.fail("Closed selected owner admitted a new lease")
        self.credentials.read_secret.assert_not_called()
        self.connect.assert_not_called()

    def test_replaced_destination_or_configured_pins_reject_before_credential_or_sql(self):
        from branespace.data_layer.postgresql.runtime.provider import compose_core_storage

        services = compose_core_storage(self.context(CoreStorageContext))
        self.addCleanup(services.close)
        changed_identity = replace(self.identity, store_id=str(uuid4()))
        for provider in (services.conversations, services.configuration):
            for changes in (
                {"destination": replace(provider.destination, namespace="foreign_namespace")},
                {"expected_revision": replace(self.revision, revision=2)},
                {"expected_revision": None},
                {
                    "expected_history": CoreHistoryAdmission(
                        changed_identity, changed_identity.history_id
                    )
                },
                {"expected_history": None},
            ):
                with (
                    self.subTest(provider=type(provider).__name__, fields=tuple(changes)),
                    self.assertRaises((ConversationStorageError, PluginConfigurationStorageError)),
                    replace(provider, **changes).session(readonly=True),
                ):
                    self.fail("A replaced facet reused the original selected owner")
        self.credentials.read_secret.assert_not_called()
        self.connect.assert_not_called()
        self.assertEqual(services.conversations.connection_owner.state().owned, 0)

    def test_personal_factory_shares_one_lazy_owner_across_ordinary_facets(self):
        from branespace.data_layer.postgresql.runtime.provider import compose_core_storage

        services = compose_core_storage(self.context(CoreStorageContext))
        self.addCleanup(services.close)
        owner = services.conversations.connection_owner
        self.assertIs(services.configuration.connection_owner, owner)
        self.assertIs(services.statistics._connection_owner, owner)
        self.assertIs(services.browser_bindings._connection_owner, owner)
        self.assertIs(services.configuration.destination, owner.destination)
        self.assertIs(services.statistics._destination, owner.destination)
        self.assertIs(services.browser_bindings._destination, owner.destination)
        self.assert_reader_binding(services.conversations.preparation_reader(), owner)
        self.assert_reader_binding(services.configuration.preparation_reader(), owner)
        confirmation = services.conversations.oauth_refresh_confirmation_reader()
        self.assert_reader_binding(confirmation._reader, owner)
        self.assert_lazy_shutdown(services, owner)
        with self.assertRaises(CoreStorageUnavailable), services.conversations.session():
            self.fail("A retained conversation facet bypassed selected-owner closure")

    def test_managed_factory_owns_runtime_but_keeps_operator_outside_runtime_owner(self):
        from branespace.data_layer.postgresql.runtime.provider import compose_managed_core_storage

        services = compose_managed_core_storage(self.context(ManagedCoreStorageContext))
        self.addCleanup(services.close)
        owner = services.runtime.connection_owner
        self.assertIs(services.runtime.destination, owner.destination)
        self.assertIsNone(services.operator.connection_owner)
        self.assertIsNot(services.operator.destination, owner.destination)
        self.assertEqual(services.operator.destination.user, self.destination.operator_user)
        self.assertEqual(owner.destination.user, self.destination.runtime_user)
        self.assert_reader_binding(services.runtime.preparation_reader(), owner)
        confirmation = services.runtime.oauth_refresh_confirmation_reader()
        self.assert_reader_binding(confirmation._reader, owner)
        self.assert_lazy_shutdown(services, owner)
        with self.assertRaises(CoreStorageUnavailable), services.runtime.session():
            self.fail("A retained managed runtime bypassed selected-owner closure")


@unittest.skipUnless(importlib.util.find_spec("psycopg"), "requires the optional PostgreSQL driver")
class PostgreSQLLogicalPreparationReaderTests(unittest.TestCase):
    def setUp(self):
        from psycopg.pq import TransactionStatus

        from branespace.data_layer.postgresql.extensions import preparation_changes
        from branespace.data_layer.postgresql.runtime import history

        self.module = preparation_changes
        self.owner, self.destination = Mock(), object()
        self.active, self.borrows, self.released = [], [], []
        self.cleanup_error = None

        identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "a" * 64)
        self.observation = CurrentStorageObservation(
            CoreHistoryAdmission(identity, identity.history_id),
            None,
            ProfilePreparationChangeCursor(
                identity.store_id, identity.history_id, 0, None, None, None
            ),
        )

        @contextmanager
        def borrow(*, cleanup_receipt, confirmation):
            self.assertTrue(confirmation)
            self.owner.require_selection.assert_called_with(self.destination, None, None)
            self.assertEqual(self.active, [])
            connection = SimpleNamespace(
                info=SimpleNamespace(transaction_status=TransactionStatus.IDLE),
                autocommit=True,
                close=Mock(),
            )
            self.borrows.append(connection)
            self.active.append(connection)
            try:
                yield connection
            finally:
                self.active.remove(connection)
                self.released.append(connection)
                if self.cleanup_error is not None:
                    raise self.cleanup_error
                cleanup_receipt.confirmed = cleanup_receipt.retirement()

        self.owner._closed_read_connection = borrow
        self.read = self.enterContext(
            patch.object(history, "_read_current_admission", return_value=self.observation)
        )
        self.reader = self.new_reader()

    def new_reader(self):
        reader = self.module.PostgreSQLProfilePreparationChangeReader(
            self.destination,
            self.observation.history.identity.store_id,
            connection_owner=self.owner,
        )
        self.addCleanup(reader.close)
        return reader

    def assert_released(self):
        self.assertEqual(self.active, [])
        self.assertEqual(self.released, self.borrows)
        self.assertIsNone(self.reader._connection)
        self.owner.close.assert_not_called()
        for connection in self.borrows:
            connection.close.assert_not_called()

    def test_each_read_borrows_and_releases_while_logical_close_preserves_shared_owner(self):
        self.assertEqual(self.borrows, [])
        first = self.observation
        later = replace(
            first.cursor,
            sequence=1,
            event_id=str(uuid4()),
            event_type="fixture",
            event_source="test",
        )
        second = replace(first, cursor=later)
        self.read.side_effect = [first, second]
        initial = self.reader.read()
        self.assertIs(initial.cursor, first.cursor)
        self.assertTrue(initial.invalidate_all)
        self.assertEqual(initial.reason, "initial_snapshot")
        self.assert_released()
        self.assertIs(self.reader.read().cursor, second.cursor)
        self.assert_released()
        self.assertEqual(len(self.borrows), 2)
        self.assertIsNot(self.borrows[0], self.borrows[1])
        self.assertIs(self.read.call_args_list[0].args[0], self.borrows[0])
        self.assertIs(self.read.call_args_list[1].args[0], self.borrows[1])
        self.reader.close()
        self.reader.close()
        with self.assertRaises(ProfilePreparationChangesUnavailable):
            self.reader.read()
        self.assertEqual(len(self.borrows), 2)
        self.read.side_effect = None
        sibling = self.new_reader()
        self.assertIs(sibling.read().cursor, self.observation.cursor)
        self.assertIsNone(sibling._connection)
        self.assertEqual(len(self.borrows), 3)
        self.assert_released()

    def test_failed_observation_releases_without_retry_and_next_call_borrows_again(self):
        self.read.side_effect = ValueError("Synthetic observation failure")
        with self.assertRaises(ProfilePreparationChangesUnavailable):
            self.reader.read()
        self.assertEqual(len(self.borrows), 1)
        self.assertEqual(self.read.call_count, 1)
        self.assert_released()
        self.read.side_effect = None
        self.assertIs(self.reader.read().cursor, self.observation.cursor)
        self.assertEqual(len(self.borrows), 2)
        self.assert_released()

    def test_transport_cleanup_failure_cannot_release_success_or_retry(self):
        self.cleanup_error = OSError("Synthetic transport cleanup failure")
        with self.assertRaises(ProfilePreparationChangesUnavailable):
            self.reader.read()
        self.assertEqual(self.read.call_count, 1)
        self.assertEqual(len(self.borrows), 1)
        self.assert_released()
