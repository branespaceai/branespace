"""Real OAuth code ceremony -> saved Profile -> model/MCP/model custody.

Vault, OAuth wire, model, outer Run and consent presenters are explicit fixture
seams. Resource HTTP, canonical authorization, grants and journals are real.
"""

import asyncio
import json
import shutil
import subprocess
import sys
import time
import unittest
from contextlib import ExitStack, closing, contextmanager, nullcontext
from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.plugins.artifacts import stage_plugin_runtime_artifacts
from branespace.app.services.agents.runs.sequential.preparation.session import diagnostics
from branespace.app.services.agents.tools.execution.local import (
    ToolInvocationOutcomeUnknown,
    ToolOAuthPreparationUnavailable,
)
from branespace.app.services.agents.tools.preparation.options import FunctionToolOptionsCatalog
from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.governance.authorizations.lifecycle import readiness
from branespace.app.services.governance.connections.catalog.bindings import (
    PreparedRemoteFunctionTool,
)
from branespace.app.services.governance.connections.catalog.sources import (
    CustomRemoteSourceCommands,
)
from branespace.app.services.governance.connections.execution.tools import _InvokeContext
from branespace.data_layer.common.authorization_journal.resource.resource_custody import (
    TOOL_CUSTODY_CLOSED_EVENT,
    TOOL_CUSTODY_CLOSURE_SCHEMA_ID,
    OAuthResourceUseUnavailable,
    tool_custody_closure_receipt,
)
from branespace.data_layer.common.transactions.connections.leased_handles import LeaseConnection
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.governance.authorizations.resource_use import (
    close_tool_credential_custody,
    inspect_tool_custody_closure,
    inspect_tool_recipient_rejection,
    require_no_active_resource_uses,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.governance.agent_run_policy import (
    AgentRunPolicy,
    AgentRunPolicySnapshot,
)
from branespace.kernel.ports.substrate.transactions import TransactionError, TransactionScopeError
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    value_digest,
)
from tests.integration.agents.function_tool_preparation.profiles import test_preparation as profiles
from tests.integration.agents.function_tools.execution import test_remote as execution
from tests.integration.agents.function_tools.profiles.test_tool_options import QUERY
from tests.integration.extensions.authorization.catalog import test_oauth_mcp as oauth
from tests.support.agents.performance.budgets import statement_executions
from tests.support.agents.performance.timer import StageTimer
from tests.support.connections.sqlite_contention import pending_commit
from tests.support.extensions.contract_sidecars import install_and_activate
from tests.support.extensions.mcp_gateway import fault_server, reply, stage_gateway, tool
from tests.support.plugins.catalog import conformance_plugin_directory

TOKEN = "oauth.mcp.private.fixture"


