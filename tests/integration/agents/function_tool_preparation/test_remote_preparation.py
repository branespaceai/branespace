"""Saved remote tools join actual gateway custody and retained Profile roles."""

from __future__ import annotations

import asyncio
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agent_tools.function_tool_options import FunctionToolOptionsCatalog
from branespace.app.services.agent_tools.function_tool_profile_preparation import (
    FunctionToolProfileUnavailable,
    prepare_function_tool_profile,
)
from branespace.app.services.connections import create_connection
from branespace.app.services.connections.remote_catalog_authority import (
    RemoteCatalogAuthority,
    RemoteCatalogAuthorityUnavailable,
)
from branespace.app.services.connections.remote_catalog_bindings import (
    RemoteFunctionToolUnavailable,
    prepare_remote_function_tools,
)
from branespace.app.services.connections.remote_catalog_discovery import (
    RemoteCatalogDiscovery,
    RemoteCatalogDiscoveryUnavailable,
)
from branespace.app.services.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
)
from branespace.app.services.plugin_runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.kernel.domain.agent_tools.authority import CONTEXTUAL_FUNCTION_TOOLS_PROFILE
from branespace.kernel.domain.agent_tools.bindings import SavedToolBinding, SavedToolBindingSet
from branespace.kernel.domain.agent_tools.json_values import tool_value_digest
from branespace.kernel.domain.substrate.secrets import SecretRef, SecretValue
from tests.integration.agents.function_tool_preparation import test_profile_preparation as fixture
from tests.integration.agents.function_tools.test_saved_presets import ORIGIN
from tests.integration.agents.function_tools.test_tool_options import QUERY
from tests.integration.extensions.mcp_gateway import test_recipient_review as recipient_fixture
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
    def setUp(self, *, remote_only=False, static_bearer=False):
        self.harness = harness = fixture.FunctionToolProfilePreparationTests.harness(self)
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
            home=harness.home,
            plugin_source_roots=(harness.root,),
            connection_type_id="ai.branespace.integration.mcp." + source_kind,
            display_name="Remote Profile preparation",
            settings={"endpoint": "https://mcp.example/endpoint"},
            secret_refs={"bearer_token": STATIC_REFERENCE} if static_bearer else {},
            **ORIGIN,
        )
        query = dict(
            source_id="ai.branespace.integration.mcp.source." + source_kind,
            connection_id=connection.connection_id,
        )
        options = self.authority.client_options(**query)
        save_client_selection(self.authority, query=query, options=options)
        inspected = self.authority.inspect(
            **query,
            remote_client_options_snapshot_id=options.remote_client_options_snapshot_id,
            option_id=options.options[0].option_id,
        )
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
            self.http, lambda body, _: reply(body, {"tools": [tool("first"), tool("second")]})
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
            "model_contract_id": "model.infer.contextual_tools.v1"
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
            self, harness, function_tool_bindings=bindings, computer_selection_id=selection
        )

    def arguments(self):
        return fixture.FunctionToolProfilePreparationTests.arguments(self, self.harness) | {
            "remote_catalog": self.catalog
        }

    def test_mixed_profile_retains_exact_reordered_remote_tools_without_new_effects(self):
        harness = self.harness
        before = harness.events.list_events()
        with patch(
            "socket.getaddrinfo", side_effect=AssertionError("Preparation performed network work")
        ):
            prepared = prepare_function_tool_profile(**self.arguments())
            prepared.require_current()
            self.assertEqual(len(prepared.projections), 1)
            self.assertEqual(
                [item.binding.payload["remote_tool_id"] for item in prepared.remote_tools],
                ["second", "first"],
            )
            self.assertEqual(
                [item.binding.payload["ordinal"] for item in prepared.remote_tools], [2, 3]
            )
            for item in prepared.remote_tools:
                item.require_current()
                self.assertEqual(item._operation_id, self.observation.operation_id)
                self.assertEqual(item.handler.capability_name, "mcp.tool.invoke")
            computer = fixture.FunctionToolProfilePreparationTests.computer(self, harness)
            binding = prepared.bind_memory_disabled(computer=computer)
            self.assertEqual(
                binding.payload["function_tool_binding_set_digest"],
                harness.preset.document.function_tool_bindings.digest,
            )
        self.assertEqual(harness.events.list_events(), before)
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())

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

    def test_saved_static_recipient_is_revalidated_without_browser_custody_or_secret_reads(self):
        fixture = RemoteFunctionToolPreparationTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp(remote_only=True, static_bearer=True)
        harness = fixture.harness
        authority = RemoteCatalogAuthority(
            home=harness.home, plugin_source_roots=(harness.root,), mounted_runtime=harness.mounted
        )
        self.addCleanup(authority.close)
        catalog = RemoteCatalogDiscovery(authority=authority, vault=fixture.vault)
        self.addCleanup(catalog.close)
        fixture.catalog.close()
        before = harness.events.list_events()
        with (
            patch(
                "socket.getaddrinfo",
                side_effect=AssertionError("Metadata revalidation used networking"),
            ),
            patch.object(
                type(fixture.vault),
                "read_secret",
                side_effect=AssertionError("Metadata revalidation read a secret"),
            ),
        ):
            prepared = prepare_remote_function_tools(
                catalog=catalog,
                bindings=harness.preset.document.function_tool_bindings,
                home=harness.home,
                roots=(harness.root,),
                mounted=harness.mounted,
            )
            self.assertEqual(len(prepared), 2)
            for item in prepared:
                item.require_current()
            # Existing acceptance can support invocation metadata. A new catalog
            # grant still requires its original trusted recipient-review surface.
            selected = catalog._saved_binding_observation_at(
                prepared[0].binding.payload["observed_catalog_revision"],
                prepared[0].binding.payload["remote_client_options_snapshot_id"],
            )
            with self.assertRaises(RemoteCatalogAuthorityUnavailable):
                authority._derive_authority(selected.selection, selected.generation)
        self.assertEqual(harness.events.list_events(), before)

    def test_changed_invoke_callable_invalidates_the_retained_route(self):
        prepared = prepare_function_tool_profile(**self.arguments())
        handler = prepared.remote_tools[0].handler
        original = handler.handler
        try:
            object.__setattr__(handler, "handler", lambda *args: {"unexpected": "replacement"})
            with self.assertRaises(FunctionToolProfileUnavailable):
                prepared.require_current()
            with self.assertRaises(RemoteFunctionToolUnavailable):
                prepared.remote_tools[0].require_current()
        finally:
            object.__setattr__(handler, "handler", original)
        prepared.require_current()

    def test_metadata_coordinate_substitution_and_cross_home_owner_are_rejected(self):
        harness = self.harness
        bindings = harness.preset.document.function_tool_bindings
        query = dict(
            catalog=self.catalog,
            bindings=bindings,
            home=harness.home,
            roots=(harness.root,),
            mounted=harness.mounted,
        )
        before = harness.events.list_events()
        with patch(
            "socket.getaddrinfo", side_effect=AssertionError("Preparation did network work")
        ):
            for key, value in (
                ("remote_tool_id", "invented"),
                ("remote_client_options_snapshot_id", "33333333-3333-4333-8333-333333333333"),
                ("connection_binding_digest", "sha256:" + "f" * 64),
                ("observed_catalog_revision", 1),
            ):
                selected = bindings.bindings
                payload = dict(selected[1].payload) | {key: value}
                if key == "remote_tool_id":
                    payload["observed_remote_definition_digest"] = tool_value_digest(
                        "agent.tool.remote_definition.v1",
                        {
                            name: payload[name]
                            for name in (
                                "remote_tool_id",
                                "public_name",
                                "public_description",
                                "arguments_schema_digest",
                                "arguments_schema_canonical_json",
                            )
                        },
                    )
                changed = SavedToolBinding(payload)
                with (
                    self.subTest(key=key, value=value),
                    self.assertRaises(RemoteFunctionToolUnavailable),
                ):
                    prepare_remote_function_tools(
                        **(
                            query
                            | {"bindings": SavedToolBindingSet((selected[0], changed, selected[2]))}
                        )
                    )
            for changed in (
                {"home": harness.home / "different"},
                {"roots": (harness.root / "different",)},
                {"mounted": object()},
            ):
                with (
                    self.subTest(changed=changed),
                    self.assertRaises(RemoteFunctionToolUnavailable),
                ):
                    prepare_remote_function_tools(**(query | changed))
        self.assertEqual(harness.events.list_events(), before)
