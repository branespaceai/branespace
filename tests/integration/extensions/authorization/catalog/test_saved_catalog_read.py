"""Saved catalog currentness joins complete fresh OAuth facts exactly once."""

from __future__ import annotations

import unittest
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.governance.authorizations.lifecycle import (
    readiness as resource_authorization,
)
from branespace.app.services.governance.connections.catalog import discovery
from branespace.data_layer.sqlite.database.manager import connect_readonly_database, database_path
from branespace.data_layer.sqlite.governance.connections.remote_catalog import (
    SQLiteCatalogOperationStore,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from tests.support.extensions.mcp_gateway import fault_server, reply, tool

from . import test_oauth_mcp as fixture


class SavedCatalogConjunctiveReadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(fixture.OAuthMcpCatalogTests.doClassCleanups)
        fixture.OAuthMcpCatalogTests.setUpClass()

    def setUp(self):
        self.f = fixture.OAuthMcpCatalogTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.authority = self.f.setup_catalog()
        with fault_server(self.f.http, lambda body, _: reply(body, {"tools": [tool("saved")]})):
            result = self.f.discover()
        self.assertEqual(result.status, "observed")
        self.journal = self.f.catalog._read(result.operation_id)
        with closing(connect_readonly_database(database_path(self.f.home))) as database:
            self.revision = SQLiteCatalogOperationStore(
                database, transactions=SQLiteUnitOfWork(database)
            ).require_observation_current(self.journal)
        self.selection = self.f.catalog._observations[result.operation_id].requirement.selection
        self.snapshot_id = self.selection.remote_client_options_snapshot_id

    def read(self, **kwargs):
        return self.f.catalog._saved_binding_observation_at(
            self.revision, self.snapshot_id, **kwargs
        )

    def test_application_maintenance_does_not_turn_metadata_into_token_readiness(self):
        metadata = next(
            fact.payload["candidate_metadata"]
            for fact in self.f.authorization.validations
            if fact.digest == self.f.authorization.pointer["validation_fact_digest"]
        )
        expired_clock = SimpleNamespace(time_ns=lambda: metadata["expires_at_epoch_ms"] * 1_000_000)
        with (
            patch.object(resource_authorization, "time", expired_clock),
            patch.object(self.f.vault, "read_secret", side_effect=AssertionError("Vault used")),
            patch("socket.getaddrinfo", side_effect=AssertionError("DNS used")),
        ):
            self.assertEqual(self.read(maintenance=True).journal, self.journal)
            with self.assertRaises(discovery.RemoteCatalogDiscoveryUnavailable):
                self.read(maintenance=False)
