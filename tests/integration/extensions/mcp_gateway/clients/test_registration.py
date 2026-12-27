from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.runtime import (
    RuntimeRegistrationContext,
    load_plugin_runtime_providers,
)
from branespace.app.services.extensions.runtime.facets.agent_tool_facets import (
    materialize_function_tool_contributions,
)
from branespace.app.services.governance.connections import (
    ConnectionCommandError,
    create_connection,
    get_connection,
    list_connections,
)
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.tools.agent.declarations.facets import AgentToolRemoteSource
from branespace.kernel.domain.tools.agent.values.primitives import AgentToolContractValidationError
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
)
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest
from branespace.kernel.services.extensions.plugins.connection_type_catalog import (
    connection_type_digest,
)
from tests.support.extensions.mcp_gateway import DIGEST, PLUGIN, load_gateway
from tests.support.plugins.catalog import conformance_plugin_directory
from tests.support.substrate.home import sqlite_storage_provider

OWNER = "ai.branespace.integration.mcp"


class RemoteRegistrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(cls.enterClassContext(tempfile.TemporaryDirectory())).resolve()
        with patch("socket.getaddrinfo", side_effect=AssertionError("registration did DNS")):
            cls.runtime, cls.handlers = load_gateway(cls.root, include_sources=True)
        cls.enterClassContext(cls.runtime)
        cls.contributions = {
            item.plugin_id: item for item in cls.runtime.function_tool_contributions
        }
        if set(cls.contributions) != {OWNER, PLUGIN}:
            raise AssertionError(
                [(item.plugin_id, item.state, item.detail) for item in cls.runtime.plugin_results]
            )

    def fixture(self, plugin=PLUGIN):
        contribution = self.contributions[plugin]
        directory = "provider.mcp" if plugin == PLUGIN else "integration.mcp"
        path = conformance_plugin_directory(directory) / "plugin.json"
        manifest = PluginManifest.from_mapping(json.loads(path.read_text()))
        activated = ActivatedPluginManifest(
            plugin,
            manifest.name,
            manifest.version,
            str(path),
            contribution.activated_manifest_digest,
            manifest,
            contribution.runtime_artifact_revision,
        )
        context = RuntimeRegistrationContext(plugin)
        for policy in contribution.policies:
            context.declare_agent_tool_policy(
                declaration={
                    key: value
                    for key, value in policy.payload.items()
                    if key not in {"activated_manifest_digest", "runtime_artifact_revision"}
                }
            )
        for client in contribution.remote_clients:
            context.declare_agent_tool_remote_client(
                declaration={
                    key: value
                    for key, value in client.payload.items()
                    if not key.endswith("agent_tool_policy_digest")
                }
            )
        for facet in contribution.remote_sources:
            context.declare_agent_tool_remote_source(facet=facet)
        return activated, {
            "context": context,
            "providers": tuple(
                item
                for name in ("mcp.catalog.read", "mcp.tool.invoke")
                for item in self.runtime.active_capabilities.descriptors_for(name)
                if item.provider_plugin_id == plugin
            ),
            "handlers": tuple(
                item for item in self.runtime.provider_handlers if item.provider_plugin_id == plugin
            ),
            "sidecars": tuple(
                item
                for item in self.runtime.provider_contract_sidecars
                if item.provider_plugin_id == plugin
            ),
        }

    def source_fixture(self, change, *, authentication="none"):
        activated, inputs = self.fixture(OWNER)
        raw = json.loads(
            (conformance_plugin_directory("integration.mcp") / "plugin.json").read_text()
        )
        facet = next(
            item
            for item in self.contributions[OWNER].remote_sources
            if item.payload["authentication_class"] == authentication
        )
        connection_type_id = facet.payload["connection_type_id"]
        index = next(
            index
            for index, item in enumerate(raw["connection_types"])
            if item["id"] == connection_type_id
        )
        change(raw["connection_types"][index])
        manifest = PluginManifest.from_mapping(raw)
        activated = replace(
            activated, manifest=manifest, manifest_digest=manifest_contract_digest(manifest)
        )
        facet = AgentToolRemoteSource(
            dict(facet.payload)
            | {
                "connection_type_declaration_digest": connection_type_digest(
                    next(
                        item for item in manifest.connection_types if item.id == connection_type_id
                    )
                )
            }
        )
        context = RuntimeRegistrationContext(OWNER)
        context.declare_agent_tool_remote_source(facet=facet)
        return activated, inputs | {"context": context}

    def test_staged_owner_and_gateway_publish_independent_exact_records_without_io(self):
        owner, gateway = self.contributions[OWNER], self.contributions[PLUGIN]
        self.assertEqual(len(owner.remote_sources), 2)
        self.assertEqual(owner.policies, ())
        self.assertEqual(owner.remote_clients, ())
        self.assertEqual(gateway.remote_sources, ())
        (client,) = gateway.remote_clients
        self.assertEqual(
            list(client.payload["connection_type_ids"]),
            [OWNER + ".oauth", OWNER + ".public", OWNER + ".static_bearer"],
        )
        self.assertEqual(
            sorted(facet.payload["authentication_class"] for facet in owner.remote_sources),
            ["none", "static_bearer"],
        )
        policies = {item.payload["provider_id"]: item for item in gateway.policies}
        for role in ("catalog", "invoke"):
            provider_id = client.payload[f"{role}_provider_id"]
            policy = policies[provider_id]
            self.assertEqual(client.payload[f"{role}_agent_tool_policy_digest"], policy.digest)
            self.assertEqual(
                policy.payload["activated_manifest_digest"], gateway.activated_manifest_digest
            )
            self.assertEqual(
                policy.payload["runtime_artifact_revision"], gateway.runtime_artifact_revision
            )
        for contribution in (owner, gateway):
            activated, inputs = self.fixture(contribution.plugin_id)
            self.assertEqual(
                materialize_function_tool_contributions(activated, **inputs), (contribution,)
            )

    def test_declared_endpoint_connection_is_created_and_read_back_through_host_commands(self):
        arguments = {
            "storage_provider": sqlite_storage_provider(self.root / "home"),
            "home": self.root / "home",
            "plugin_source_roots": (self.root / "plugins",),
            "connection_type_id": OWNER + ".public",
            "display_name": "Disposable MCP",
            "secret_refs": {},
            "command_origin": LOCAL_CLI_COMMAND_ORIGIN,
        }
        with patch("socket.getaddrinfo", side_effect=AssertionError("connection setup did DNS")):
            created = create_connection(
                **arguments, settings={"endpoint": "https://mcp.example/endpoint"}
            )
            reopened = get_connection(
                storage_provider=sqlite_storage_provider(arguments["home"]),
                home=arguments["home"],
                connection_id=created.connection_id,
            )
            self.assertEqual(
                dict(reopened.connection.settings), {"endpoint": "https://mcp.example/endpoint"}
            )
            self.assertEqual(reopened.connection.secret_refs, {})
            before = list_connections(
                storage_provider=sqlite_storage_provider(arguments["home"]), home=arguments["home"]
            )
            for endpoint in ("", "https://mcp.example/" + "x" * 2048):
                with self.assertRaises(ConnectionCommandError):
                    create_connection(**arguments, settings={"endpoint": endpoint})
            self.assertEqual(
                list_connections(
                    storage_provider=sqlite_storage_provider(arguments["home"]),
                    home=arguments["home"],
                ),
                before,
            )

    def test_grouped_sources_require_explicit_replacement_and_preserve_connections(self):
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as stack:
            root = Path(temporary).resolve()
            runtime, _ = load_gateway(root, include_sources=True)
            stack.enter_context(runtime)
            home, catalog = root / "home", root / "plugins"
            revisions = {
                item.plugin_id: item.runtime_artifact_revision
                for item in runtime.function_tool_contributions
            }
            created = create_connection(
                storage_provider=sqlite_storage_provider(home),
                home=home,
                plugin_source_roots=(catalog,),
                connection_type_id=OWNER + ".public",
                display_name="Relocated MCP",
                settings={"endpoint": "https://mcp.example/endpoint"},
                secret_refs={},
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            before = get_connection(
                storage_provider=sqlite_storage_provider(home),
                home=home,
                connection_id=created.connection_id,
            )
            group = catalog / "mcp"
            group.mkdir()
            for name in ("integration.mcp", "provider.mcp"):
                (catalog / name).rename(group / name)
            unavailable = stack.enter_context(
                load_plugin_runtime_providers(home=home, plugin_source_roots=(catalog,))
            )
            self.assertEqual(unavailable.provider_handlers, ())

            for plugin_id in (OWNER, PLUGIN):
                arguments = {
                    "home": home,
                    "plugin_id": plugin_id,
                    "plugin_source_roots": (catalog,),
                    "command_origin": LOCAL_CLI_COMMAND_ORIGIN,
                }
                installed = install_plugin(**arguments)
                self.assertTrue(installed.release_replaced)
                self.assertFalse(installed.enabled)
                enable_plugin(**arguments)
                activated = activate_plugin(**arguments)
                self.assertTrue(activated.activated, activated)
                self.assertEqual(activated.runtime_artifact_revision, revisions[plugin_id])

            restored = stack.enter_context(
                load_plugin_runtime_providers(home=home, plugin_source_roots=(catalog,))
            )
            self.assertEqual(
                {item.capability_name for item in restored.provider_handlers},
                {"mcp.catalog.read", "mcp.tool.invoke"},
            )
            self.assertEqual(
                {item.plugin_id for item in restored.function_tool_contributions}, {OWNER, PLUGIN}
            )
            self.assertEqual(
                get_connection(
                    storage_provider=sqlite_storage_provider(home),
                    home=home,
                    connection_id=created.connection_id,
                ),
                before,
            )

    def test_external_repository_replacement_preserves_runtime_bytes_and_oauth_connections(self):
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as stack:
            root = Path(temporary).resolve()
            stack.enter_context(load_gateway(root, include_sources=True)[0])
            home, catalog = root / "home", root / "plugins"
            shutil.copytree(
                conformance_plugin_directory("core.connections"), catalog / "core.connections"
            )
            arguments = {
                "home": home,
                "plugin_id": "ai.branespace.core.connections",
                "plugin_source_roots": (catalog,),
                "command_origin": LOCAL_CLI_COMMAND_ORIGIN,
            }
            install_plugin(**arguments)
            enable_plugin(**arguments)
            activated = activate_plugin(**arguments)
            self.assertTrue(activated.activated, activated)
            initial = stack.enter_context(
                load_plugin_runtime_providers(home=home, plugin_source_roots=(catalog,))
            )
            revisions = {
                item.plugin_id: item.runtime_artifact_revision
                for item in initial.activated_manifest_digests
            }
            created = create_connection(
                storage_provider=sqlite_storage_provider(home),
                home=home,
                plugin_source_roots=(catalog,),
                connection_type_id=OWNER + ".oauth",
                display_name="Relocated OAuth connection",
                settings={"endpoint": "https://mcp.example/endpoint"},
                secret_refs={},
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            before = get_connection(
                storage_provider=sqlite_storage_provider(home),
                home=home,
                connection_id=created.connection_id,
            )
            external = root / "independent-plugin-repositories"
            external.mkdir()
            names = ("core.connections", "integration.mcp", "provider.mcp")
            for name in names:
                (catalog / name).rename(external / name)
            roots = (catalog, external)
            unavailable = stack.enter_context(
                load_plugin_runtime_providers(home=home, plugin_source_roots=roots)
            )
            self.assertEqual(unavailable.provider_handlers, ())
            self.assertEqual(unavailable.authorization_profiles, ())
            self.assertEqual(unavailable.authorization_metadata_adapters, ())

            for name in names:
                arguments.update(plugin_id="ai.branespace." + name, plugin_source_roots=roots)
                installed = install_plugin(**arguments)
                self.assertTrue(installed.release_replaced)
                self.assertFalse(installed.enabled)
                enable_plugin(**arguments)
                activated = activate_plugin(**arguments)
                self.assertTrue(activated.activated, activated)
                self.assertEqual(
                    activated.runtime_artifact_revision, revisions[arguments["plugin_id"]]
                )

            restored = stack.enter_context(
                load_plugin_runtime_providers(home=home, plugin_source_roots=roots)
            )
            self.assertEqual(
                {item.provider_id for item in restored.provider_handlers},
                {item.provider_id for item in initial.provider_handlers},
            )
            self.assertEqual(len(restored.provider_handlers), 7)
            self.assertEqual(len(restored.authorization_profiles), 1)
            self.assertEqual(len(restored.authorization_metadata_adapters), 1)
            self.assertEqual(
                get_connection(
                    storage_provider=sqlite_storage_provider(home),
                    home=home,
                    connection_id=created.connection_id,
                ),
                before,
            )

    def test_missing_duplicated_wrong_owner_handler_or_sidecar_rejects_entire_client(self):
        for name in ("providers", "handlers", "sidecars"):
            for mode in ("missing", "duplicate", "wrong_owner"):
                activated, inputs = self.fixture()
                selected, *rest = inputs[name]
                replacement = (
                    ()
                    if mode == "missing"
                    else (selected, selected)
                    if mode == "duplicate"
                    else (replace(selected, provider_plugin_id=OWNER),)
                )
                inputs[name] = (*replacement, *rest)
                with (
                    self.subTest(name=name, mode=mode),
                    self.assertRaises(AgentToolContractValidationError),
                ):
                    materialize_function_tool_contributions(activated, **inputs)
        for field in ("runtime_artifact_revision", "activated_manifest_digest", "contract_digest"):
            activated, inputs = self.fixture()
            first, second = inputs["sidecars"]
            inputs["sidecars"] = (replace(first, **{field: DIGEST}), second)
            with self.subTest(field=field), self.assertRaises(AgentToolContractValidationError):
                materialize_function_tool_contributions(activated, **inputs)

    def test_missing_policy_or_duplicate_client_cannot_publish_compatibility(self):
        for missing_policy in (True, False):
            activated, inputs = self.fixture()
            context = inputs["context"]
            if missing_policy:
                context._function_tool_policies.pop()
            else:
                context.declare_agent_tool_remote_client(
                    declaration=context._remote_tool_clients[0]
                )
            with (
                self.subTest(missing=missing_policy),
                self.assertRaises(AgentToolContractValidationError),
            ):
                materialize_function_tool_contributions(activated, **inputs)

    def test_release_change_recomputes_both_policies_and_client_digest(self):
        activated, inputs = self.fixture()
        sidecars = tuple(
            replace(item, runtime_artifact_revision=DIGEST) for item in inputs["sidecars"]
        )
        (changed,) = materialize_function_tool_contributions(
            replace(activated, runtime_artifact_revision=DIGEST),
            **(inputs | {"sidecars": sidecars}),
        )
        old = self.contributions[PLUGIN]
        self.assertNotEqual(changed.remote_clients[0].digest, old.remote_clients[0].digest)
        self.assertTrue(
            all(a.digest != b.digest for a, b in zip(changed.policies, old.policies, strict=True))
        )

    def test_endpoint_projection_requires_exact_owned_declared_bounded_field(self):
        for change in (
            lambda item: item["settings_schema"].update(required=[]),
            lambda item: item["settings_schema"].update(required="endpoint"),
            lambda item: item["settings_schema"].update(properties=[]),
            lambda item: item["settings_schema"]["properties"].update(endpoint={"type": "string"}),
            lambda item: item["settings_schema"]["properties"].update(
                endpoint={"type": ["string", "null"], "maxLength": 2048}
            ),
            lambda item: item["settings_schema"]["properties"]["endpoint"].update(maxLength=2049),
            lambda item: item["settings_schema"]["properties"]["endpoint"].update(maxLength=True),
        ):
            activated, inputs = self.source_fixture(change)
            with self.assertRaises(AgentToolContractValidationError):
                materialize_function_tool_contributions(activated, **inputs)
        activated, inputs = self.fixture(OWNER)
        for other in (
            replace(activated, plugin_id=PLUGIN),
            replace(activated, manifest=replace(activated.manifest, connection_types=())),
        ):
            with self.assertRaises(AgentToolContractValidationError):
                materialize_function_tool_contributions(other, **inputs)

    def test_static_source_requires_only_exact_named_required_bearer_secret(self):
        for change in (
            lambda item: item.update(secret_requirements={}),
            lambda item: item["secret_requirements"]["bearer_token"].update(required=False),
            lambda item: item["secret_requirements"].update(
                other=item["secret_requirements"]["bearer_token"]
            ),
            lambda item: item.update(
                secret_requirements={"api_key": item["secret_requirements"]["bearer_token"]}
            ),
        ):
            activated, inputs = self.source_fixture(change, authentication="static_bearer")
            with self.assertRaises(AgentToolContractValidationError):
                materialize_function_tool_contributions(activated, **inputs)
        activated, inputs = self.source_fixture(
            lambda item: item.update(
                secret_requirements={
                    "bearer_token": {
                        "kind": "bearer_token",
                        "required": True,
                        "display_name": "Token",
                    }
                }
            )
        )
        with self.assertRaises(AgentToolContractValidationError):
            materialize_function_tool_contributions(activated, **inputs)

    def test_duplicate_source_and_oauth_selectors_without_evidence_cannot_publish(self):
        activated, inputs = self.fixture(OWNER)
        context = inputs["context"]
        context.declare_agent_tool_remote_source(facet=context._remote_tool_sources[0])
        with self.assertRaises(AgentToolContractValidationError):
            materialize_function_tool_contributions(activated, **inputs)
        activated, inputs = self.fixture(OWNER)
        context = RuntimeRegistrationContext(OWNER)
        facet = self.contributions[OWNER].remote_sources[0]
        context.declare_agent_tool_remote_source(
            facet=AgentToolRemoteSource(
                dict(facet.payload)
                | {
                    "authentication_class": "oauth_bearer",
                    "authorization_profile_id": "fixture.oauth",
                    "authorization_profile_digest": DIGEST,
                    "registration_requirement_class": "plugin_declaration",
                    "client_registration_declaration_id": "fixture.registration",
                    "client_registration_declaration_digest": DIGEST,
                }
            )
        )
        with self.assertRaisesRegex(AgentToolContractValidationError, "oauth_evidence_unavailable"):
            materialize_function_tool_contributions(activated, **(inputs | {"context": context}))

    def test_source_manifest_drift_withholds_sources_without_selecting_or_removing_gateway(self):
        manifest_path = self.root / "plugins/integration.mcp/plugin.json"
        original = manifest_path.read_text()
        try:
            raw = json.loads(original)
            raw["connection_types"][0]["display_name"] = "Changed source declaration"
            manifest_path.write_text(json.dumps(raw))
            runtime = self.enterContext(
                load_plugin_runtime_providers(
                    home=self.root / "home", plugin_source_roots=(self.root / "plugins",)
                )
            )
            self.assertEqual(
                [item.plugin_id for item in runtime.function_tool_contributions], [PLUGIN]
            )
            self.assertEqual(
                runtime.function_tool_contributions[0].remote_clients,
                self.contributions[PLUGIN].remote_clients,
            )
        finally:
            manifest_path.write_text(original)


if __name__ == "__main__":
    unittest.main()
