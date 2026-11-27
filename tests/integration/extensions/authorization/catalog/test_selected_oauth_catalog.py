"""Real catalog dispatch and readback retain the selected OAuth authority history."""

import asyncio
import json
import os
import shutil
import tempfile
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.storage import selection as provider_selection
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.governance.authorizations.ceremony import exchange
from branespace.app.services.governance.authorizations.custody import credentials
from branespace.app.services.governance.authorizations.lifecycle import readiness, refresh
from branespace.app.services.governance.authorizations.lifecycle.disconnect import (
    disconnect_oauth_authorization,
)
from branespace.app.services.governance.connections.catalog.authority import (
    RemoteCatalogAuthority,
    RemoteCatalogAuthorityUnavailable,
)
from branespace.app.services.governance.connections.catalog.discovery import (
    RemoteCatalogDiscovery,
    RemoteCatalogDiscoveryUnavailable,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.ports.external_authorizations.ceremonies import AuthorizationCeremonyConflict
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionScopeError,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.credentials import (
    POINTER_SCHEMA_ID,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    value_digest,
)
from tests.integration.extensions.authorization.registration_storage.fixture import storage
from tests.integration.extensions.authorization.registration_storage.selection_fixture import (
    SelectionFixture,
)
from tests.integration.extensions.authorization.registration_storage.test_callback_recovery import (
    CallbackRecoveryFixture,
)
from tests.integration.extensions.authorization.registration_storage.typed_selection_fixture import (
    TypedSelectionFixture,
)
from tests.support.extensions.mcp_gateway import (
    catalog_grant_command,
    fault_server,
    lose_catalog_writer_acknowledgement,
    reply,
    save_client_selection,
    tool,
)
from tests.support.plugins.catalog import conformance_plugin_directory
from tools.repository.repository_paths import REPOSITORY_ROOT


class SelectedOAuthCatalogContract(CallbackRecoveryFixture):
    def arrange(self):
        super().arrange()
        asyncio.run(self.mounted.stop())
        for name in ("core.tools", "provider.mcp", "core.remote_tool_catalog_caller"):
            original = (
                conformance_plugin_directory(name)
                if name == "provider.mcp"
                else REPOSITORY_ROOT / "plugins" / name
            )
            shutil.copytree(original, self.root / name)
            if name == "core.tools":
                continue
            args = dict(
                home=self.home,
                plugin_source_roots=self.roots,
                plugin_id=json.loads((self.root / name / "plugin.json").read_text())["id"],
                command_origin="local.cli",
                storage_provider=self.provider,
            )
            install_plugin(**args)
            enable_plugin(**args)
            activation = activate_plugin(**args)
            self.assertTrue(activation.activated, activation.failure_code)
        self.remount()

    @contextmanager
    def authorized(self, *, expires_in=3600, allow_refresh=False):
        token = dict(
            access_token="synthetic-selected-catalog-access",
            token_type="Bearer",
            expires_in=expires_in,
            **({"refresh_token": "synthetic-selected-catalog-refresh"} if allow_refresh else {}),
        )
        with self.pending_callback(allow_refresh=allow_refresh, token=token) as (query, uri, vault):
            with self.callback_context(query, uri) as (attempt, validated):
                self.authorization = exchange.exchange_authorization_code(attempt, validated)
            self.vault = vault
            handler = next(
                h.handler
                for h in self.runtime.provider_handlers
                if h.capability_name == "mcp.catalog.read"
            )
            self.http = handler.__wrapped__.__globals__["http"]
            self.authority = self.new_authority()
            self.catalog = RemoteCatalogDiscovery(authority=self.authority, vault=vault)
            self.addCleanup(self.catalog.close)
            self.catalog_query = dict(
                source_id=self.source_id, connection_id=self.connection.connection_id
            )
            options = self.authority.client_options(**self.catalog_query)
            self.snapshot_id = options.remote_client_options_snapshot_id
            self.assertEqual(len(options.options), 1)
            save_client_selection(self.authority, query=self.catalog_query, options=options)
            self.review = self.authority.inspect(
                **self.catalog_query,
                remote_client_options_snapshot_id=options.remote_client_options_snapshot_id,
                option_id=options.options[0].option_id,
            )
            catalog_grant_command(
                self.authority,
                action="authorize",
                authority_requirement_id=self.review.authority_requirement_id,
            )
            yield

    def new_authority(self):
        result = RemoteCatalogAuthority(
            home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=self.mounted,
            storage_provider=self.reopen(),
        )
        self.addCleanup(result.close)
        return result

    def test_oauth_readiness_keeps_fresh_home_identity_after_path_retargeting(self):
        with self.authorized():
            selection = self.authority._require(self.review.authority_requirement_id).selection
            directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
            alias = directory / "readiness-home-alias"
            alias.symlink_to(self.home, target_is_directory=True)
            args = dict(
                home=alias,
                plugin_source_roots=self.roots,
                mounted_runtime=self.mounted,
                storage_provider=self.reopen(),
                selection=selection,
            )
            current = readiness.resolve_oauth_mcp_authorization(**args)
            self.assertEqual(current.snapshot.binding, self.authorization.binding)
            other = directory / "different-home"
            other.mkdir()
            alias.unlink()
            alias.symlink_to(other, target_is_directory=True)
            with (
                patch.object(
                    self.vault, "read_secret", side_effect=AssertionError("metadata egress")
                ),
                self.assertRaises(ValueError),
            ):
                readiness.resolve_oauth_mcp_authorization(**args)

    def discover(self):
        return self.catalog.discover(
            authority_requirement_id=self.review.authority_requirement_id,
            command_origin="local.cli",
        )

    def journal(self, session):
        return session.authorization_ceremony_store(
            require_parents_current=self.deny_admission,
            require_presenter_decision=self.deny_admission,
            require_coordinator_start=self.deny_admission,
        )

    def check_use(self):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.journal(session)._require_resources_idle(
                self.authorization.pointer["binding_digest"]
            )

    def read_catalog(self, identity):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            return session.catalog_operations.get(identity)

    def test_catalog_dispatch_and_reopened_observation_use_selected_authority(self):
        with self.authorized():
            self.check_use()

            def behavior(body, headers):
                self.assertEqual(
                    headers["Authorization"], "Bearer synthetic-selected-catalog-access"
                )
                identity = self.catalog._live._record.payload["operation_id"]
                self.assertEqual(self.read_catalog(identity).state, "dispatch_started")
                with self.assertRaises(AuthorizationCeremonyConflict):
                    self.check_use()
                return reply(body, {"tools": [tool("selected_oauth_echo")]})

            with fault_server(self.http, behavior) as requests:
                result = self.discover()
            self.assertEqual(result.status, "observed", result)
            self.assertEqual(len(requests), 1)
            self.check_use()
            current = self.read_catalog(result.operation_id)
            self.assertEqual(current.record.payload["credential_fences"]["credential_revision"], 1)
            self.assertIsNotNone(current.terminal_fact["response_admission_digest"])
            reopened = RemoteCatalogDiscovery(authority=self.new_authority(), vault=self.vault)
            self.addCleanup(reopened.close)
            with self.reopen().session(readonly=True) as session, session.read_snapshot():
                revision = session.catalog_operations.require_observation_current(current)
                facts = json.dumps(
                    [to_json_compatible(e.payload) for e in session.events.list_events()]
                )
            with (
                patch("socket.getaddrinfo", side_effect=AssertionError("saved read used network")),
                patch.object(
                    self.vault, "read_secret", side_effect=AssertionError("saved read used token")
                ),
            ):
                observation = reopened._saved_binding_observation_at(revision, self.snapshot_id)
            self.assertEqual(observation.journal, current)
            self.assertNotIn("synthetic-selected-catalog-access", facts)

    def test_disconnect_preserves_only_already_dispatched_custody(self):
        with self.authorized():

            def disconnect():
                return disconnect_oauth_authorization(
                    home=self.home,
                    connection_id=self.connection.connection_id,
                    storage_provider=self.reopen(),
                )

            def behavior(body, _):
                current = disconnect()
                self.assertTrue(current.disconnect_requested)
                self.assertIsNotNone(current.pointer)
                self.assertIsNone(current.disconnects[-1].retirement)
                return reply(body, {"tools": [tool()]})

            with (
                patch.object(credentials, "default_secret_vault_registry", return_value=self.vault),
                fault_server(self.http, behavior) as requests,
            ):
                result = self.discover()
                self.assertEqual(result.status, "observed", result)
                self.assertEqual(len(requests), 1)
                with patch.object(
                    self.vault, "read_secret", side_effect=AssertionError("new custody")
                ):
                    blocked = self.discover()
                self.assertIsNone(self.read_catalog(blocked.operation_id))
                self.assertEqual(len(requests), 1)
                self.assertEqual(disconnect().lifecycle.state, "disconnected")
                self.assertEqual(self.vault.values, {})

    def test_reflection_persists_recipient_rejection_across_reopen(self):
        with self.authorized():
            with fault_server(
                self.http,
                lambda body, _: reply(
                    body, {"tools": [tool() | {"description": "synthetic-selected-catalog-access"}]}
                ),
            ) as requests:
                result = self.discover()
            self.assertEqual(
                (result.status, result.diagnostic_code),
                ("rejected", "credential_reflection_blocked"),
            )
            self.assertEqual(len(requests), 1)
            self.assertIsNone(result.response)
            self.assertEqual(self.read_catalog(result.operation_id).state, "rejected")
            with self.assertRaises(AuthorizationCeremonyConflict):
                self.check_use()
            reopened = self.new_authority()
            with (
                patch.object(
                    self.vault,
                    "read_secret",
                    side_effect=AssertionError("rejected recipient read token"),
                ),
                self.assertRaises(RemoteCatalogAuthorityUnavailable),
            ):
                reopened.inspect_saved(**self.catalog_query)

    def test_refresh_finishes_before_catalog_reservation_and_releases_only_new_access(self):
        with self.authorized(expires_in=110, allow_refresh=True):

            def behavior(body, headers):
                self.assertEqual(
                    headers["Authorization"], "Bearer synthetic-refreshed-catalog-access"
                )
                current = self.inspect()
                self.assertEqual(current.lifecycle.state, "ready")
                self.assertEqual(current.pointer["bundle_revision"], 2)
                return reply(body, {"tools": [tool()]})

            with (
                self.network(
                    (
                        dict(
                            access_token="synthetic-refreshed-catalog-access",
                            token_type="Bearer",
                            expires_in=3600,
                        ),
                    )
                ),
                fault_server(self.http, behavior) as requests,
            ):
                result = self.discover()
            self.assertEqual(result.status, "observed", result)
            self.assertEqual(len(requests), 1)
            self.assertEqual(len(self.sockets), 1)
            self.assertEqual(self.inspect().binding, self.authorization.binding)
            self.assertEqual(
                self.read_catalog(result.operation_id).record.payload["credential_fences"][
                    "credential_revision"
                ],
                2,
            )

    def test_insufficient_credential_lifetime_releases_no_secret_or_request(self):
        with self.authorized(expires_in=110):
            with (
                patch(
                    "socket.getaddrinfo", side_effect=AssertionError("short credential used DNS")
                ) as dns,
                patch.object(
                    self.vault,
                    "read_secret",
                    side_effect=AssertionError("short credential released"),
                ) as vault,
            ):
                result = self.discover()
            self.assertNotEqual(result.status, "observed")
            self.assertIsNone(self.read_catalog(result.operation_id))
            dns.assert_not_called()
            vault.assert_not_called()

    def test_revoked_grant_blocks_credentials_before_dispatch(self):
        with self.authorized():
            catalog_grant_command(
                self.authority,
                action="revoke",
                authority_requirement_id=self.review.authority_requirement_id,
            )
            with (
                patch.object(
                    self.vault,
                    "read_secret",
                    side_effect=AssertionError("revoked grant released token"),
                ) as vault,
                self.assertRaises(RemoteCatalogDiscoveryUnavailable),
            ):
                self.discover()
            vault.assert_not_called()
            self.check_use()

    def test_captured_provider_survives_ambient_selection_change(self):
        with self.authorized():
            with (
                patch.object(
                    provider_selection,
                    "select_core_storage",
                    side_effect=AssertionError("catalog reselected provider"),
                ),
                fault_server(
                    self.http, lambda body, _: reply(body, {"tools": [tool()]})
                ) as requests,
            ):
                result = self.discover()
            self.assertEqual(result.status, "observed", result)
            self.assertEqual(len(requests), 1)
            self.assertEqual(self.read_catalog(result.operation_id).state, "observed")

    def test_revocation_after_dispatch_is_checked_before_credential_release(self):
        with self.authorized():
            original = self.catalog._mark

            def revoke(context):
                cutoff = original(context)
                catalog_grant_command(
                    self.authority,
                    action="revoke",
                    authority_requirement_id=self.review.authority_requirement_id,
                )
                return cutoff

            with (
                patch.object(self.catalog, "_mark", revoke),
                patch.object(
                    self.vault,
                    "read_secret",
                    side_effect=AssertionError("revocation released token"),
                ) as vault,
                fault_server(
                    self.http, lambda body, _: reply(body, {"tools": [tool()]})
                ) as requests,
            ):
                result = self.discover()
            self.assertEqual((result.status, result.dispatch_status), ("rejected", "started"))
            self.assertIsNone(result.response)
            self.assertEqual(self.read_catalog(result.operation_id).state, "rejected")
            self.assertEqual(len(requests), 0)
            vault.assert_not_called()

    def test_grant_revoked_during_vault_read_prevents_catalog_transmission(self):
        with self.authorized():
            read_secret = self.vault.read_secret
            revoked = []

            def read_then_revoke(reference):
                value = read_secret(reference)
                if not revoked:
                    revoked.append(True)
                    catalog_grant_command(
                        self.authority,
                        action="revoke",
                        authority_requirement_id=self.review.authority_requirement_id,
                    )
                return value

            with (
                patch.object(self.vault, "read_secret", read_then_revoke),
                fault_server(
                    self.http, lambda body, _: reply(body, {"tools": [tool()]})
                ) as requests,
            ):
                result = self.discover()
            self.assertEqual(revoked, [True])
            self.assertEqual((result.status, result.dispatch_status), ("rejected", "started"))
            self.assertIsNone(result.response)
            self.assertEqual(self.read_catalog(result.operation_id).state, "rejected")
            self.assertEqual(len(requests), 0)

    def test_saved_metadata_uses_binding_generation_after_access_token_refresh(self):
        with self.authorized(expires_in=180, allow_refresh=True):
            with fault_server(self.http, lambda body, _: reply(body, {"tools": [tool()]})):
                result = self.discover()
            self.assertEqual(result.status, "observed", result)
            current = self.read_catalog(result.operation_id)
            with self.reopen().session(readonly=True) as session, session.read_snapshot():
                revision = session.catalog_operations.require_observation_current(current)
            future = time.time_ns() + 181_000_000_000
            with (
                patch.object(time, "time_ns", return_value=future),
                patch.object(time, "time", return_value=future / 1_000_000_000),
                self.network(
                    (
                        dict(
                            access_token="synthetic-later-access",
                            token_type="Bearer",
                            expires_in=3600,
                        ),
                    )
                ),
            ):
                after = refresh.refresh_oauth_authorization(
                    home=self.home,
                    plugin_source_roots=self.roots,
                    mounted_runtime=self.mounted,
                    connection_id=self.connection.connection_id,
                    expected_pointer_digest=value_digest(
                        POINTER_SCHEMA_ID, self.authorization.pointer
                    ),
                    operation_deadline_epoch_ms=future // 1_000_000 + 60_000,
                    vault=self.vault,
                    storage_provider=self.reopen(),
                )
                self.assertEqual(after.pointer_revision, self.authorization.pointer_revision + 1)
                self.assertEqual(after.binding, self.authorization.binding)
                self.assertEqual(len(self.sockets), 1)
                reopened = RemoteCatalogDiscovery(authority=self.new_authority(), vault=self.vault)
                self.addCleanup(reopened.close)
                with (
                    patch(
                        "socket.getaddrinfo",
                        side_effect=AssertionError("saved metadata replayed request"),
                    ),
                    patch.object(
                        self.vault,
                        "read_secret",
                        side_effect=AssertionError("saved metadata read token"),
                    ),
                ):
                    saved = reopened._saved_result_source_observation_at(
                        revision, self.snapshot_id, readiness_revision=revision
                    )
                self.assertEqual(saved.journal, current)
                self.assertEqual(saved.readiness_revision, revision)

    def test_lost_dispatch_acknowledgement_releases_no_token_or_request(self):
        with self.authorized():
            lost = self.enterContext(
                lose_catalog_writer_acknowledgement(
                    self.catalog,
                    "dispatch_started",
                    error_type=TransactionCommitOutcomeUnknownError,
                )
            )
            with (
                patch.object(
                    self.vault,
                    "read_secret",
                    side_effect=AssertionError("unacknowledged dispatch released token"),
                ) as vault,
                fault_server(
                    self.http, lambda body, _: reply(body, {"tools": [tool()]})
                ) as requests,
            ):
                result = self.discover()
            self.assertEqual(lost, [result.operation_id])
            self.assertEqual((result.status, result.dispatch_status), ("rejected", "started"))
            self.assertEqual(self.read_catalog(result.operation_id).state, "rejected")
            self.assertEqual(len(requests), 0)
            vault.assert_not_called()
            self.check_use()

    def test_lost_observation_acknowledgement_preserves_known_durable_fact(self):
        with self.authorized():
            lost = self.enterContext(
                lose_catalog_writer_acknowledgement(
                    self.catalog,
                    "observed",
                    error_type=TransactionCommitOutcomeUnknownError,
                )
            )
            with fault_server(
                self.http, lambda body, _: reply(body, {"tools": [tool()]})
            ) as requests:
                result = self.discover()
            self.assertEqual(lost, [result.operation_id])
            self.assertEqual((result.status, result.dispatch_status), ("unavailable", "started"))
            self.assertEqual(self.read_catalog(result.operation_id).state, "observed")
            self.assertEqual(len(requests), 1)
            with self.assertRaises(RemoteCatalogDiscoveryUnavailable):
                self.catalog.observation(operation_id=result.operation_id)
            self.check_use()

    def test_missing_rejection_keeps_custody_after_expiry(self):
        with self.authorized():
            original = self.catalog._write

            def write(method, **fields):
                if method == "reject":
                    raise OSError("synthetic rejected write unavailable")
                return original(method, **fields)

            with (
                patch.object(self.catalog, "_write", write),
                fault_server(self.http, lambda body, _: reply(body, {"tools": False})) as requests,
            ):
                result = self.discover()
            self.assertEqual((result.status, result.dispatch_status), ("unavailable", "unknown"))
            self.assertEqual(self.read_catalog(result.operation_id).state, "dispatch_started")
            self.assertEqual(len(requests), 1)
            self.catalog.close()
            with (
                patch.object(time, "time_ns", return_value=time.time_ns() + 86_400_000_000_000),
                self.assertRaises(AuthorizationCeremonyConflict),
            ):
                self.check_use()

    def test_coherent_join_requires_existing_selected_snapshot_or_writer(self):
        with self.reopen().session() as session, self.reopen().session(readonly=True) as foreign:
            with self.assertRaises(TransactionScopeError):
                session.require_coherent_read()
            with session.read_snapshot():
                session.require_coherent_read()
                with (
                    patch.object(session, "catalog_operations", foreign.catalog_operations),
                    self.assertRaises(TransactionScopeError),
                ):
                    session.require_coherent_read()
            with self.assertRaises(TransactionScopeError):
                session.require_coherent_read()
            with session.transaction():
                session.require_coherent_read()
            with self.assertRaises(TransactionScopeError):
                session.require_coherent_read()


class TypedMetadataContract(CallbackRecoveryFixture, TypedSelectionFixture):
    arrange = TypedSelectionFixture.arrange
    consumer_class = "typed_capability"

    def test_selected_typed_readiness_is_metadata_only_and_preserves_binding(self):
        with self.pending_callback() as (query, uri, vault):
            with self.callback_context(query, uri) as (attempt, validated):
                published = exchange.exchange_authorization_code(attempt, validated)
            before = self.inspect()
            self.assertEqual(before.binding, published.binding)
            args = dict(
                home=self.home,
                plugin_source_roots=self.roots,
                mounted_runtime=self.mounted,
                storage_provider=self.reopen(),
            )
            with (
                patch("socket.getaddrinfo", side_effect=AssertionError("metadata lookup used DNS")),
                patch.object(
                    vault,
                    "read_secret",
                    side_effect=AssertionError("metadata lookup released token"),
                ),
            ):
                current = readiness.resolve_oauth_typed_authorization(
                    **args, provider_id=self.source_id, connection_id=self.connection.connection_id
                )
                choices = readiness.ready_oauth_typed_authorizations(**args)
            self.assertEqual(current.snapshot.binding, before.binding)
            self.assertEqual(len(choices), 1)
            self.assertEqual(choices[0].snapshot, current.snapshot)
            self.assertEqual(self.inspect(), before)


class SQLiteTypedMetadataTests(TypedMetadataContract, unittest.TestCase):
    setUp = SelectionFixture.sqlite_setup
    reopen = storage.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLTypedMetadataTests(TypedMetadataContract, unittest.TestCase):
    setUp = SelectionFixture.postgres_setup
    reopen = storage.PostgreSQLConversationStorageTests.reopen


class SQLiteSelectedOAuthCatalogTests(SelectedOAuthCatalogContract, unittest.TestCase):
    setUp = SelectionFixture.sqlite_setup
    reopen = storage.SQLiteConversationStorageTests.reopen

    def test_connection_source_and_selection_share_their_current_read(self):
        from branespace.data_layer.common.transactions.connections.leased_handles import (
            LeaseConnection,
        )
        from branespace.kernel.domain.tools.remote.client_selections import (
            remote_client_selection_id,
        )
        from tests.support.agents.performance.budgets import statement_executions
        from tests.support.agents.performance.timer import StageTimer

        _, custom, _ = self.custom()
        connection_id = self.connection.connection_id
        for source_id in (self.source_id, custom["source_id"]):
            for include_saved in (False, True):
                with (
                    self.subTest(source=source_id, saved=include_saved),
                    self.provider.phase_session(readonly=True) as visit,
                    visit.admitted_read() as (session, _),
                ):
                    timer = StageTimer(capture_statement_callsites=True)
                    timer.watch(
                        LeaseConnection._invoke_native, kind="statement", label="native_statement"
                    )
                    with timer:
                        session.catalog_operations.acquire_client_selection(
                            source_id, connection_id, include_saved=include_saved
                        )
                        connection, _ = session.connections.get_active_with_event_revision(
                            connection_id
                        )
                        self.assertEqual(connection.connection_id, connection_id)
                        if source_id == custom["source_id"]:
                            self.assertEqual(
                                session.remote_sources.get(source_id).connection_id, connection_id
                            )
                        if include_saved:
                            selection_id = remote_client_selection_id(
                                connection_id=connection_id, source_id=source_id
                            )
                            self.assertIsNone(session.remote_client_selections.get(selection_id))
                    self.assertEqual(statement_executions(timer.snapshot()), 1)

    def test_saved_catalog_reads_intent_source_and_binding_heads_together(self):
        from types import SimpleNamespace

        from branespace.data_layer.common.transactions.connections.leased_handles import (
            LeaseConnection,
        )
        from branespace.kernel.domain.tools.remote.client_selections import (
            remote_client_selection_id,
        )
        from tests.support.agents.performance.budgets import statement_executions
        from tests.support.agents.performance.timer import StageTimer

        _, custom, _ = self.custom()
        connection = self.connection.connection_id
        for source in (self.source_id, custom["source_id"]):
            selector = SimpleNamespace(
                record=SimpleNamespace(
                    payload={
                        "authority_scope": {"remote_source_id": source},
                        "connection_id": connection,
                    }
                )
            )
            with (
                self.provider.phase_session(readonly=True) as owner,
                owner.admitted_read() as (session, _),
            ):
                expected = session.catalog_operations.saved_binding_guard(selector)
            with (
                self.subTest(source=source),
                self.provider.phase_session(readonly=True) as owner,
                owner.admitted_read() as (session, _),
            ):
                timer = StageTimer(capture_statement_callsites=True)
                timer.watch(
                    LeaseConnection._invoke_native, kind="statement", label="native_statement"
                )
                with timer:
                    self.assertIsNone(
                        session.catalog_operations.acquire_saved_binding_inputs(source, connection)
                    )
                    self.assertEqual(
                        session.catalog_operations.saved_binding_guard(selector), expected
                    )
                    identity = remote_client_selection_id(
                        source_id=source, connection_id=connection
                    )
                    self.assertIsNone(session.remote_client_selections.get(identity))
                    if source == custom["source_id"]:
                        self.assertEqual(
                            session.remote_sources.get(source).connection_id, connection
                        )
                self.assertEqual(statement_executions(timer.snapshot()), 1)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLSelectedOAuthCatalogTests(SelectedOAuthCatalogContract, unittest.TestCase):
    setUp = SelectionFixture.postgres_setup
    reopen = storage.PostgreSQLConversationStorageTests.reopen
