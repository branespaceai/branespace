"""Each catalog bearer callback joins fresh canonical facts without replaying them twice."""

from __future__ import annotations

import sqlite3
import unittest
from contextlib import contextmanager
from unittest.mock import patch

from branespace.app.services.connections import remote_catalog_credentials as credentials
from branespace.data_layer.sqlite.authorizations.ceremonies import SQLiteAuthorizationCeremonyStore
from tests.integration.extensions.authorization import test_oauth_mcp as fixture
from tests.support.extensions.mcp_gateway import catalog_grant_command, fault_server, reply, tool


class CatalogBearerConjunctiveReadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Compose the existing fixture without inheriting its unrelated test suite.
        cls.addClassCleanup(fixture.OAuthMcpCatalogTests.doClassCleanups)
        fixture.OAuthMcpCatalogTests.setUpClass()

    def setUp(self):
        self.f = fixture.OAuthMcpCatalogTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.authority = self.f.setup_catalog()

    @contextmanager
    def readers(self):
        original = credentials.connect_readonly_database
        connections = []

        def connect(*args, **kwargs):
            database = original(*args, **kwargs)
            connections.append(database)
            return database

        with patch.object(credentials, "connect_readonly_database", connect):
            yield connections

    def assert_readers_closed(self, connections):
        self.assertTrue(connections)
        self.assertTrue(all(self.reader_closed(database) for database in connections))

    @staticmethod
    def reader_closed(database):
        try:
            # This property also works from the fixture HTTP thread; a
            # cross-thread execute error must not masquerade as closure.
            _ = database.in_transaction
        except sqlite3.ProgrammingError:
            return True
        return False

    def revoke_catalog_grant(self):
        revoked = catalog_grant_command(
            self.authority,
            action="revoke",
            authority_requirement_id=self.f.review.authority_requirement_id,
        )
        self.assertNotEqual(revoked.grant_revision, self.f.review.grant_revision)
        self.assertEqual(revoked.grant_status, "revoked")

    def test_each_bearer_callback_replays_authorization_once_without_caching(self):
        original_guard = credentials.require_catalog_bearer_current
        original_read = SQLiteAuthorizationCeremonyStore._read
        callback_replays = []
        callback_connections = []
        active_replays = None

        def replay(store, *args, **kwargs):
            if active_replays is not None:
                active_replays.append(args[0])
            return original_read(store, *args, **kwargs)

        def guard(context):
            nonlocal active_replays
            self.assertIsNone(active_replays)
            active_replays = []
            start = len(connections)
            try:
                return original_guard(context)
            finally:
                callback_replays.append(tuple(active_replays))
                callback_connections.append(tuple(connections[start:]))
                active_replays = None
                self.assert_readers_closed(connections)

        original_vault_read = self.f.vault.read_secret

        def read_vault(*args, **kwargs):
            self.assert_readers_closed(connections)
            return original_vault_read(*args, **kwargs)

        def respond(body, _headers):
            self.assert_readers_closed(connections)
            return reply(body, {"tools": [tool("current_catalog")]})

        with (
            self.readers() as connections,
            patch.object(credentials, "require_catalog_bearer_current", guard),
            patch.object(SQLiteAuthorizationCeremonyStore, "_read", replay),
            patch.object(self.f.vault, "read_secret", read_vault),
            fault_server(self.f.http, respond) as requests,
        ):
            result = self.f.discover()

        self.assertEqual(result.status, "observed", result)
        self.assertEqual(len(requests), 1)
        self.assertEqual(len(callback_replays), 10)
        self.assertEqual([len(items) for items in callback_replays], [1] * len(callback_replays))
        self.assertEqual(len({items[0] for items in callback_replays}), 1)
        self.assertEqual([len(items) for items in callback_connections], [1] * 10)
        self.assertEqual(len({id(items[0]) for items in callback_connections}), 10)
        self.assert_readers_closed(connections)
        self.f.check_use()

    def test_grant_revoked_after_last_materialization_is_denied_before_vault_access(self):
        original_guard = credentials.require_catalog_bearer_current
        original_prepare = self.authority._prepare_catalog_participants
        inside_callback = False
        changed = False
        revoked = False
        succeeded = []
        rejected = []
        closed_at_return = []

        def prepare(*args, **kwargs):
            nonlocal changed, revoked
            participants = original_prepare(*args, **kwargs)
            if inside_callback and not changed:
                changed = True
                # Commit through the real grant writer after the final
                # materialization returns, before the new snapshot begins.
                self.revoke_catalog_grant()
                revoked = True
            return participants

        def guard(context):
            nonlocal inside_callback
            inside_callback = True
            try:
                result = original_guard(context)
            except Exception:
                rejected.append(context)
                raise
            else:
                succeeded.append(context)
                return result
            finally:
                inside_callback = False
                closed_at_return.append(tuple(self.reader_closed(db) for db in connections))

        with (
            self.readers() as connections,
            patch.object(credentials, "require_catalog_bearer_current", guard),
            patch.object(self.authority, "_prepare_catalog_participants", prepare),
            patch.object(
                self.f.vault,
                "read_secret",
                side_effect=AssertionError("Revoked grant reached vault"),
            ) as vault,
            fault_server(self.f.http, lambda body, _: reply(body, {"tools": []})) as requests,
        ):
            result = self.f.discover()

        self.assertTrue(changed)
        self.assertTrue(revoked)
        self.assertEqual(succeeded, [])
        self.assertEqual(len(rejected), 1)
        self.assertEqual(len(closed_at_return), 1)
        self.assertTrue(closed_at_return[0])
        self.assertTrue(all(closed_at_return[0]))
        self.assertNotEqual(result.status, "observed")
        self.assertEqual(len(requests), 0)
        vault.assert_not_called()
        self.assert_readers_closed(connections)

    def test_revocation_between_callbacks_is_read_fresh_on_the_same_context(self):
        original_guard = credentials.require_catalog_bearer_current
        succeeded = []
        rejected = []
        closed_at_return = []

        def guard(context):
            try:
                result = original_guard(context)
            except Exception:
                rejected.append(context)
                raise
            finally:
                closed_at_return.append(tuple(self.reader_closed(db) for db in connections))
            succeeded.append(context)
            if len(succeeded) == 1:
                self.revoke_catalog_grant()
            return result

        with (
            self.readers() as connections,
            patch.object(credentials, "require_catalog_bearer_current", guard),
            patch.object(
                self.f.vault, "read_secret", side_effect=AssertionError("Stale grant reached vault")
            ) as vault,
            fault_server(self.f.http, lambda body, _: reply(body, {"tools": []})) as requests,
        ):
            result = self.f.discover()

        self.assertEqual(len(succeeded), 1)
        self.assertEqual(len(rejected), 1)
        self.assertIs(succeeded[0], rejected[0])
        self.assertEqual(len(closed_at_return), 2)
        self.assertTrue(all(items and all(items) for items in closed_at_return))
        self.assertGreaterEqual(len(connections), 2)
        self.assertNotEqual(result.status, "observed")
        self.assertEqual(len(requests), 0)
        vault.assert_not_called()
        self.assert_readers_closed(connections)
