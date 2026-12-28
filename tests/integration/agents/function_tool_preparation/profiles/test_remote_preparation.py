"""Saved remote tools join actual gateway custody and retained Profile roles."""

from __future__ import annotations

import asyncio
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.tools.authority.leaf import (
    prepared_function_tool_leaves,
)
from branespace.app.services.agents.tools.preparation.options import FunctionToolOptionsCatalog
from branespace.app.services.agents.tools.preparation.profile import (
    FunctionToolProfileUnavailable,
    prepare_function_tool_profile,
)
from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.governance.connections import create_connection, disable_connection
from branespace.app.services.governance.connections.catalog.authority import (
    RemoteCatalogAuthority,
)
from branespace.app.services.governance.connections.catalog.bindings import (
    PreparedRemoteFunctionTool,
    RemoteFunctionToolUnavailable,
    prepare_remote_function_tools,
)
from branespace.app.services.governance.connections.catalog.discovery import (
    RemoteCatalogDiscovery,
    RemoteCatalogDiscoveryConflict,
    RemoteCatalogDiscoveryUnavailable,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
)
from branespace.kernel.domain.substrate.secrets import SecretRef, SecretValue
from branespace.kernel.domain.tools.agent.authority.scopes import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
)
from tests.integration.agents.function_tool_preparation.profiles import test_preparation as fixture
from tests.integration.agents.function_tools.profiles.test_saved_presets import ORIGIN
from tests.integration.agents.function_tools.profiles.test_tool_options import QUERY
from tests.integration.extensions.mcp_gateway.commands import (
    test_recipient_review as recipient_fixture,
)
from tests.support.extensions.mcp_gateway import (
    catalog_grant_command,
    fault_server,
    reply,
    save_client_selection,
    stage_gateway,
    tool,
)
from tests.support.secrets.recording_vault import RecordingReadWriteVault

STATIC_TOKEN = "synthetic-approved-tool-credential"
STATIC_REFERENCE = "env:SYNTHETIC_MCP_NEVER_READ"