class OAuthRemoteToolExecutionTests(unittest.TestCase):
    def prepare(self, *, refresh_on_tool=False, prepare_execution=True, selected_storage=False):
        h = self.h = profiles.FunctionToolProfilePreparationTests.harness(
            self,
            model_policy=AgentRunPolicySnapshot(None, AgentRunPolicy())
            if selected_storage
            else None,
        )
        stage_gateway(h.directory, include_sources=True, include_catalog_caller=True)
        source = h.root / "core.connections"
        shutil.copytree(conformance_plugin_directory("core.connections"), source)
        path = source / "plugin.json"
        manifest = PluginManifest.from_mapping(json.loads(path.read_text()))
        staged = stage_plugin_runtime_artifacts(
            app_home=h.home,
            plugin_id=manifest.id,
            source_root=source,
            artifact_paths=manifest.runtime_artifacts,
        )
        install_and_activate(
            app_home=h.home,
            source_root=h.root,
            manifest_path=path,
            manifest=manifest,
            runtime_artifact_revision=staged.runtime_artifact_revision,
        )
        asyncio.run(h.mounted.stop())
        runtime = load_plugin_runtime_providers(home=h.home, plugin_source_roots=(h.root,))
        h.mounted = mount_plugin_runtime(
            home=h.home, source_roots=(h.root,), loading_result=runtime
        )
        asyncio.run(h.mounted.start())
        h.computer_reference = h.mounted.computer_resources.inspection_records(
            durable_quarantined_physical_resource_lock_ids=()
        )[0].descriptor.resource_reference
        base = self.base = oauth.OAuthMcpCatalogTests()
        self.addCleanup(base.doCleanups)
        base.home, base.roots, base.runtime, base.harness = h.home, (h.root,), runtime, h
        base.storage_provider = runtime._publication_metadata.storage_provider
        base.connection = base.new_connection()
        base.commands = CustomRemoteSourceCommands(
            storage_provider=runtime._publication_metadata.storage_provider,
            home=h.home,
            plugin_source_roots=(h.root,),
            mounted_runtime=h.mounted,
        )
        base.body = {
            "connection_id": base.connection.connection_id,
            "public_name": "OAuth tool fixture",
            "endpoint_setting_field": "endpoint",
            "authentication_class": "oauth_bearer",
            "idempotency_key": str(uuid4()),
            "command_origin": "local.cli",
        }
        handler = next(
            p.handler for p in runtime.provider_handlers if p.capability_name == "mcp.catalog.read"
        )
        base.gateway = handler.__wrapped__.__globals__
        base.http = base.gateway["http"]
        base.setup_catalog(
            expires_in=110 if refresh_on_tool else 3600, allow_refresh=refresh_on_tool
        )
        base.review = base.catalog._authority.inspect_saved(
            source_id=base.exchange_source.source_brane_id,
            connection_id=base.connection.connection_id,
        )
        token_wire = (
            base.network(({"access_token": TOKEN, "token_type": "Bearer", "expires_in": 180},))
            if refresh_on_tool
            else nullcontext()
        )
        with (
            token_wire,
            fault_server(base.http, lambda body, _: reply(body, {"tools": [tool("echo")]})),
        ):
            base.observation = base.discover()
        self.assertEqual(base.observation.status, "observed")
        options = FunctionToolOptionsCatalog(
            home=h.home,
            plugin_source_roots=(h.root,),
            mounted_runtime=h.mounted,
            remote_catalog=base.catalog,
        )
        self.addCleanup(options.close)
        snapshot = options.issue(
            **QUERY, remote_catalog_operation_ids=(base.observation.operation_id,)
        )
        bindings = options.resolve(
            **QUERY,
            tool_options_snapshot_id=snapshot.tool_options_snapshot_id,
            binding_ids=[p.binding_id for p in snapshot.options if p.source_class == "remote_mcp"],
        )
        selection = (
            h.mounted.computer_resources.resolve_current_selection_id_for_resource_reference(
                resource_reference=h.computer_reference,
                durable_quarantined_physical_resource_lock_ids=(),
            )
        )
        profiles.FunctionToolProfilePreparationTests.replace_profile(
            self,
            h,
            function_tool_bindings=bindings,
            computer_selection_id=selection,
        )
        base.arguments = lambda: (
            profiles.FunctionToolProfilePreparationTests.arguments(self, h)
            | {"remote_catalog": base.catalog}
        )
        if prepare_execution:
            self.f = execution.RemoteFunctionToolExecutionTests()
            self.addCleanup(self.f.doCleanups)
            self.f.setUp(base=base, remote_only=True, selected_storage=selected_storage)

    def test_pre_reservation_failure_reports_only_host_sites_without_credential_access(self):
        self.prepare()
        command = self.f.proposal(index=0)

        def unavailable(*_args):
            try:
                exec(compile("raise RuntimeError('private argument')", "/private/token.py", "exec"))
            except RuntimeError:
                raise ValueError(TOKEN) from None

        with (
            patch.object(self.f.executor, "_refresh_before_reservation", side_effect=unavailable),
            patch.object(self.base.vault, "read_secret") as read_secret,
            patch.object(self.f.journal, "reserve") as reserve,
            self.assertLogs(diagnostics._LOGGER, level="WARNING") as captured,
            self.assertRaises(ToolOAuthPreparationUnavailable) as failure,
        ):
            self.f.executor.invoke(**command)
        self.assertEqual(failure.exception.diagnostic_code, "authorization_required")
        read_secret.assert_not_called()
        reserve.assert_not_called()
        with self.h.run_storage.read("test_oauth_unreserved") as phase:
            self.assertEqual(phase.session.tool_invocations.list_for_run(self.h.run.id), ())
        self.assertEqual(len(self.h.store.list_moves_for_run(self.h.run.id)), 1)
        message = " ".join(captured.output)
        self.assertIn("stage=credential_preparation", message)
        self.assertIn("challenge=" + command["approval"].payload["challenge_id"], message)
        self.assertIn("governance.connections.execution.tools:", message)
        for private in (
            TOKEN,
            "private argument",
            "/private/token.py",
            "ValueError",
            "RuntimeError",
        ):
            self.assertNotIn(private, message)

    def test_each_execution_checkpoint_renews_its_selected_source_once(self):
        self.prepare()
        command = self.f.proposal(index=0)
        current = self.f.executor._require_current
        source = PreparedRemoteFunctionTool._require_admitted_run_current_with_observations
        checks, active, modes = [], [], []

        def checkpoint(context, *, settlement=False, bearer=False):
            active.append((len(checks), context._prepared))
            checks.append(0)
            modes.append(settlement)
            try:
                return current(context, settlement=settlement, bearer=bearer)
            finally:
                active.pop()

        def renew(prepared, observations, *, _storage_session=None, _transaction_scope=None):
            if active:
                index, expected = active[-1]
                self.assertIs(prepared, expected)
                checks[index] += 1
            return source(
                prepared,
                observations,
                _storage_session=_storage_session,
                _transaction_scope=_transaction_scope,
            )

        with (
            patch.object(self.f.executor, "_require_current", side_effect=checkpoint),
            patch.object(
                PreparedRemoteFunctionTool,
                "_require_admitted_run_current_with_observations",
                renew,
            ),
            fault_server(self.base.http, lambda body, _: reply(body, {"content": []})) as seen,
        ):
            result = self.f.executor.invoke(**command)
        self.assertEqual(result.observation.payload["settlement"], "succeeded")
        self.assertEqual(len(seen), 1)
        self.assertEqual(set(modes), {False, True})
        self.assertEqual(checks, [1] * len(checks))

    def test_expiry_after_bearer_currentness_withholds_token_and_preserves_unknown(self):
        self.prepare()
        command = self.f.proposal(index=0)
        current = self.f.executor._require_current
        expired = []

        def expire_after_checkpoint(context, *, settlement=False, bearer=False):
            result = current(context, settlement=settlement, bearer=bearer)
            if context._acknowledged and context._bearer is None:
                context._cutoff = 0
                expired.append(True)
            return result

        with (
            patch.object(self.f.executor, "_require_current", side_effect=expire_after_checkpoint),
            patch.object(self.base.vault, "read_secret") as secret,
            fault_server(self.base.http, lambda body, _: reply(body, {"content": []})) as seen,
            self.assertLogs(diagnostics._LOGGER, level="WARNING") as captured,
            self.assertRaises(ToolInvocationOutcomeUnknown),
        ):
            self.f.executor.invoke(**command)
        self.assertEqual(expired, [True])
        secret.assert_not_called()
        self.assertEqual(seen, [])
        self.f.assert_unknown_prefix(command)
        message = " ".join(captured.output)
        self.assertIn("tool_phase=provider_call", message)
        self.assertIn("provider_returned=false", message)
        self.assertIn("governance.connections.execution.credentials:", message)
        self.assertNotIn(TOKEN, message)

    def test_revocation_before_bearer_release_remains_a_fresh_checkpoint(self):
        self.prepare()
        command = self.f.proposal(index=0)
        current = self.f.executor._require_current
        revoked = []

        def revoke_before_checkpoint(context, *, settlement=False, bearer=False):
            if context._acknowledged and not revoked:
                self.f.revoke(authority=self.f.leaves[0])
                revoked.append(True)
            return current(context, settlement=settlement, bearer=bearer)

        with (
            patch.object(self.f.executor, "_require_current", side_effect=revoke_before_checkpoint),
            patch.object(self.base.vault, "read_secret") as secret,
            fault_server(self.base.http, lambda body, _: reply(body, {"content": []})) as seen,
            self.assertRaises(ToolInvocationOutcomeUnknown),
        ):
            self.f.executor.invoke(**command)
        self.assertEqual(revoked, [True])
        secret.assert_not_called()
        self.assertEqual(seen, [])
        self.f.assert_unknown_prefix(command)

    def test_revocation_during_vault_read_withholds_bearer_from_transport(self):
        self.prepare(selected_storage=True)
        command = self.f.proposal(index=0)
        read = self.base.vault.read_secret
        reads = []

        def revoke_after_read(reference):
            self.assertIsNone(self.h.run_storage._phase)
            self.assertEqual(self.h.run_storage.provider.connection_owner.state().active, 0)
            value = read(reference)
            self.f.revoke(authority=self.f.leaves[0])
            reads.append(True)
            return value

        with (
            patch.object(self.base.vault, "read_secret", revoke_after_read),
            fault_server(self.base.http, lambda body, _: reply(body, {"content": []})) as seen,
            self.assertRaises(ToolInvocationOutcomeUnknown),
        ):
            self.f.executor.invoke(**command)
        self.assertEqual(reads, [True])
        self.assertEqual(seen, [])
        self.f.assert_unknown_prefix(command)

    def test_foreign_revocation_during_vault_read_withholds_bearer_from_transport(self):
        self.prepare(selected_storage=True)
        command = self.f.proposal(index=0)
        read, revoked = self.base.vault.read_secret, []
        provider = self.h.run_storage.provider
        leaf = self.f.leaves[0]
        fields = dict(
            caller_plugin_id=execution.model_fixture.AGENT_PLUGIN,
            capability_name="mcp.tool.invoke",
            risk_class=execution.RiskClass.CRITICAL.value,
            authority_scope_schema_id=leaf.schema_id,
            authority_scope_digest=leaf.digest,
            actor_id="local.node.operator",
        )
        script = """import json,sys
from pathlib import Path
from tests.support.substrate.home import sqlite_storage_provider
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
home,fields=json.loads(sys.stdin.read())
with sqlite_storage_provider(Path(home)).session() as writer:
 result=ScopedPermissionGrantService(grants=writer.scoped_permissions,
  events=writer.events,transactions=writer).revoke(**fields)
 assert result.grant_found and not result.already_revoked
"""

        def revoke_after_read(reference):
            self.assertIsNone(self.h.run_storage._phase)
            self.assertEqual(provider.connection_owner.state().active, 0)
            value = read(reference)
            generation = provider.local_changes.prompt_generation
            subprocess.run(
                [sys.executable, "-c", script],
                input=json.dumps([str(self.h.home), fields]),
                text=True,
                check=True,
                capture_output=True,
                timeout=10,
            )
            self.assertEqual(provider.local_changes.prompt_generation, generation)
            revoked.append(True)
            return value

        with (
            patch.object(self.base.vault, "read_secret", revoke_after_read),
            fault_server(self.base.http, lambda body, _: reply(body, {"content": []})) as seen,
            self.assertRaises(ToolInvocationOutcomeUnknown),
        ):
            self.f.executor.invoke(**command)
        self.assertEqual(revoked, [True])
        self.assertEqual(seen, [])
        self.f.assert_unknown_prefix(command)

    def test_supplied_run_boundary_keeps_independent_credential_authority(self):
        self.prepare(selected_storage=True)
        command = self.f.proposal(index=0)
        timer = StageTimer(capture_statement_callsites=True)
        timer.watch(
            _InvokeContext.require_oauth_access_token,
            kind="stage",
            label="oauth_credential_request",
        )
        timer.watch(LeaseConnection._invoke_native, kind="statement", label="native_statement")
        timer.watch(self.f.journal._revalidate, kind="count", label="bearer_authority")
        with (
            fault_server(self.base.http, lambda body, _: reply(body, {"content": []})) as seen,
            timer,
        ):
            result = self.f.executor.invoke(**command)
        snapshot = timer.snapshot()
        calls = sum(
            row["calls"]
            for row in snapshot["calls"]
            if row["stage"] == "oauth_credential_request" and row["boundary"] == "bearer_authority"
        )
        self.credential_statement_count = statement_executions(
            snapshot, stage="oauth_credential_request"
        )
        self.assertEqual(calls, 5, f"credential SQL executions: {self.credential_statement_count}")
        self.assertGreater(self.credential_statement_count, 0)
        self.assertEqual(result.observation.payload["settlement"], "succeeded")
        self.assertEqual(len(seen), 1)

    def test_supplied_vault_reader_keeps_independent_before_read_authority(self):
        from branespace.app.services.governance.authorizations.custody.credentials import (
            OAuthCredentialVault,
        )

        self.prepare(selected_storage=True)
        command = self.f.proposal(index=0)
        original, before = OAuthCredentialVault.read_candidate, []

        def supplied(vault, **fields):
            before.append(fields.get("require_before_read"))
            self.assertIsNone(before[-1])
            return original(vault, **fields)

        with (
            patch.object(OAuthCredentialVault, "read_candidate", supplied),
            fault_server(self.base.http, lambda body, _: reply(body, {"content": []})) as seen,
        ):
            result = self.f.executor.invoke(**command)
        self.assertEqual(before, [None])
        self.assertEqual(len(seen), 1)
        self.assertEqual(result.observation.payload["settlement"], "succeeded")

    def test_oauth_preparation_releases_its_reader_before_rechecking_runtime_frontier(self):
        self.prepare()
        command = self.f.proposal(index=0)
        # Only the competing frontier read has a shortened timeout. The writer
        # keeps its normal bound, so the old second-reader cycle fails first.
        reader = self.h.mounted._published_currentness.reader
        borrow = reader._borrow

        @contextmanager
        def bounded_frontier(path, *, confirmation=True):
            with borrow(path, confirmation=confirmation) as connection:
                connection.execute("PRAGMA busy_timeout = 250")
                yield connection

        source_join = readiness.inspect_oauth_discovery_source
        resolve = self.base.catalog._authority._oauth
        contended = []

        with ExitStack() as writers:
            writers.enter_context(patch.object(reader, "_borrow", bounded_frontier))

            def join(**fields):
                if not contended:
                    storage = fields["storage_session"]
                    storage.require_coherent_read()
                    database = storage.transactions._connection
                    self.assertTrue(database.in_transaction)
                    writers.enter_context(pending_commit(self.h.home, held_database=database))
                    contended.append(True)
                return source_join(**fields)

            def resolve_with_pending_commit(*args, **fields):
                with patch.object(readiness, "inspect_oauth_discovery_source", side_effect=join):
                    return resolve(*args, **fields)

            with (
                patch.object(
                    self.base.catalog._authority, "_oauth", side_effect=resolve_with_pending_commit
                ),
                fault_server(
                    self.base.http,
                    lambda body, _: reply(body, {"content": [{"type": "text", "text": "done"}]}),
                ) as seen,
            ):
                result = self.f.executor.invoke(**command)
        self.assertEqual(contended, [True])
        self.assertEqual(len(seen), 1)
        self.assertEqual(result.observation.payload["settlement"], "succeeded")
        self.assertIsNotNone(self.f.invocation().dispatch)
        self.assertIsNotNone(self.f.invocation().settlement)

    def test_actual_worker_callbacks_admit_oauth_and_return_only_guarded_tool_output(self):
        from tests.integration.agents.function_tool_approval.worker import (
            test_remote_worker as worker_fixture,
        )
        from tests.integration.agents.function_tools.execution import (
            test_model_moves as model_fixture,
        )

        with patch.object(model_fixture, "WORKER_SOURCE", worker_fixture.WORKER_SOURCE):
            self.prepare(prepare_execution=False)
        worker = worker_fixture.RemoteFunctionToolWorkerTests()
        self.addCleanup(worker.doCleanups)
        worker.setUp(resource_base=self.base)

        def behavior(body, headers):
            self.assertEqual(headers["Authorization"], "Bearer " + TOKEN)
            return reply(body, {"content": [{"type": "text", "text": "OAuth worker result"}]})

        result, receipt, seen = worker.execute(behavior=behavior)
        self.assertIsNotNone(receipt)
        self.assertEqual(len(seen), 1)
        self.assertNotIn(TOKEN, repr(result))
        self.assertNotIn(TOKEN, repr(worker.h.requests()))
        self.assertEqual(
            worker.h.requests()[-1]["tool_exchange"][-1]["text_content"], "OAuth worker result"
        )

    def test_nested_decimal_result_reaches_worker_model_once_and_releases_oauth_use(self):
        from tests.integration.agents.function_tool_approval.worker import (
            test_remote_worker as worker_fixture,
        )
        from tests.integration.agents.function_tools.execution import (
            test_model_moves as model_fixture,
        )

        with patch.object(model_fixture, "WORKER_SOURCE", worker_fixture.WORKER_SOURCE):
            self.prepare(prepare_execution=False)
        worker = worker_fixture.RemoteFunctionToolWorkerTests()
        self.addCleanup(worker.doCleanups)
        worker.setUp(resource_base=self.base)
        structured = (
            '{"results":[{"title":"Decimal fixture","similarity":0.875,'
            '"metrics":{"precise":1.234567890123456789,"scaled":1.2500,'
            '"zero":-0.0,"small":1e-7,"count":2,"enabled":true}}]}'
        )
        expected_text = "Decimal fixture evidence\n\nMCP structured content (JSON):\n" + structured
        self.base.check_use()

        def behavior(body, headers):
            self.assertEqual(headers["Authorization"], "Bearer " + TOKEN)
            self.assertEqual(body["method"], "tools/call")
            self.assertEqual(body["params"]["name"], "echo")
            with self.assertRaises(OAuthResourceUseUnavailable):
                self.base.check_use()
            # Exact JSON bytes preserve decimal lexemes that a float round-trip loses.
            wire = (
                '{"jsonrpc":"2.0","id":'
                + json.dumps(body["id"])
                + ',"result":{"content":[{"type":"text","text":"Decimal fixture evidence"}],'
                '"structuredContent":' + structured + "}}"
            ).encode("utf-8")
            return 200, "application/json", wire, []

        result, receipt, seen = worker.execute(behavior=behavior)
        self.assertEqual(result.text_outputs, (worker_fixture.FINAL["assistant_text"],))
        self.assertEqual(receipt.state, "approved")
        self.assertEqual(len(seen), 1, "a settled tool result must not dispatch again")
        requests = worker.h.requests()
        self.assertEqual(len(requests), 2)
        output = requests[-1]["tool_exchange"][-1]
        self.assertEqual(output["kind"], "success")
        self.assertEqual(output["settlement"], "succeeded")
        self.assertEqual(output["content_class"], "text")
        self.assertEqual(output["text_content"], expected_text)
        self.assertNotIn("canonical_json_content", output)
        moves = worker.h.store.list_moves_for_run(worker.h.run.id)
        self.assertEqual(len(moves), 3)
        self.assertTrue(all(move.state is MoveState.COMPLETED for move in moves))
        with worker.h.run_storage.read("test_oauth_settled") as phase:
            invocations = phase.session.tool_invocations.list_for_run(worker.h.run.id)
        self.assertEqual(len(invocations), 1)
        invocation = invocations[0]
        self.assertIsNotNone(invocation.dispatch)
        self.assertIsNotNone(invocation.settlement)
        self.assertEqual(invocation.settlement["settlement"], "succeeded")
        self.assertIsNotNone(invocation.settlement["response_admission_digest"])
        self.base.check_use()
        self.base.check_use(recipient=True)
        self.assertNotIn(TOKEN, repr(requests))
        self.assertNotIn("Decimal fixture evidence", repr(worker.envelope.frames))
        self.assertNotIn("1.234567890123456789", repr(worker.envelope.frames))
        durable = repr(worker.h.events.list_events())
        self.assertNotIn(TOKEN, durable)
        self.assertNotIn("Decimal fixture evidence", durable)
        self.assertNotIn(structured, durable)
        worker.worker.close()
        self.assertIsNotNone(worker.worker.clean_termination_evidence)

    def test_oauth_tool_releases_exact_access_token_and_only_admitted_result_reaches_model(self):
        self.prepare()
        observed = self.base.catalog._observations[self.base.observation.operation_id]
        saved_snapshot = observed.requirement.saved_selection.payload[
            "remote_client_options_snapshot_id"
        ]
        self.assertNotEqual(
            observed.requirement.selection.remote_client_options_snapshot_id, saved_snapshot
        )
        self.assertTrue(
            all(
                binding.payload["remote_client_options_snapshot_id"] == saved_snapshot
                for binding in self.h.preset.document.function_tool_bindings.bindings
            )
        )
        command = self.f.proposal(index=0)
        read = self.base.vault.read_secret
        releases = []

        def checked_read(reference):
            self.assertIsNone(self.h.run_storage._phase)
            self.assertEqual(self.h.run_storage.provider.connection_owner.state().active, 0)
            current = self.f.invocation()
            self.assertIsNotNone(current.dispatch)
            self.assertIsNone(current.settlement)
            self.assertEqual(current.reservation.payload["oauth_fences"]["credential_revision"], 1)
            releases.append(reference)
            return read(reference)

        def behavior(body, headers):
            self.assertEqual(headers["Authorization"], "Bearer " + TOKEN)
            self.assertEqual(body["method"], "tools/call")
            self.assertEqual(body["params"]["name"], "echo")
            with self.assertRaises(OAuthResourceUseUnavailable):
                self.base.check_use()
            return reply(body, {"content": [{"type": "text", "text": "private OAuth result"}]})

        with (
            patch.object(self.base.vault, "read_secret", checked_read),
            fault_server(self.base.http, behavior) as seen,
        ):
            result = self.f.executor.invoke(**command)
        self.assertEqual(len(seen), 1)
        self.assertEqual(len(releases), 1)
        self.assertEqual(result.observation.payload["settlement"], "succeeded")
        self.assertIsNotNone(self.f.invocation().settlement["response_admission_digest"])
        self.base.check_use()
        self.h.set_response(
            {
                "schema_version": 1,
                "response_kind": "assistant",
                "assistant_text": "Done",
                "stop_reason": "complete",
            }
        )
        self.h.invoke()
        self.assertEqual(
            self.h.requests()[-1]["tool_exchange"][-1]["text_content"], "private OAuth result"
        )
        self.assertNotIn(TOKEN, repr(self.h.requests()))
        durable = repr(self.h.events.list_events())
        self.assertNotIn(TOKEN, durable)
        self.assertNotIn("private OAuth result", durable)

    def test_reflection_records_rejection_keeps_unknown_dispatch_and_blocks_generation(self):
        self.prepare()
        command = self.f.proposal(index=0)
        with (
            fault_server(
                self.base.http,
                lambda body, _: reply(body, {"content": [{"type": "text", "text": TOKEN}]}),
            ) as seen,
            self.assertRaisesRegex(ToolInvocationOutcomeUnknown, "credential_reflection_blocked"),
        ):
            self.f.executor.invoke(**command)
        self.assertEqual(len(seen), 1)
        self.f.assert_unknown_prefix(command)
        current = self.f.invocation()
        receipt = inspect_tool_recipient_rejection(
            self.h.connection, self.h.transactions, current.reservation.payload["invocation_id"]
        )
        self.assertEqual(
            receipt["receipt_record"]["diagnostic_code"], "credential_reflection_blocked"
        )
        for recipient in (False, True):
            with self.assertRaises(OAuthResourceUseUnavailable):
                self.base.check_use(recipient=recipient)
        self.assertEqual(len(self.h.requests()), 1)

    def test_approved_tool_refreshes_before_its_dispatch_and_preserves_saved_profile_authority(
        self,
    ):
        self.prepare(refresh_on_tool=True, prepare_execution=False)
        previous = self.base.inspect()
        metadata = next(
            value.payload["candidate_metadata"]
            for value in previous.validations
            if value.digest == previous.pointer["validation_fact_digest"]
        )
        real_time_ns = time.time_ns
        offset_ns = metadata["expires_at_epoch_ms"] * 1_000_000 - 90_000_000_000 - real_time_ns()
        self.assertGreater(offset_ns, 0, "fixture setup exhausted its clock-advance window")

        def now_ns():
            return real_time_ns() + offset_ns

        def now_utc(_timezone=UTC):
            return datetime.fromtimestamp(now_ns() / 1_000_000_000, _timezone)

        journal_type = execution.FunctionToolInvocationJournal

        def journal(**fields):
            return journal_type(**(fields | {"utc_now": lambda: now_utc().replace(microsecond=0)}))

        def behavior(body, headers):
            self.assertEqual(headers["Authorization"], "Bearer tool.rotated.access.fixture")
            return reply(body, {"content": [{"type": "text", "text": "refreshed tool result"}]})

        with (
            # Start the Run and its approval with 90 seconds of token life left.
            # Both wall-clock APIs and the journal agree; real monotonic time
            # still bounds network work. No setup latency must trigger refresh.
            patch.object(time, "time_ns", side_effect=now_ns),
            patch.object(time, "time", side_effect=lambda: now_ns() / 1_000_000_000),
            patch.object(execution, "datetime", wraps=datetime) as execution_datetime,
            patch.object(execution, "FunctionToolInvocationJournal", side_effect=journal),
            self.base.network(
                (
                    {
                        "access_token": "tool.rotated.access.fixture",
                        "token_type": "Bearer",
                        "expires_in": 3600,
                    },
                )
            ),
            fault_server(self.base.http, behavior) as requests,
        ):
            execution_datetime.now.side_effect = now_utc
            self.f = execution.RemoteFunctionToolExecutionTests()
            self.addCleanup(self.f.doCleanups)
            self.f.setUp(base=self.base, remote_only=True)
            command = self.f.proposal(index=0)
            result = self.f.executor.invoke(**command)
        self.assertEqual(result.observation.payload["settlement"], "succeeded")
        invocation = self.f.invocation()
        self.assertIsNotNone(invocation.dispatch)
        self.assertEqual(invocation.reservation.payload["oauth_fences"]["credential_revision"], 3)
        self.assertEqual(len(requests), 1)
        self.assertEqual(len(self.base.sockets), 1)
        current = self.base.inspect()
        self.assertEqual(current.binding, previous.binding)
        self.assertEqual(
            current.pointer["bundle_revision"], previous.pointer["bundle_revision"] + 1
        )
        self.assertEqual(current.lifecycle.state, "ready")
        self.assertNotIn(TOKEN, repr(self.h.events.list_events()))

    def test_tool_custody_closure_requires_exact_proof_and_unique_canonical_lineage(self):
        self.prepare()
        command = self.f.proposal(index=0)
        active = True
        proofs = []

        def require_ended(current):
            if active:
                raise OAuthResourceUseUnavailable
            self.assertEqual(current, self.f.invocation())
            proofs.append(current.dispatch_event_id)

        def close(scope, current, *, connection=None, transactions=None, **overrides):
            return close_tool_credential_custody(
                self.h.connection if connection is None else connection,
                self.h.transactions if transactions is None else transactions,
                **(
                    {
                        "scope": scope,
                        "expected": current,
                        "closure_method": "provider_call_ended",
                        "require_evidence": require_ended,
                    }
                    | overrides
                ),
            )

        active_reads = []
        read_response = self.base.gateway["wire"].read_response

        def read_while_active(*args):
            active_reads.append(True)
            current = self.f.invocation()
            with (
                self.assertRaises(OAuthResourceUseUnavailable),
                self.h.transactions.transaction() as scope,
            ):
                close(scope, current)
            return read_response(*args)

        with (
            fault_server(
                self.base.http, lambda body, _: (200, "application/json", b'{"jsonrpc":', [])
            ),
            patch.object(self.base.gateway["wire"], "read_response", side_effect=read_while_active),
            # Exercise the manual writer with real cleanup, before automatic recording.
            patch.object(
                self.f.executor,
                "_finish_credential_custody",
                side_effect=lambda context: context._close(),
            ),
            self.assertRaises(ToolInvocationOutcomeUnknown),
        ):
            self.f.executor.invoke(**command)
        self.assertEqual(active_reads, [True])
        active = False
        current = self.f.invocation()
        invocation_id = current.reservation.payload["invocation_id"]
        with self.assertRaises(OAuthResourceUseUnavailable):
            self.base.check_use()
        with self.assertRaises(TransactionScopeError):
            close(None, current)
        for evidence in (False, lambda _: True):
            with (
                self.assertRaises(OAuthResourceUseUnavailable),
                self.h.transactions.transaction() as scope,
            ):
                close(scope, current, require_evidence=evidence)
        with closing(connect_existing_database(database_path(self.h.home))) as isolated:
            transactions = SQLiteUnitOfWork(isolated)
            with self.assertRaises(TransactionError), transactions.transaction() as scope:
                close(
                    scope,
                    current,
                    connection=isolated,
                    transactions=transactions,
                    require_evidence=lambda _: isolated.rollback(),
                )
        self.assertEqual(
            self.h.events.list_events_by_type(event_types=(TOOL_CUSTODY_CLOSED_EVENT,)), ()
        )
        with (
            self.assertRaises(OAuthResourceUseUnavailable),
            self.h.transactions.transaction() as scope,
        ):
            close(scope, replace(current, dispatch=None))
        for changed in (replace(current, dispatch=None), replace(current, settlement={})):
            with self.assertRaisesRegex(ValueError, "oauth_tool_custody_closure_invalid"):
                tool_custody_closure_receipt(changed, closure_method="provider_call_ended")

        payload = tool_custody_closure_receipt(current, closure_method="provider_call_ended")
        wrong_digest = "sha256:" + "a" * 64
        variants = [
            (payload, "foreign.source", "local.node.operator"),
            (payload, "kernel.agent_tools", "foreign.actor"),
        ]
        for value in (True, 1.0):
            variants.append(
                (
                    dict(payload) | {"schema_version": value},
                    "kernel.agent_tools",
                    "local.node.operator",
                )
            )
            for field in ("schema_version", "credential_revision"):
                forged = dict(payload) | {
                    "receipt_record": dict(payload["receipt_record"]) | {field: value}
                }
                variants.append((forged, "kernel.agent_tools", "local.node.operator"))
        for field, value in (
            ("authorization_binding_digest", wrong_digest),
            ("credential_revision", 999),
            ("credential_use_fence_digest", wrong_digest),
            ("dispatch_fence_digest", wrong_digest),
            ("invocation_id", str(uuid4())),
            ("closure_method", "elapsed_timeout"),
        ):
            record = dict(payload["receipt_record"]) | {field: value}
            forged = dict(payload) | {
                "receipt_record": record,
                "receipt_digest": value_digest(TOOL_CUSTODY_CLOSURE_SCHEMA_ID, record),
            }
            variants.append((forged, "kernel.agent_tools", "local.node.operator"))
        for forged, source, actor in variants:
            with (
                self.subTest(source=source, actor=actor, receipt=forged["receipt_digest"]),
                self.assertRaisesRegex(RuntimeError, "rollback fixture"),
                self.h.transactions.transaction(),
            ):
                # Inject historical corruption past the current append guard,
                # then restore it before exercising actual canonical readers.
                with patch(
                    "branespace.data_layer.sqlite.substrate.events.store.project_resource_event"
                ):
                    SQLiteEventStore(self.h.connection).append(
                        event_type=TOOL_CUSTODY_CLOSED_EVENT,
                        source=source,
                        actor_id=actor,
                        payload=forged,
                    )
                with self.assertRaises(OAuthResourceUseUnavailable):
                    inspect_tool_custody_closure(
                        self.h.connection, self.h.transactions, invocation_id
                    )
                with self.assertRaises(OAuthResourceUseUnavailable):
                    require_no_active_resource_uses(
                        self.h.connection,
                        self.h.transactions,
                        self.base.authorization.pointer["binding_digest"],
                    )
                raise RuntimeError("rollback fixture")

        with self.h.transactions.transaction() as scope:
            self.assertEqual(close(scope, current), payload)
        with self.h.transactions.transaction() as scope:
            self.assertEqual(close(scope, current), payload)
        self.assertEqual(proofs, [current.dispatch_event_id] * 2)
        self.assertEqual(
            len(self.h.events.list_events_by_type(event_types=(TOOL_CUSTODY_CLOSED_EVENT,))), 1
        )
        self.base.check_use()
        self.base.check_use(recipient=True)
        self.f.assert_unknown_prefix(command)
        self.assertEqual(self.f.invocation(), current)
        with (
            self.assertRaisesRegex(RuntimeError, "rollback fixture"),
            self.h.transactions.transaction(),
        ):
            with patch(
                "branespace.data_layer.sqlite.substrate.events.store.project_resource_event"
            ):
                SQLiteEventStore(self.h.connection).append(
                    event_type=TOOL_CUSTODY_CLOSED_EVENT,
                    source="kernel.agent_tools",
                    actor_id="local.node.operator",
                    payload=payload,
                )
            with self.assertRaises(OAuthResourceUseUnavailable):
                require_no_active_resource_uses(
                    self.h.connection,
                    self.h.transactions,
                    self.base.authorization.pointer["binding_digest"],
                )
            raise RuntimeError("rollback fixture")
        self.base.check_use()

    def test_tool_custody_closure_does_not_release_a_reflected_recipient(self):
        self.prepare()
        command = self.f.proposal(index=0)
        with (
            fault_server(
                self.base.http,
                lambda body, _: reply(body, {"content": [{"type": "text", "text": TOKEN}]}),
            ),
            self.assertRaises(ToolInvocationOutcomeUnknown),
        ):
            self.f.executor.invoke(**command)
        current = self.f.invocation()

        def reconciled(actual):
            self.assertEqual(actual, current)

        with self.h.transactions.transaction() as scope:
            close_tool_credential_custody(
                self.h.connection,
                self.h.transactions,
                scope=scope,
                expected=current,
                closure_method="owner_reconciled",
                require_evidence=reconciled,
            )
        for recipient in (False, True):
            with self.assertRaises(OAuthResourceUseUnavailable):
                self.base.check_use(recipient=recipient)
        require_no_active_resource_uses(
            self.h.connection,
            self.h.transactions,
            self.base.authorization.pointer["binding_digest"],
            replacement=True,
        )
        self.f.assert_unknown_prefix(command)
        self.assertEqual(self.f.invocation(), current)
