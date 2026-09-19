"""Each catalog read validates recipient history once, without retaining authority."""

from __future__ import annotations

import unittest
from contextlib import closing
from unittest.mock import patch

from branespace.app.services.governance.authorizations.lifecycle import (
    readiness as resource_authorization,
)
from branespace.app.services.governance.connections.catalog import context as remote_catalog_context
from branespace.app.services.governance.connections.catalog import (
    credentials as remote_catalog_credentials,
)
from branespace.app.services.governance.connections.catalog.discovery import (
    RemoteCatalogDiscoveryUnavailable,
)
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.governance.authorizations import resource_use
from branespace.data_layer.sqlite.governance.connections.remote_catalog import (
    CatalogPersistenceUnavailable,
)
from tests.support.extensions.mcp_gateway import catalog_grant_command, fault_server, reply, tool

from . import test_saved_catalog_read as saved_fixture


class RecipientHistoryReadTests(unittest.TestCase):
    setUpClass = classmethod(saved_fixture.SavedCatalogConjunctiveReadTests.setUpClass.__func__)
    setUp = saved_fixture.SavedCatalogConjunctiveReadTests.setUp
    read = saved_fixture.SavedCatalogConjunctiveReadTests.read

    def standalone(self):
        return resource_authorization.resolve_oauth_mcp_authorization(
            home=self.f.home,
            plugin_source_roots=self.f.roots,
            mounted_runtime=self.f.commands._mounted,
            selection=self.selection,
            admission=False,
        )

    def test_saved_catalog_scans_once_and_next_read_observes_fresh_history(self):
        original = resource_use.require_recipient_current
        reads = []

        def scan(database, transactions, binding_digest):
            self.assertTrue(database.in_transaction)
            reads.append(database)
            return original(database, transactions, binding_digest)

        with (
            patch.object(resource_use, "require_recipient_current", scan),
            patch.object(resource_authorization, "require_recipient_current", scan),
            patch("socket.getaddrinfo", side_effect=AssertionError("Read used DNS")),
            patch.object(
                self.f.vault, "read_secret", side_effect=AssertionError("Read used vault")
            ),
        ):
            first = self.read()
            self.assertEqual(len(reads), 1)
            second = self.read(maintenance=True, readiness_revision=self.revision)
            self.assertEqual(len(reads), 2)
            self.assertIsNot(reads[0], reads[1])
            self.assertEqual(first.journal, second.journal)
            self.assertEqual(first.authority, second.authority)
            standalone = self.standalone()
            self.assertEqual(len(reads), 3)
            self.assertEqual(standalone.snapshot.binding, self.f.authorization.binding)

    def test_each_dispatch_bearer_callback_owns_one_fresh_recipient_scan(self):
        original_scan = resource_use.require_recipient_current
        original_check = remote_catalog_credentials._require_oauth_bearer_current
        scans, checkpoints = [], []

        def scan(database, transactions, binding_digest):
            self.assertTrue(database.in_transaction)
            scans.append(database)
            return original_scan(database, transactions, binding_digest)

        def current(context):
            before = len(scans)
            result = original_check(context)
            checkpoints.append(scans[before:])
            self.assertEqual(len(checkpoints[-1]), 1)
            return result

        with (
            patch.object(resource_use, "require_recipient_current", scan),
            patch.object(resource_authorization, "require_recipient_current", scan),
            patch.object(remote_catalog_credentials, "_require_oauth_bearer_current", current),
            fault_server(self.f.http, lambda body, _: reply(body, {"tools": [tool("saved")]})),
        ):
            result = self.f.discover()
        self.assertEqual(result.status, "observed")
        self.assertGreater(len(checkpoints), 1)
        self.assertEqual(len({id(reads[0]) for reads in checkpoints}), len(checkpoints))

    def assert_recipient_rejected_everywhere(
        self, standalone_error=resource_use.OAuthResourceUseUnavailable
    ):
        with (
            patch("socket.getaddrinfo", side_effect=AssertionError("Rejected recipient used DNS")),
            patch.object(
                self.f.vault,
                "read_secret",
                side_effect=AssertionError("Rejected recipient used vault"),
            ),
        ):
            with self.assertRaises(RemoteCatalogDiscoveryUnavailable):
                self.read(maintenance=True)
            with self.assertRaises(standalone_error):
                self.standalone()
            with self.assertRaises(RemoteCatalogDiscoveryUnavailable):
                self.f.discover()

    def test_grant_revoked_after_dispatch_marker_blocks_oauth_credential_release(self):
        release = remote_catalog_context._CatalogContext.require_oauth_access_token
        revocations = []

        def revoke_then_release(context):
            self.assertTrue(context._acknowledged)
            revocations.append(
                catalog_grant_command(
                    self.authority,
                    action="revoke",
                    authority_requirement_id=self.f.review.authority_requirement_id,
                )
            )
            return release(context)

        with (
            patch.object(
                remote_catalog_context._CatalogContext,
                "require_oauth_access_token",
                revoke_then_release,
            ),
            patch.object(
                self.f.vault,
                "read_secret",
                side_effect=AssertionError("Revoked grant opened vault"),
            ),
            fault_server(
                self.f.http, lambda body, _: reply(body, {"tools": [tool("saved")]})
            ) as requests,
        ):
            result = self.f.discover()
        self.assertNotEqual(result.status, "observed")
        self.assertEqual(len(requests), 0)
        self.assertEqual(len(revocations), 1)
        self.assertEqual(revocations[0].grant_status, "revoked")

    def test_reflected_history_blocks_saved_catalog_and_standalone_authorization(self):
        with fault_server(
            self.f.http,
            lambda body, _: reply(body, {"tools": [tool("oauth.mcp.private.fixture")]}),
        ):
            rejected = self.f.discover()
        self.assertEqual(rejected.status, "rejected")
        self.assertEqual(rejected.diagnostic_code, "credential_reflection_blocked")
        self.assert_recipient_rejected_everywhere()

    def test_corrupt_historical_catalog_projection_is_not_hidden_by_an_earlier_read(self):
        self.assertEqual(self.read().journal, self.journal)
        self.standalone()
        with closing(connect_existing_database(database_path(self.f.home))) as database:
            database.execute(
                "DELETE FROM relation_adjacency WHERE relation_id = ?",
                (self.journal.record.payload["operation_id"],),
            )
        self.assert_recipient_rejected_everywhere(CatalogPersistenceUnavailable)