class RemoteFunctionToolPreparationTests(unittest.TestCase):
    def setUp(
        self,
        *,
        remote_only=False,
        static_bearer=False,
        with_memory=False,
        tool_names=("first", "second"),
        model_policy=None,
    ):
        self.harness = harness = fixture.FunctionToolProfilePreparationTests.harness(
            self, model_policy=model_policy
        )
        memory_selection = {}
        if with_memory:
            from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
                SequentialAgentRunMemoryMode,
            )
            from tests.integration.agents.function_tool_preparation.coordinators import test_memory

            self.memory_log = test_memory.install_memory(harness)
            memory_selection = dict(
                memory_mode=SequentialAgentRunMemoryMode.BOUND,
                memory_plugin_id=test_memory.memory.PROVIDER_ONE_PLUGIN_ID,
                memory_recall_provider_id=test_memory.memory._provider_id(1, "recall"),
                memory_observe_provider_id=test_memory.memory._provider_id(1, "observe"),
                memory_scope_id="fixture.memory.scope.v1",
            )
        stage_gateway(harness.directory, include_sources=True, include_catalog_caller=True)
        asyncio.run(harness.mounted.stop())
        runtime = load_plugin_runtime_providers(
            home=harness.home, plugin_source_roots=(harness.root,)
        )
        harness.mounted = mount_plugin_runtime(
            home=harness.home, source_roots=(harness.root,), loading_result=runtime
        )
        harness.computer_reference = harness.mounted.computer_resources.inspection_records(
            durable_quarantined_physical_resource_lock_ids=()
        )[0].descriptor.resource_reference
        self.presenters = None
        if static_bearer:
            self.generation = str(uuid4())
            self.presenters = InMemoryWebShellPresenterRegistry(
                host_generation_id=self.generation,
                shell_origin=recipient_fixture.ORIGIN,
                actor_id="local.node.operator",
                authority_scope="app_home:" + str(harness.home),
            )
            self.addCleanup(self.presenters.close)
            self.session = self.presenters.redeem(
                bootstrap=WebShellPresenterBootstrap(self.presenters.handoff_code),
                shell_origin=recipient_fixture.ORIGIN,
                actor_id="local.node.operator",
                authority_scope="app_home:" + str(harness.home),
                host_generation_id=self.generation,
            )
        self.authority = RemoteCatalogAuthority(
            storage_provider=runtime._publication_metadata.storage_provider,
            home=harness.home,
            plugin_source_roots=(harness.root,),
            mounted_runtime=harness.mounted,
            presenter_registry=self.presenters,
        )
        self.addCleanup(self.authority.close)
        self.vault = RecordingReadWriteVault() if static_bearer else None
        if self.vault is not None:
            self.vault.store_secret(SecretRef.parse(STATIC_REFERENCE), SecretValue(STATIC_TOKEN))
        self.catalog = RemoteCatalogDiscovery(authority=self.authority, vault=self.vault)
        self.addCleanup(self.catalog.close)
        handler = next(
            item.handler
            for item in runtime.provider_handlers
            if item.capability_name == "mcp.catalog.read"
        )
        self.gateway = handler.__wrapped__.__globals__
        self.http = self.gateway["http"]
        source_kind = "static_bearer" if static_bearer else "public"
        connection = create_connection(
            storage_provider=runtime._publication_metadata.storage_provider,
            home=harness.home,
            plugin_source_roots=(harness.root,),
            connection_type_id="ai.branespace.integration.mcp." + source_kind,
            display_name="Remote Profile preparation",
            settings={"endpoint": "https://mcp.example/endpoint"},
            secret_refs={"bearer_token": STATIC_REFERENCE} if static_bearer else {},
            **ORIGIN,
        )
        self.connection = connection
        query = dict(
            source_id="ai.branespace.integration.mcp.source." + source_kind,
            connection_id=connection.connection_id,
        )
        options = self.authority.client_options(**query)
        save_client_selection(self.authority, query=query, options=options)
        # The normal saved-connection flow reviews fresh options while retaining
        # the canonical connection method chosen in the earlier snapshot.
        inspected = self.authority.inspect_saved(**query)
        self.command = dict(
            authority_requirement_id=inspected.authority_requirement_id,
            # This fixture calls the one-off app/CLI discovery entry point.
            # HTTP discovery requires its separate idempotent command owner.
            command_origin="local.cli",
        )
        if static_bearer:
            self.authority.authorize(
                **query,
                authority_requirement_id=inspected.authority_requirement_id,
                expected_selection_revision=inspected.selection_revision,
                expected_grant_revision=inspected.grant_revision,
                idempotency_key=str(uuid4()),
                command_origin="local.http",
                presenter_proof=recipient_fixture.StaticRecipientReviewTests.proof(self, inspected),
            )
        else:
            catalog_grant_command(
                self.authority,
                action="authorize",
                authority_requirement_id=inspected.authority_requirement_id,
            )
        with fault_server(
            self.http, lambda body, _: reply(body, {"tools": [tool(name) for name in tool_names]})
        ):
            self.observation = self.catalog.discover(**self.command)
        self.assertEqual(self.observation.status, "observed", self.observation)
        options = FunctionToolOptionsCatalog(
            home=harness.home,
            plugin_source_roots=(harness.root,),
            mounted_runtime=harness.mounted,
            remote_catalog=self.catalog,
        )
        self.addCleanup(options.close)
        model_query = QUERY | {
            "model_contract_id": "model.infer.contextual_tools.v4"
            if harness.preset.document.execution_profile == UNIFIED_FUNCTION_TOOLS_PROFILE
            else "model.infer.contextual_tools.v3"
            if harness.preset.document.execution_profile
            == INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE
            else "model.infer.contextual_tools.v2"
            if harness.preset.document.execution_profile == OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE
            else "model.infer.contextual_tools.v1"
            if harness.preset.document.execution_profile == CONTEXTUAL_FUNCTION_TOOLS_PROFILE
            else "model.infer.tools.v1"
        }
        snapshot = options.issue(
            **model_query,
            remote_catalog_operation_ids=(self.observation.operation_id,),
        )
        typed = [
            item.binding_id for item in snapshot.options if item.source_class == "typed_capability"
        ]
        remote = [item.binding_id for item in snapshot.options if item.source_class == "remote_mcp"]
        bindings = options.resolve(
            **model_query,
            tool_options_snapshot_id=snapshot.tool_options_snapshot_id,
            binding_ids=[*(() if remote_only else (typed[0],)), *reversed(remote)],
        )
        selection = (
            harness.mounted.computer_resources.resolve_current_selection_id_for_resource_reference(
                resource_reference=harness.computer_reference,
                durable_quarantined_physical_resource_lock_ids=(),
            )
        )
        fixture.FunctionToolProfilePreparationTests.replace_profile(
            self,
            harness,
            function_tool_bindings=bindings,
            computer_selection_id=selection,
            **memory_selection,
        )

    def arguments(self):
        return fixture.FunctionToolProfilePreparationTests.arguments(self, self.harness) | {
            "remote_catalog": self.catalog
        }

    def _change_saved_source_after_materialization(self, *, revoke):
        capture = self.authority._options._capture
        changed = False
        completed = []

        def materialize(*args, **kwargs):
            nonlocal changed
            result = capture(*args, **kwargs)
            if not changed:
                changed = True
                if revoke:
                    catalog_grant_command(
                        self.authority,
                        action="revoke",
                        authority_requirement_id=self.command["authority_requirement_id"],
                    )
                else:
                    disable_connection(
                        storage_provider=self.authority._provider,
                        home=self.harness.home,
                        connection_id=self.connection.connection_id,
                        command_origin="local.cli",
                    )
                completed.append(True)
            return result

        with (
            patch.object(self.authority._options, "_capture", materialize),
            patch("socket.getaddrinfo", side_effect=AssertionError("Preparation rediscovered")),
            nullcontext() if revoke else self.assertRaises(RemoteFunctionToolUnavailable),
        ):
            prepared = prepare_remote_function_tools(
                catalog=self.catalog,
                bindings=self.harness.preset.document.function_tool_bindings,
                home=self.harness.home,
                roots=(self.harness.root,),
                mounted=self.harness.mounted,
            )
            self.assertEqual(len(prepared), 2)
        self.assertTrue(changed)
        self.assertEqual(completed, [True])
        self.assertEqual(self.authority._provider.connection_owner.state().active, 0)

    def test_saved_definitions_do_not_require_or_restore_discovery_grant(self):
        self._change_saved_source_after_materialization(revoke=True)
        with (
            fault_server(self.http, lambda body, _: reply(body, {"tools": []})) as seen,
            self.assertRaises(RemoteCatalogDiscoveryConflict),
        ):
            self.catalog.discover(**self.command)
        self.assertEqual(seen, [])

    def test_saved_definitions_survive_discovery_custody_loss_without_refresh_or_renewal(self):
        prepared = prepare_function_tool_profile(**self.arguments())
        restarted = RemoteCatalogDiscovery(authority=self.authority)
        self.addCleanup(restarted.close)
        before = self.harness.events.list_events()
        with patch("socket.getaddrinfo", side_effect=AssertionError("Preparation rediscovered")):
            with self.assertRaises(FunctionToolProfileUnavailable):
                prepare_function_tool_profile(**(self.arguments() | {"remote_catalog": None}))
            recovered = prepare_function_tool_profile(
                **(self.arguments() | {"remote_catalog": restarted})
            )
            self.assertEqual(
                tuple(item.binding for item in recovered.remote_tools),
                tuple(item.binding for item in prepared.remote_tools),
            )
            recovered.require_current()
            with self.assertRaises(RemoteCatalogDiscoveryUnavailable):
                restarted.observation(operation_id=self.observation.operation_id)
            with (
                ThreadPoolExecutor(max_workers=1) as pool,
                self.assertRaises(FunctionToolProfileUnavailable),
            ):
                pool.submit(prepared.require_current).result(timeout=2)
            item = self.catalog._observations[self.observation.operation_id]
            self.catalog._observations[self.observation.operation_id] = replace(
                item, cutoff_ns=time.monotonic_ns() - 1
            )
            prepared.require_current()
            with (
                patch(
                    "time.time_ns", return_value=self.observation.expires_at_epoch_ms * 1_000_000
                ),
                self.assertRaises(FunctionToolProfileUnavailable),
            ):
                prepare_function_tool_profile(**(self.arguments() | {"remote_catalog": restarted}))
            self.assertEqual(
                restarted.inspect_operation(operation_id=self.observation.operation_id).status,
                "observed",
            )
        self.assertEqual(self.harness.events.list_events(), before)

    def test_later_catalog_changes_disable_prepared_tools_without_silent_substitution(self):
        prepared = prepare_function_tool_profile(**self.arguments())
        with fault_server(
            self.http, lambda body, _: reply(body, {"tools": [tool("changed")]})
        ) as seen:
            latest = self.catalog.discover(**self.command)
        self.assertEqual(latest.status, "observed", latest)
        self.assertEqual(len(seen), 1)
        before = self.harness.events.list_events()
        with patch("socket.getaddrinfo", side_effect=AssertionError("Preparation rediscovered")):
            with self.assertRaises(FunctionToolProfileUnavailable):
                prepared.require_current()
            with self.assertRaises(RemoteFunctionToolUnavailable):
                prepared.remote_tools[0].require_current()
        self.assertEqual(self.harness.events.list_events(), before)

    def test_leaf_review_groups_exact_witness_and_checks_every_retained_tool(self):
        prepared = prepare_function_tool_profile(**self.arguments())
        first, second = prepared.remote_tools
        before = self.harness.events.list_events()
        with (
            patch("socket.getaddrinfo", side_effect=AssertionError("Review rediscovered")),
            patch.object(
                self.catalog,
                "_saved_binding_observation_at",
                wraps=self.catalog._saved_binding_observation_at,
            ) as read,
        ):
            leaves = tuple(prepared_function_tool_leaves(prepared))
            self.assertEqual(len(leaves), 3)
            self.assertEqual(read.call_count, 1)
            self.assertEqual([leaf[3] for leaf in leaves[1:]], ["https://mcp.example/endpoint"] * 2)
            for changed in (
                replace(second, _cutoff_ns=0),
                replace(second, _operation_id=str(uuid4())),
                replace(second, _review_destination="https://changed.invalid/"),
            ):
                with self.subTest(cutoff=changed._cutoff_ns):
                    read.reset_mock()
                    with self.assertRaises(ValueError):
                        tuple(
                            prepared_function_tool_leaves(
                                replace(prepared, remote_tools=(first, changed))
                            )
                        )
                    self.assertEqual(read.call_count, 1)
            with patch.object(
                PreparedRemoteFunctionTool,
                "_require_route_current",
                side_effect=(None, ValueError("changed second route")),
            ) as route:
                with self.assertRaises(ValueError):
                    tuple(prepared_function_tool_leaves(prepared))
                self.assertEqual(route.call_count, 2)
        self.assertEqual(self.harness.events.list_events(), before)
