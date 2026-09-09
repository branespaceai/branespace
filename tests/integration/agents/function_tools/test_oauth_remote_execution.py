"""Real OAuth code ceremony -> saved Profile -> model/MCP/model custody.

Vault, OAuth wire, model, outer Run and consent presenters are explicit fixture
seams. Resource HTTP, canonical authorization, grants and journals are real.
"""

import asyncio
import json
import shutil
import unittest
from contextlib import nullcontext
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.plugin_runtime_artifacts import stage_plugin_runtime_artifacts
from branespace.app.services.agent_tools.function_tool_local_execution import (
    ToolInvocationOutcomeUnknown,
)
from branespace.app.services.agent_tools.function_tool_options import FunctionToolOptionsCatalog
from branespace.app.services.authorizations import refresh_attempt
from branespace.app.services.authorizations.credential_custody import OAuthCredentialVault
from branespace.app.services.connections.remote_sources import CustomRemoteSourceCommands
from branespace.app.services.plugin_runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.data_layer.sqlite.authorizations.resource_use import (
    OAuthResourceUseUnavailable,
    inspect_tool_recipient_rejection,
)
from branespace.kernel.domain.extensions.plugins import PluginManifest
from tests.integration.agents.function_tool_preparation import test_profile_preparation as profiles
from tests.integration.agents.function_tools import test_remote_execution as execution
from tests.integration.agents.function_tools.test_tool_options import QUERY
from tests.integration.extensions.authorization import test_oauth_mcp as oauth
from tests.support.extensions.contract_sidecars import install_and_activate
from tests.support.extensions.mcp_gateway import fault_server, reply, stage_gateway, tool
from tools.repository_paths import REPOSITORY_ROOT

TOKEN = "oauth.mcp.private.fixture"


class OAuthRemoteToolExecutionTests(unittest.TestCase):
    def prepare(self, *, refresh_on_tool=False, prepare_execution=True):
        h = self.h = profiles.FunctionToolProfilePreparationTests.harness(self)
        stage_gateway(h.directory, include_sources=True, include_catalog_caller=True)
        source = h.root / "core.connections"
        shutil.copytree(REPOSITORY_ROOT / "plugins" / "core.connections", source)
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
        base.connection = base.new_connection()
        base.commands = CustomRemoteSourceCommands(
            home=h.home, plugin_source_roots=(h.root,), mounted_runtime=h.mounted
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
        token_wire = (
            base.network(({"access_token": TOKEN, "token_type": "Bearer", "expires_in": 120},))
            if refresh_on_tool
            else nullcontext()
        )
        with (
            token_wire,
            patch.object(
                refresh_attempt,
                "OAuthCredentialVault",
                side_effect=lambda: OAuthCredentialVault(base.vault),
            ),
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
            self.f.setUp(base=base, remote_only=True)

    def test_actual_worker_callbacks_admit_oauth_and_return_only_guarded_tool_output(self):
        from tests.integration.agents.function_tool_approval import (
            test_remote_worker as worker_fixture,
        )
        from tests.integration.agents.function_tools import test_model_moves as model_fixture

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

    def test_oauth_tool_releases_exact_access_token_and_only_admitted_result_reaches_model(self):
        self.prepare()
        command = self.f.proposal(index=0)
        read = self.base.vault.read_secret
        releases = []

        def checked_read(reference):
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
        self.prepare(refresh_on_tool=True)
        command = self.f.proposal(index=0)
        previous = self.base.inspect()

        def behavior(body, headers):
            self.assertEqual(headers["Authorization"], "Bearer tool.rotated.access.fixture")
            return reply(body, {"content": [{"type": "text", "text": "refreshed tool result"}]})

        with (
            self.base.network(
                (
                    {
                        "access_token": "tool.rotated.access.fixture",
                        "token_type": "Bearer",
                        "expires_in": 3600,
                    },
                )
            ),
            patch.object(
                refresh_attempt,
                "OAuthCredentialVault",
                side_effect=lambda *_: OAuthCredentialVault(self.base.vault),
            ),
            fault_server(self.base.http, behavior) as requests,
        ):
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
