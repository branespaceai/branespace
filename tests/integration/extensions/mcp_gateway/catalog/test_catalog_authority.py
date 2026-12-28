from __future__ import annotations

import asyncio
import json as json
import tempfile
import unittest
from contextlib import ExitStack, closing
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.extensions.runtime import mount_plugin_runtime
from branespace.app.services.extensions.runtime.loading.lifetime import runtime_result_handoff
from branespace.app.services.governance.connections import (
    create_connection,
)
from branespace.app.services.governance.connections.catalog.authority import (
    CATALOG_CALLER,
    RemoteCatalogAuthority,
    RemoteCatalogAuthorityUnavailable,
)
from branespace.data_layer.sqlite.database.manager import connect_readonly_database, database_path
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.support.connections.fixtures import last_event_sequence
from tests.support.extensions.mcp_gateway import (
    catalog_grant_command,
    load_gateway,
    save_client_selection,
)
from tests.support.substrate.home import sqlite_storage_provider

OWNER = "ai.branespace.integration.mcp"
ENDPOINT = "https://mcp.example/endpoint"


def authority_fixture(case):
    fixture = RemoteCatalogAuthorityTests()
    fixture.addCleanup = case.enterContext(ExitStack()).callback
    fixture.setUp()
    return fixture


class RemoteCatalogAuthorityTests(unittest.TestCase):
    def setUp(self):
        owned = "runtime" not in vars(self)
        if owned:
            self.temp = tempfile.TemporaryDirectory()
            self.addCleanup(self.temp.cleanup)
            self.root = Path(self.temp.name).resolve()
            self.runtime, _ = load_gateway(
                self.root,
                include_sources=True,
                include_catalog_caller=True,
            )
            self.home, self.roots = self.root / "home", (self.root / "plugins",)
        self.now = [10.0]
        cleanup = self.enterContext(ExitStack())
        with runtime_result_handoff(self.runtime, owned=owned):
            self.mounted = mount_plugin_runtime(
                home=self.home, loading_result=self.runtime, source_roots=self.roots
            )
        self.addCleanup(lambda: asyncio.run(self.mounted.stop()))
        self.authority = cleanup.enter_context(closing(self.new_authority()))
        self.connection = self.create()
        self.query = {
            "source_id": OWNER + ".source.public",
            "connection_id": self.connection.connection_id,
        }
        save_client_selection(
            self.authority, query=self.query, options=self.authority.client_options(**self.query)
        )

    def new_authority(self):
        return RemoteCatalogAuthority(
            storage_provider=sqlite_storage_provider(
                self.home,
                expected_history=self.runtime._publication_metadata.history,
            ),
            home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=self.mounted,
            monotonic=lambda: self.now[0],
        )

    def create(self, *, static=False):
        return create_connection(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            plugin_source_roots=self.roots,
            connection_type_id=OWNER + (".static_bearer" if static else ".public"),
            display_name="Disposable MCP",
            settings={"endpoint": ENDPOINT},
            secret_refs={"bearer_token": "env:MCP_TEST_BEARER_DO_NOT_READ"} if static else {},
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )

    def inspect(self, authority=None, query=None):
        authority, query = authority or self.authority, query or self.query
        options = authority.client_options(**query)
        return authority.inspect(
            **query,
            remote_client_options_snapshot_id=options.remote_client_options_snapshot_id,
            option_id=options.options[0].option_id,
        )

    def command(self, action, inspection, authority=None):
        return catalog_grant_command(
            authority or self.authority,
            action=action,
            authority_requirement_id=inspection.authority_requirement_id,
        )

    def test_real_registered_caller_inspection_grant_reopen_and_revoke_without_network(self):
        before = last_event_sequence(self.home)
        with patch("socket.getaddrinfo", side_effect=AssertionError("grant did DNS")):
            inspection = self.inspect()
            self.assertEqual(last_event_sequence(self.home), before)
            self.assertEqual(inspection.grant_status, "missing")
            self.assertEqual(inspection.grant.caller_plugin_id, CATALOG_CALLER)
            self.assertEqual(inspection.grant.capability_name, "mcp.catalog.read")
            self.assertEqual(inspection.grant.risk_class.value, "high")
            self.assertEqual(inspection.endpoint, ENDPOINT)
            self.assertNotIn(ENDPOINT, repr(inspection))
            granted = self.command("authorize", inspection)
            self.assertEqual(granted.grant_status, "active")
            self.assertEqual(last_event_sequence(self.home), before + 1)
            self.command("authorize", inspection)
            self.assertEqual(last_event_sequence(self.home), before + 1)
            with closing(connect_readonly_database(database_path(self.home))) as database:
                record = SQLiteScopedPermissionGrantStore(database).get(**asdict(granted.grant))
            self.assertEqual(record.authority_scope["remote_source_id"], self.query["source_id"])
            self.assertEqual(
                record.authority_scope["provider"]["contract_id"], "mcp.catalog.read.v1"
            )
            self.assertNotIn("remote_tool_id", record.authority_scope)
            self.assertNotIn("operation_id", record.authority_scope)
            self.assertIsNone(record.authority_scope["authorization_binding_digest"])
            reopened = self.new_authority()
            self.addCleanup(reopened.close)
            reopened_inspection = self.inspect(reopened)
            self.assertEqual(reopened_inspection.grant, granted.grant)
            self.assertEqual(reopened_inspection.grant_status, "active")
            self.assertEqual(
                self.command("revoke", reopened_inspection, reopened).grant_status, "revoked"
            )
            self.assertEqual(last_event_sequence(self.home), before + 2)
            self.command("revoke", reopened_inspection, reopened)
            self.assertEqual(last_event_sequence(self.home), before + 2)
            self.assertEqual(
                self.command("authorize", reopened_inspection, reopened).grant_status, "active"
            )
            self.assertEqual(last_event_sequence(self.home), before + 3)

    def test_projection_only_grant_and_stale_active_projection_cannot_masquerade_as_canonical_authority(
        self,
    ):
        from branespace.data_layer.sqlite.database.manager import connect_existing_database

        inspection = self.inspect()
        key = asdict(inspection.grant)
        requirement = self.authority._requirements[inspection.authority_requirement_id]
        with closing(connect_existing_database(database_path(self.home))) as database:
            SQLiteScopedPermissionGrantStore(database).grant(
                **key, authority_scope=requirement.authority.payload, granted_by=None
            )
            database.commit()
        before = last_event_sequence(self.home)
        with self.assertRaises(RemoteCatalogAuthorityUnavailable):
            self.command("authorize", inspection)
        with self.assertRaises(RemoteCatalogAuthorityUnavailable):
            self.inspect()
        self.assertEqual(last_event_sequence(self.home), before)
        with closing(connect_existing_database(database_path(self.home))) as database:
            database.execute(
                "DELETE FROM scoped_permission_grants WHERE authority_scope_digest = ?",
                (inspection.grant.authority_scope_digest,),
            )
            database.commit()
        self.command("authorize", inspection)
        with closing(connect_readonly_database(database_path(self.home))) as database:
            _, first_revision = SQLiteScopedPermissionGrantStore(
                database
            ).get_current_with_event_revision(**key)
        self.command("revoke", inspection)
        self.command("authorize", inspection)
        with closing(connect_readonly_database(database_path(self.home))) as database:
            active, second_revision = SQLiteScopedPermissionGrantStore(
                database
            ).get_current_with_event_revision(**key)
        self.assertGreater(second_revision, first_revision)
        self.command("revoke", inspection)
        with closing(connect_existing_database(database_path(self.home))) as database:
            database.execute(
                "UPDATE scoped_permission_grants SET status = 'active', revoked_at = NULL, "
                "revoked_by = NULL, granted_at = ? WHERE authority_scope_digest = ?",
                (active.granted_at, inspection.grant.authority_scope_digest),
            )
            database.commit()
        before = last_event_sequence(self.home)
        with self.assertRaises(RemoteCatalogAuthorityUnavailable):
            self.command("authorize", inspection)
        self.assertEqual(last_event_sequence(self.home), before)

    def test_requirement_capacity_is_bounded_and_closed_owner_never_resurrects_tokens(self):
        options = self.authority.client_options(**self.query)
        query = dict(
            self.query,
            remote_client_options_snapshot_id=options.remote_client_options_snapshot_id,
            option_id=options.options[0].option_id,
        )
        requirements = [self.authority.inspect(**query) for _ in range(16)]
        with self.assertRaisesRegex(
            RemoteCatalogAuthorityUnavailable, "^remote_catalog_requirement_capacity$"
        ):
            self.authority.inspect(**query)
        self.authority.close()
        with self.assertRaises(RemoteCatalogAuthorityUnavailable):
            self.command("authorize", requirements[0])
        with self.assertRaises(RemoteCatalogAuthorityUnavailable):
            self.authority.client_options(**self.query)
