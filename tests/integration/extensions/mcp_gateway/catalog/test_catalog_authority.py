from __future__ import annotations

import asyncio
import copy
import json
import tempfile
import unittest
import uuid
from contextlib import ExitStack, closing
from dataclasses import asdict, replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.extensions.runtime import mount_plugin_runtime
from branespace.app.services.extensions.runtime.loading.lifetime import runtime_result_handoff
from branespace.app.services.governance.connections import (
    create_connection,
    disable_connection,
    update_connection,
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
MODULE = "branespace.app.services.governance.connections.catalog.authority"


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

    def test_changed_connection_blocks_authorization_but_old_exact_grant_can_be_revoked(self):
        inspection = self.inspect()
        self.command("authorize", inspection)
        update_connection(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            plugin_source_roots=self.roots,
            connection_id=self.connection.connection_id,
            display_name="Edited",
            settings={"endpoint": "https://mcp.example/new"},
            secret_refs={},
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        before = last_event_sequence(self.home)
        with self.assertRaises(RemoteCatalogAuthorityUnavailable):
            self.command("authorize", inspection)
        self.assertEqual(last_event_sequence(self.home), before)
        self.assertEqual(self.command("revoke", inspection).grant_status, "revoked")
        save_client_selection(
            self.authority,
            query=self.query,
            options=self.authority.client_options(**self.query),
            expected_revision=1,
        )
        current = self.inspect()
        self.assertNotEqual(current.grant, inspection.grant)
        self.assertEqual(current.grant_status, "missing")
        self.command("authorize", current)
        disable_connection(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            connection_id=self.connection.connection_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        self.assertEqual(self.command("revoke", current).grant_status, "revoked")

    def test_tokens_are_opaque_host_local_expiring_and_never_substitute_for_explicit_selection(
        self,
    ):
        options = self.authority.client_options(**self.query)
        before = last_event_sequence(self.home)
        for option_id in (None, "", options.options[0].client_id, str(uuid.uuid4())):
            with (
                self.subTest(option_id=option_id),
                self.assertRaises(RemoteCatalogAuthorityUnavailable),
            ):
                self.authority.inspect(
                    **self.query,
                    remote_client_options_snapshot_id=options.remote_client_options_snapshot_id,
                    option_id=option_id,
                )
        inspection = self.authority.inspect(
            **self.query,
            remote_client_options_snapshot_id=options.remote_client_options_snapshot_id,
            option_id=options.options[0].option_id,
        )
        other = self.new_authority()
        self.addCleanup(other.close)
        with self.assertRaises(RemoteCatalogAuthorityUnavailable):
            self.command("authorize", inspection, other)
        for identity in (
            None,
            "",
            inspection.grant.authority_scope_digest,
            options.options[0].option_id,
        ):
            with (
                self.subTest(identity=identity),
                self.assertRaises(RemoteCatalogAuthorityUnavailable),
            ):
                self.authority.authorize(
                    authority_requirement_id=identity, command_origin=LOCAL_CLI_COMMAND_ORIGIN
                )
        self.now[0] += 60
        for action in ("authorize", "revoke"):
            with self.subTest(action=action), self.assertRaises(RemoteCatalogAuthorityUnavailable):
                self.command(action, inspection)
        self.assertEqual(last_event_sequence(self.home), before)

    def test_trusted_origin_is_checked_before_token_or_database_access(self):
        before = last_event_sequence(self.home)
        with patch.object(
            self.authority, "_require", side_effect=AssertionError("token inspected")
        ):
            for action in ("authorize", "revoke"):
                for origin in (None, "", "plugin.runtime", "remote.http"):
                    with (
                        self.subTest(action=action, origin=origin),
                        self.assertRaisesRegex(
                            RemoteCatalogAuthorityUnavailable,
                            "^remote_catalog_command_not_allowed$",
                        ),
                    ):
                        getattr(self.authority, action)(
                            authority_requirement_id=object(), command_origin=origin
                        )
        self.assertEqual(last_event_sequence(self.home), before)

    def test_bearer_source_cannot_gain_grant_without_recipient_acceptance_or_resolve_a_secret(self):
        connection = self.create(static=True)
        query = {
            "source_id": OWNER + ".source.static_bearer",
            "connection_id": connection.connection_id,
        }
        save_client_selection(
            self.authority, query=query, options=self.authority.client_options(**query)
        )
        before = last_event_sequence(self.home)
        with (
            patch("socket.getaddrinfo", side_effect=AssertionError("inspection did DNS")),
            self.assertRaisesRegex(
                RemoteCatalogAuthorityUnavailable, "^remote_catalog_recipient_acceptance_required$"
            ),
        ):
            self.inspect(
                query={
                    "source_id": OWNER + ".source.static_bearer",
                    "connection_id": connection.connection_id,
                }
            )
        self.assertEqual(last_event_sequence(self.home), before)

    def test_stopped_runtime_cannot_authorize_but_can_withdraw_inspected_grant(self):
        inspection = self.inspect()
        self.command("authorize", inspection)
        asyncio.run(self.mounted.stop())
        before = last_event_sequence(self.home)
        with self.assertRaises(RemoteCatalogAuthorityUnavailable):
            self.command("authorize", inspection)
        self.assertEqual(last_event_sequence(self.home), before)
        self.assertEqual(self.command("revoke", inspection).grant_status, "revoked")

    def test_loose_caller_source_edit_preserves_exact_published_authority(self):
        inspection = self.inspect()
        self.command("authorize", inspection)
        path = self.roots[0] / "core.remote_tool_catalog_caller/plugin.json"
        original = path.read_bytes()
        self.addCleanup(path.write_bytes, original)
        raw = json.loads(original)
        raw["name"] = "Unactivated edited caller"
        path.write_text(json.dumps(raw))
        before = last_event_sequence(self.home)
        # ADR-159: the published caller stays exact until a lifecycle change;
        # an inert source edit is not a new activation or authority binding.
        with patch("socket.getaddrinfo", side_effect=AssertionError("review did DNS")):
            current = self.inspect()
            self.assertEqual(current.grant, inspection.grant)
            self.assertEqual(current.grant_status, "active")
            self.assertEqual(self.command("authorize", inspection).grant_status, "active")
        self.assertEqual(last_event_sequence(self.home), before)
        self.assertEqual(self.command("revoke", inspection).grant_status, "revoked")

    def test_invalid_caller_facts_fail_but_loose_source_removal_preserves_publication(self):
        from branespace.app.services.governance.connections.catalog.authority import (
            _require_catalog_caller,
        )
        from branespace.kernel.domain.extensions.plugins import PluginManifest

        original = json.loads(
            (self.roots[0] / "core.remote_tool_catalog_caller/plugin.json").read_text()
        )
        for change in (
            lambda raw: raw["capabilities"]["requires"].append("mcp.tool.invoke"),
            lambda raw: raw["capabilities"]["contract_requirements"][0]["accepts"][0].update(
                contract_digest="sha256:" + "0" * 64
            ),
            lambda raw: raw["entrypoints"].update(runtime="fake:register"),
        ):
            raw = copy.deepcopy(original)
            change(raw)
            with self.assertRaises(ValueError):
                _require_catalog_caller(self.runtime, PluginManifest.from_mapping(raw))
        runtime = replace(
            self.runtime,
            activated_manifest_digests=tuple(
                item
                for item in self.runtime.activated_manifest_digests
                if item.plugin_id != CATALOG_CALLER
            ),
        )
        with self.assertRaises(ValueError):
            _require_catalog_caller(runtime, PluginManifest.from_mapping(original))
        path = self.roots[0] / "core.remote_tool_catalog_caller/plugin.json"
        original_bytes = path.read_bytes()
        self.addCleanup(path.write_bytes, original_bytes)
        inspection = self.inspect()
        before = last_event_sequence(self.home)
        path.unlink()
        with patch("socket.getaddrinfo", side_effect=AssertionError("review did DNS")):
            current = self.inspect()
        self.assertEqual(current.grant, inspection.grant)
        self.assertEqual(current.grant_status, "missing")
        self.assertEqual(last_event_sequence(self.home), before)

    def test_grant_event_failure_rolls_back_the_projection_and_retry_is_still_an_explicit_action(
        self,
    ):
        from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore

        inspection = self.inspect()
        before = last_event_sequence(self.home)
        original = SQLiteEventStore.append

        def fail_after_event(store, **fields):
            original(store, **fields)
            raise RuntimeError("fixture event acknowledgement lost")

        with (
            patch.object(SQLiteEventStore, "append", fail_after_event),
            self.assertRaises(RemoteCatalogAuthorityUnavailable),
        ):
            self.command("authorize", inspection)
        self.assertEqual(last_event_sequence(self.home), before)
        with closing(connect_readonly_database(database_path(self.home))) as database:
            self.assertEqual(
                SQLiteScopedPermissionGrantStore(database).get_current_with_event_revision(
                    **asdict(inspection.grant)
                ),
                (None, None),
            )
        self.assertEqual(self.command("authorize", inspection).grant_status, "active")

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

    def test_inspection_lifetime_cannot_extend_the_original_explicit_option_snapshot(self):
        options = self.authority.client_options(**self.query)
        self.now[0] += 50
        inspection = self.authority.inspect(
            **self.query,
            remote_client_options_snapshot_id=options.remote_client_options_snapshot_id,
            option_id=options.options[0].option_id,
        )
        self.assertEqual(inspection.expires_in_seconds, 10)
        self.now[0] += 5
        self.assertEqual(self.command("authorize", inspection).expires_in_seconds, 5)
        self.now[0] += 5
        with self.assertRaises(RemoteCatalogAuthorityUnavailable):
            self.command("authorize", inspection)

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
