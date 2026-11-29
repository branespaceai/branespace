"""The real OAuth coordinator and MCP gateway share one canonical resource-use fence."""

import asyncio
import json
import shutil
import time
import unittest
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.runtime.plugins.artifacts import stage_plugin_runtime_artifacts
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    disable_plugin,
    enable_plugin,
)
from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.governance.connections import update_connection
from branespace.app.services.governance.connections.catalog.authority import (
    CATALOG_CALLER,
    RemoteCatalogAuthority,
    RemoteCatalogAuthorityUnavailable,
    RemoteCatalogCallerUnavailable,
    RemoteCatalogClientSelectionRequired,
    RemoteCatalogOAuthReauthorizationRequired,
)
from branespace.app.services.governance.connections.catalog.discovery import (
    RemoteCatalogDiscovery,
    RemoteCatalogDiscoveryUnavailable,
)
from branespace.app.services.governance.connections.catalog.sources import (
    update_custom_remote_source,
)
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.governance.authorizations.resource_use import (
    OAuthResourceUseUnavailable,
    require_no_active_resource_uses,
    require_recipient_current,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.plugins import PluginManifest
from tests.integration.extensions.authorization.discovery import (
    test_discovery_attempt as attempt_fixture,
)
from tests.integration.extensions.authorization.discovery import (
    test_discovery_sources as source_fixture,
)
from tests.support.connections.fixtures import last_event_sequence
from tests.support.extensions.contract_sidecars import install_and_activate
from tests.support.extensions.mcp_gateway import (
    catalog_grant_command,
    fault_server,
    reply,
    save_client_selection,
    tool,
)
from tests.support.plugins.catalog import conformance_plugin_directory
from tests.support.substrate.home import sqlite_storage_provider
from tools.repository.repository_paths import REPOSITORY_ROOT


class OAuthMcpCatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source_fixture.OAuthDiscoverySourceTests.setUpClass.__func__(cls)
        for name in ("core.tools", "provider.mcp", "core.remote_tool_catalog_caller"):
            source = cls.roots[0] / name
            original = (
                conformance_plugin_directory(name)
                if name in {"provider.mcp", "integration.mcp"}
                else REPOSITORY_ROOT / "plugins" / name
            )
            shutil.copytree(original, source)
            if name == "core.tools":
                continue
            path = source / "plugin.json"
            manifest = PluginManifest.from_mapping(json.loads(path.read_text()))
            revision = None
            if manifest.runtime_artifacts:
                revision = stage_plugin_runtime_artifacts(
                    app_home=cls.home,
                    plugin_id=manifest.id,
                    source_root=source,
                    artifact_paths=manifest.runtime_artifacts,
                ).runtime_artifact_revision
            install_and_activate(
                app_home=cls.home,
                source_root=cls.roots[0],
                manifest_path=path,
                manifest=manifest,
                runtime_artifact_revision=revision,
            )
        cls.runtime = load_plugin_runtime_providers(home=cls.home, plugin_source_roots=cls.roots)
        if not any(h.capability_name == "mcp.catalog.read" for h in cls.runtime.provider_handlers):
            raise AssertionError(
                [(r.plugin_id, r.state, r.detail) for r in cls.runtime.plugin_results]
            )
        handler = next(
            h.handler
            for h in cls.runtime.provider_handlers
            if h.capability_name == "mcp.catalog.read"
        )
        cls.http = handler.__wrapped__.__globals__["http"]
        shutil.copyfile(database_path(cls.home), cls.template)

    setUp = attempt_fixture.OAuthDiscoveryAttemptTests.setUp
    commands_for = attempt_fixture.OAuthDiscoveryAttemptTests.commands_for
    new_connection = attempt_fixture.OAuthDiscoveryAttemptTests.new_connection
    registration_command = attempt_fixture.OAuthDiscoveryAttemptTests.registration_command
    selection_setup = attempt_fixture.OAuthDiscoveryAttemptTests.selection_setup
    selected = attempt_fixture.OAuthDiscoveryAttemptTests.selected
    captured_provider = attempt_fixture.OAuthDiscoveryAttemptTests.captured_provider
    resolve = attempt_fixture.OAuthDiscoveryAttemptTests.resolve
    review_patch = staticmethod(attempt_fixture.OAuthDiscoveryAttemptTests.review_patch)
    selection_patch = staticmethod(attempt_fixture.OAuthDiscoveryAttemptTests.selection_patch)
    presenter = attempt_fixture.OAuthDiscoveryAttemptTests.presenter
    network = attempt_fixture.OAuthDiscoveryAttemptTests.network
    documents = attempt_fixture.OAuthDiscoveryAttemptTests.documents
    inspect = attempt_fixture.OAuthDiscoveryAttemptTests.inspect
    assert_durable_current = attempt_fixture.OAuthDiscoveryAttemptTests.assert_durable_current
    open_attempt = attempt_fixture.OAuthDiscoveryAttemptTests.open_attempt
    _exchange_case = attempt_fixture.OAuthDiscoveryAttemptTests._exchange_case

    def setup_catalog(self, *, expires_in=3600, allow_refresh=False, granted_scope=None):
        authorization, vault = self._exchange_case(
            {
                "access_token": "oauth.mcp.private.fixture",
                "token_type": "Bearer",
                "expires_in": expires_in,
                **({"refresh_token": "catalog.refresh.fixture"} if allow_refresh else {}),
                **({"scope": granted_scope} if granted_scope is not None else {}),
            },
            allow_refresh=allow_refresh,
        )
        self.authorization, self.vault = authorization, vault
        runtime = self.commands._mounted.loading_result
        handler = next(
            item.handler
            for item in runtime.provider_handlers
            if item.capability_name == "mcp.catalog.read"
        )
        # Each test owns a freshly mounted generation and its exact module.
        self.http = handler.__wrapped__.__globals__["http"]
        authority = RemoteCatalogAuthority(
            storage_provider=runtime._publication_metadata.storage_provider,
            home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=self.commands._mounted,
        )
        self.addCleanup(authority.close)
        self.catalog = RemoteCatalogDiscovery(authority=authority, vault=vault)
        self.addCleanup(self.catalog.close)
        query = {
            "source_id": self.exchange_source.source_brane_id,
            "connection_id": self.connection.connection_id,
        }
        options = authority.client_options(**query)
        self.assertEqual(len(options.options), 1)
        save_client_selection(authority, query=query, options=options)
        self.review = authority.inspect(
            **query,
            remote_client_options_snapshot_id=options.remote_client_options_snapshot_id,
            option_id=options.options[0].option_id,
        )
        catalog_grant_command(
            authority,
            action="authorize",
            authority_requirement_id=self.review.authority_requirement_id,
        )
        return authority

    def check_use(self, *, recipient=False):
        with closing(connect_existing_database(database_path(self.home))) as db:
            checker = require_recipient_current if recipient else require_no_active_resource_uses
            checker(db, SQLiteUnitOfWork(db), self.authorization.pointer["binding_digest"])

    def discover(self):
        return self.catalog.discover(
            authority_requirement_id=self.review.authority_requirement_id,
            command_origin="local.cli",
        )

    def test_authorized_catalog_releases_only_access_token_after_the_durable_marker(self):
        self.setup_catalog()
        self.check_use()

        def behavior(body, headers):
            self.assertEqual(headers["Authorization"], "Bearer oauth.mcp.private.fixture")
            self.assertEqual(
                self.catalog._read(self.catalog._live._record.payload["operation_id"]).state,
                "dispatch_started",
            )
            with self.assertRaises(OAuthResourceUseUnavailable):
                self.check_use()
            return reply(body, {"tools": [tool("oauth_echo")]})

        with fault_server(self.http, behavior) as requests:
            result = self.discover()
        self.assertEqual(result.status, "observed", result)
        self.assertEqual(len(requests), 1)
        self.check_use()
        current = self.catalog._read(result.operation_id)
        self.assertEqual(current.record.payload["credential_fences"]["credential_revision"], 1)
        self.assertIsNotNone(current.terminal_fact["response_admission_digest"])

    def test_catalog_uses_only_the_narrower_grant_from_a_named_request(self):
        registration = self.registration_command

        def request_read_and_write():
            commands, source, arguments = registration()
            arguments["fields"].update(
                default_scopes=["read", "write"], allowed_scopes=["read", "write"]
            )
            return commands, source, arguments

        with patch.object(self, "registration_command", side_effect=request_read_and_write):
            self.setup_catalog(granted_scope="read", allow_refresh=True)
        self.assertEqual(self.authorization.lifecycle.state, "ready")
        self.assertEqual(
            list(self.authorization.approvals[-1].payload["parents"]["requested_scopes"]),
            ["read", "write"],
        )
        self.assertEqual(list(self.authorization.binding["granted_scopes"]), ["read"])
        with fault_server(
            self.http, lambda body, _: reply(body, {"tools": [tool("read")]})
        ) as requests:
            self.assertEqual(self.discover().status, "observed")
        self.assertEqual(len(requests), 1)
        self.check_use()

    def test_disconnect_allows_the_existing_dispatch_to_settle_and_blocks_the_next_call(self):
        from branespace.app.services.governance.authorizations.custody import (
            credentials as credential_custody,
        )
        from branespace.app.services.governance.authorizations.lifecycle.disconnect import (
            disconnect_oauth_authorization,
        )

        self.setup_catalog()
        fenced = []

        def behavior(body, headers):
            pending = disconnect_oauth_authorization(
                storage_provider=sqlite_storage_provider(self.home),
                home=self.home,
                connection_id=self.connection.connection_id,
            )
            fenced.append(pending)
            self.assertTrue(pending.disconnect_requested)
            self.assertIsNotNone(pending.pointer)
            self.assertIsNone(pending.disconnects[-1].retirement)
            return reply(body, {"tools": [tool("last_authorized_catalog")]})

        with (
            patch.object(
                credential_custody, "default_secret_vault_registry", return_value=self.vault
            ),
            fault_server(self.http, behavior) as requests,
        ):
            observed = self.discover()
            self.assertEqual(observed.status, "observed", observed)
            self.assertEqual(len(requests), 1)
            self.assertTrue(fenced)
            with patch("socket.getaddrinfo", side_effect=AssertionError("fenced catalog used DNS")):
                blocked = self.discover()
            self.assertNotEqual(blocked.status, "observed")
            self.assertIsNone(self.catalog._read(blocked.operation_id))
            self.assertEqual(len(requests), 1)
            completed = disconnect_oauth_authorization(
                storage_provider=sqlite_storage_provider(self.home),
                home=self.home,
                connection_id=self.connection.connection_id,
            )
        self.assertEqual(completed.lifecycle.state, "disconnected")
        self.assertEqual(self.vault.values, {})

    def test_catalog_refreshes_before_reserving_and_uses_the_new_access_token_once(self):
        from branespace.app.services.governance.authorizations.lifecycle import (
            readiness as resource_authorization,
        )
        from branespace.app.services.governance.authorizations.lifecycle import (
            refresh as refresh_attempt,
        )

        authority = self.setup_catalog(expires_in=110, allow_refresh=True)
        original_refresh = refresh_attempt.refresh_oauth_authorization
        refresh_completed = []

        def timed_refresh(**values):
            result = original_refresh(**values)
            refresh_completed.append(time.time_ns() // 1_000_000)
            return result

        # Reopening settings after expiry must still reach the explicit discovery
        # action. Reviewing and granting catalog access perform no refresh themselves.
        with (
            patch.object(
                resource_authorization,
                "time",
                SimpleNamespace(time_ns=lambda: time.time_ns() + 111_000_000_000),
            ),
            patch("socket.getaddrinfo", side_effect=AssertionError("Catalog review used DNS")),
            patch.object(
                self.vault, "read_secret", side_effect=AssertionError("Catalog review read a token")
            ),
        ):
            self.review = authority.inspect_saved(
                source_id=self.exchange_source.source_brane_id,
                connection_id=self.connection.connection_id,
            )
            catalog_grant_command(
                authority,
                action="authorize",
                authority_requirement_id=self.review.authority_requirement_id,
            )

        def behavior(body, headers):
            self.assertEqual(headers["Authorization"], "Bearer catalog.rotated.access.fixture")
            current = self.inspect()
            self.assertEqual(current.lifecycle.state, "ready")
            self.assertEqual(current.pointer["bundle_revision"], 2)
            return reply(body, {"tools": [tool("refreshed_echo")]})

        with (
            self.network(
                (
                    {
                        "access_token": "catalog.rotated.access.fixture",
                        "token_type": "Bearer",
                        "expires_in": 3600,
                    },
                )
            ),
            patch.object(refresh_attempt, "refresh_oauth_authorization", side_effect=timed_refresh),
            fault_server(self.http, behavior) as requests,
        ):
            result = self.discover()
        self.assertEqual(result.status, "observed", result)
        self.assertEqual(len(requests), 1)
        self.assertEqual(len(self.sockets), 1)
        operation = self.catalog._read(result.operation_id)
        self.assertEqual(operation.record.payload["credential_fences"]["credential_revision"], 2)
        self.assertEqual(len(refresh_completed), 1)
        self.assertGreaterEqual(
            operation.record.payload["issued_at_epoch_ms"], refresh_completed[0]
        )
        self.assertEqual(
            operation.record.payload["deadline_epoch_ms"]
            - operation.record.payload["issued_at_epoch_ms"],
            60_000,
        )
        self.assertEqual(self.inspect().binding, self.authorization.binding)

    def test_rejected_catalog_allows_refresh_after_expiry_and_owner_restart(self):

        authority = self.setup_catalog(expires_in=180, allow_refresh=True)

        def malformed(body, headers):
            with self.assertRaises(OAuthResourceUseUnavailable):
                self.check_use()
            return reply(body, {"tools": [tool() | {"inputSchema": {"type": "invalid"}}]})

        original_write = self.catalog._write

        def checked_write(method, **fields):
            if method == "reject":
                self.assertFalse(self.catalog._live._open)
                # Closing memory alone is insufficient: publication of the
                # terminal fact is the credential writer's release boundary.
                with self.assertRaises(OAuthResourceUseUnavailable):
                    self.check_use()
            return original_write(method, **fields)

        with (
            patch.object(self.catalog, "_write", side_effect=checked_write),
            fault_server(self.http, malformed) as requests,
        ):
            rejected = self.discover()
        self.assertEqual(
            (rejected.status, rejected.diagnostic_code), ("rejected", "catalog_invalid")
        )
        self.assertEqual(len(requests), 1)
        self.check_use()
        self.check_use(recipient=True)
        self.catalog.close()
        authority.close()

        # Reopen owners and replay the saved rejection after the credential has
        # expired. No in-memory "finished" set can make this pass.
        authority = RemoteCatalogAuthority(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=self.commands._mounted,
        )
        self.addCleanup(authority.close)
        self.catalog = RemoteCatalogDiscovery(authority=authority, vault=self.vault)
        self.addCleanup(self.catalog.close)
        future = time.time_ns() + 181_000_000_000

        def refreshed(body, headers):
            self.assertEqual(headers["Authorization"], "Bearer catalog.rotated.after.rejection")
            return reply(body, {"tools": [tool()]})

        with (
            patch.object(time, "time_ns", return_value=future),
            patch.object(time, "time", return_value=future / 1_000_000_000),
            self.network(
                (
                    {
                        "access_token": "catalog.rotated.after.rejection",
                        "token_type": "Bearer",
                        "expires_in": 3600,
                    },
                )
            ),
            fault_server(self.http, refreshed) as requests,
        ):
            self.review = authority.inspect_saved(
                source_id=self.exchange_source.source_brane_id,
                connection_id=self.connection.connection_id,
            )
            observed = self.discover()
            self.assertEqual(observed.status, "observed", observed)
            self.assertEqual(len(requests), 1)
            self.assertEqual(len(self.sockets), 1)
            current = self.inspect()
            self.assertEqual(current.pointer["bundle_revision"], 2)
            self.assertEqual(current.binding, self.authorization.binding)
            self.assertEqual(self.catalog._read(rejected.operation_id).state, "rejected")
            self.check_use()

    def test_missing_catalog_rejection_retains_the_use_fence_after_expiry(self):
        self.setup_catalog()
        original_write = self.catalog._write

        def fail_rejection(method, **fields):
            if method == "reject":
                raise OSError("fixture rejection write failed")
            return original_write(method, **fields)

        with (
            patch.object(self.catalog, "_write", side_effect=fail_rejection),
            fault_server(self.http, lambda body, _: reply(body, {"tools": False})) as requests,
        ):
            result = self.discover()
        self.assertEqual((result.status, result.dispatch_status), ("unavailable", "unknown"))
        self.assertEqual(self.catalog._read(result.operation_id).state, "dispatch_started")
        self.assertEqual(len(requests), 1)
        self.catalog.close()
        with (
            patch.object(time, "time_ns", return_value=time.time_ns() + 86_400_000_000_000),
            self.assertRaises(OAuthResourceUseUnavailable),
        ):
            self.check_use()

    def test_credential_must_outlive_the_complete_resource_deadline_and_refresh_skew(self):
        self.setup_catalog(expires_in=110)
        with (
            patch(
                "socket.getaddrinfo", side_effect=AssertionError("Short credential reached DNS")
            ) as dns,
            patch.object(
                self.vault,
                "read_secret",
                side_effect=AssertionError("Short credential was released"),
            ) as vault,
        ):
            result = self.discover()
        self.assertNotEqual(result.status, "observed")
        self.assertIsNone(self.catalog._read(result.operation_id))
        dns.assert_not_called()
        vault.assert_not_called()
        self.check_use()

    def test_connection_rename_requires_new_oauth_review_after_explicit_gateway_reselection(self):
        self._assert_edited_binding_requires_new_oauth_review(source_changed=False)

    def test_source_change_requires_new_oauth_review_after_explicit_gateway_reselection(self):
        self._assert_edited_binding_requires_new_oauth_review(source_changed=True)

    def test_catalog_caller_reactivation_preserves_ready_oauth_and_saved_gateway(self):
        authority = self.setup_catalog()
        query = {
            "source_id": self.exchange_source.source_brane_id,
            "connection_id": self.connection.connection_id,
        }
        original_choice = authority.read_client_selection(**query)
        original_authorization = self.inspect()
        original_review = authority.inspect_saved(**query)
        lifecycle = {
            "home": self.home,
            "plugin_source_roots": self.roots,
            "plugin_id": CATALOG_CALLER,
            "command_origin": "local.cli",
        }

        def remount():
            runtime = load_plugin_runtime_providers(home=self.home, plugin_source_roots=self.roots)
            mounted = mount_plugin_runtime(
                home=self.home, source_roots=self.roots, loading_result=runtime
            )
            self.addCleanup(lambda: asyncio.run(mounted.stop()))
            reopened = RemoteCatalogAuthority(
                storage_provider=sqlite_storage_provider(self.home),
                home=self.home,
                plugin_source_roots=self.roots,
                mounted_runtime=mounted,
            )
            self.addCleanup(reopened.close)
            return reopened

        with (
            patch("socket.getaddrinfo", side_effect=AssertionError("review did DNS")),
            patch.object(
                self.vault, "read_secret", side_effect=AssertionError("review read token")
            ),
        ):
            disable_plugin(**lifecycle)
            unavailable = remount()
            before = last_event_sequence(self.home)
            with self.assertRaisesRegex(
                RemoteCatalogCallerUnavailable, "^remote_catalog_caller_unavailable$"
            ):
                unavailable.inspect_saved(**query)
            self.assertEqual(last_event_sequence(self.home), before)
            enable_plugin(**lifecycle)
            self.assertTrue(activate_plugin(**lifecycle).activated)
            recovered = remount()
            before = last_event_sequence(self.home)
            review = recovered.inspect_saved(**query)
            self.assertEqual(review.grant_status, "active")
            self.assertEqual(review.grant, original_review.grant)
            self.assertEqual(recovered.read_client_selection(**query), original_choice)
            self.assertEqual(self.inspect(), original_authorization)
            self.assertEqual(last_event_sequence(self.home), before)

    def _assert_edited_binding_requires_new_oauth_review(self, *, source_changed):
        authority = self.setup_catalog()
        query = {
            "source_id": self.exchange_source.source_brane_id,
            "connection_id": self.connection.connection_id,
        }
        command = {
            "storage_provider": sqlite_storage_provider(self.home),
            "home": self.home,
            "plugin_source_roots": self.roots,
            "connection_id": self.connection.connection_id,
            "command_origin": "local.cli",
        }
        if source_changed:
            update_custom_remote_source(
                **command,
                source_brane_id=self.exchange_source.source_brane_id,
                expected_revision=self.exchange_source.revision,
                content=self.exchange_source.content.payload | {"public_name": "Renamed source"},
            )
        else:
            update_connection(
                **command,
                display_name="Renamed connection",
                settings=self.connection.settings,
                secret_refs=self.connection.secret_refs,
            )
        with (
            patch("socket.getaddrinfo", side_effect=AssertionError("review did DNS")),
            patch.object(
                self.vault, "read_secret", side_effect=AssertionError("review read token")
            ),
        ):
            before = last_event_sequence(self.home)
            with self.assertRaises(RemoteCatalogClientSelectionRequired):
                authority.inspect_saved(**query)
            self.assertEqual(last_event_sequence(self.home), before)
            save_client_selection(
                authority,
                query=query,
                options=authority.client_options(**query),
                expected_revision=1,
            )
            after_selection = last_event_sequence(self.home)
            with self.assertRaisesRegex(
                RemoteCatalogOAuthReauthorizationRequired,
                "^remote_oauth_reauthorization_required$",
            ):
                authority.inspect_saved(**query)
            # Historical sign-in state does not prove readiness for changed parents.
            self.assertEqual(self.inspect().lifecycle.state, "ready")
            self.assertEqual(last_event_sequence(self.home), after_selection)

    def test_reflected_bearer_blocks_the_generation_and_retains_its_use_fence(self):
        authority = self.setup_catalog()

        def behavior(body, headers):
            return reply(
                body, {"tools": [dict(tool("echo"), description="oauth.mcp.private.fixture")]}
            )

        with fault_server(self.http, behavior) as requests:
            result = self.discover()
        self.assertEqual(result.status, "rejected")
        self.assertEqual(result.diagnostic_code, "credential_reflection_blocked")
        self.assertEqual(len(requests), 1)
        self.assertIsNone(result.response)
        self.assertEqual(self.inspect().lifecycle.state, "ready")
        for recipient in (False, True):
            with self.assertRaises(OAuthResourceUseUnavailable):
                self.check_use(recipient=recipient)
        with (
            patch(
                "socket.getaddrinfo", side_effect=AssertionError("reflected recipient was reused")
            ),
            self.assertRaises(RemoteCatalogAuthorityUnavailable),
        ):
            authority.inspect_saved(
                source_id=self.exchange_source.source_brane_id,
                connection_id=self.connection.connection_id,
            )
        with (
            patch(
                "socket.getaddrinfo", side_effect=AssertionError("reflected recipient was reused")
            ),
            self.assertRaises(RemoteCatalogDiscoveryUnavailable),
        ):
            self.discover()
        repaired, _ = self._exchange_case(
            {"access_token": "new.oauth.mcp.fixture", "token_type": "Bearer", "expires_in": 3600},
            source=self.exchange_source,
            vault=self.vault,
            replace_existing=True,
        )
        self.assertEqual(repaired.lifecycle.state, "ready")
        self.assertNotEqual(
            repaired.pointer["binding_digest"], self.authorization.pointer["binding_digest"]
        )
        self.authorization = repaired
        self.check_use(recipient=True)
        self.review = authority.inspect_saved(
            source_id=self.exchange_source.source_brane_id,
            connection_id=self.connection.connection_id,
        )
        with self.assertRaises(RemoteCatalogDiscoveryUnavailable):
            self.discover()
        catalog_grant_command(
            authority,
            action="authorize",
            authority_requirement_id=self.review.authority_requirement_id,
        )

        def fresh_response(body, headers):
            self.assertEqual(headers["Authorization"], "Bearer new.oauth.mcp.fixture")
            return reply(body, {"tools": [tool("repaired")]})

        with fault_server(self.http, fresh_response) as seen:
            self.assertEqual(self.discover().status, "observed")
        self.assertEqual(len(seen), 1)
