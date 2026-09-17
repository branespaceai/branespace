"""A joined catalog read still refuses ambiguous identity and unconfirmed closure."""

from __future__ import annotations

import sqlite3
import unittest
from contextlib import closing
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.connections import remote_catalog_credentials as credentials
from branespace.data_layer.sqlite.authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
    SQLiteAuthorizationCeremonyStore,
)
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_AUTHORIZATION_PROFILE_ID,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_events import (
    OPERATION_EVENT_SOURCE,
    OPERATION_RESERVED_EVENT,
    operation_reserved_event,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operations import (
    OAuthAuthorizationOperation,
)
from tests.integration.extensions.authorization import test_oauth_mcp as fixture
from tests.support.extensions.mcp_gateway import fault_server, reply


class _RollbackFixtureMutation(Exception):
    pass


class _LostRollbackConnection(sqlite3.Connection):
    lost_acknowledgements = 0

    def execute(self, sql, parameters=()):
        result = super().execute(sql, parameters)
        if sql == "ROLLBACK":
            self.lost_acknowledgements += 1
            raise sqlite3.OperationalError("fixture lost read rollback acknowledgement")
        return result


def _unavailable(*_):
    raise AssertionError("Read-only inspection attempted mutation authority")


class CatalogBearerReadIntegrityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(fixture.OAuthMcpCatalogTests.doClassCleanups)
        fixture.OAuthMcpCatalogTests.setUpClass()

    def setUp(self):
        self.f = fixture.OAuthMcpCatalogTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.f.setup_catalog()

    def test_connection_lookup_rejects_conflicting_identity_and_malformed_actor_without_replay(
        self,
    ):
        with closing(connect_existing_database(database_path(self.f.home))) as database:
            transactions = SQLiteUnitOfWork(database)
            store = SQLiteAuthorizationCeremonyStore(
                database,
                transactions=transactions,
                require_parents_current=_unavailable,
                require_presenter_decision=_unavailable,
                require_coordinator_start=_unavailable,
            )
            arguments = (self.f.connection.connection_id, OAUTH_AUTHORIZATION_PROFILE_ID)
            expected = store.get_for_connection(*arguments)
            self.assertEqual(
                store.authorization_id_for_connection(*arguments), expected.authorization_id
            )
            events = SQLiteEventStore(database)
            before = events.list_events()
            for kind, actor, source in (
                ("foreign identity", "local.node.operator", OPERATION_EVENT_SOURCE),
                ("wrong actor", "fixture.untrusted.actor", OPERATION_EVENT_SOURCE),
                ("wrong source", "local.node.operator", "fixture.untrusted.source"),
            ):
                value = to_json_compatible(expected.operations[0].record.payload)
                value["operation_id"] = str(uuid4())
                if kind == "foreign identity":
                    value["authorization_id"] = str(uuid4())
                fact = operation_reserved_event(OAuthAuthorizationOperation(value))
                with (
                    self.subTest(corruption=kind),
                    self.assertRaises(_RollbackFixtureMutation),
                    transactions.transaction(),
                ):
                    events.append(
                        event_type=OPERATION_RESERVED_EVENT,
                        actor_id=actor,
                        source=source,
                        payload=fact,
                    )
                    # The coordinate reader must reject the complete journal
                    # scan itself, without obtaining authority from replay.
                    with patch.object(
                        store, "_read", side_effect=AssertionError("Lookup replayed")
                    ) as replay:
                        with self.assertRaises(AuthorizationCeremonyUnavailable):
                            store.authorization_id_for_connection(*arguments)
                        with self.assertRaises(AuthorizationCeremonyUnavailable):
                            store.get_for_connection(*arguments)
                        replay.assert_not_called()
                    raise _RollbackFixtureMutation
                self.assertEqual(events.list_events(), before)
            self.assertEqual(store.get_for_connection(*arguments), expected)

    def test_unconfirmed_read_rollback_withholds_credentials_and_catalog_response(self):
        readers = []

        def connect(path):
            database = sqlite3.connect(
                path.resolve().as_uri() + "?mode=ro",
                uri=True,
                isolation_level=None,
                factory=_LostRollbackConnection,
            )
            database.row_factory = sqlite3.Row
            readers.append(database)
            return database

        with (
            patch.object(credentials, "connect_readonly_database", connect),
            patch.object(
                self.f.vault,
                "read_secret",
                side_effect=AssertionError("Unconfirmed read released credential"),
            ) as vault,
            fault_server(self.f.http, lambda body, _: reply(body, {"tools": []})) as requests,
        ):
            result = self.f.discover()

        self.assertTrue(readers)
        self.assertEqual(sum(reader.lost_acknowledgements for reader in readers), 1)
        self.assertEqual(len(requests), 0)
        vault.assert_not_called()
        self.assertNotEqual(result.status, "observed")
        self.assertIsNone(result.response)
        for reader in readers:
            with self.assertRaises(sqlite3.ProgrammingError):
                reader.execute("SELECT 1")
