from __future__ import annotations

import ast
import hashlib
import json
import unittest

from tests.support.architecture.paths import (
    PACKAGE_ROOT,
    PROJECT_ROOT,
)
from tests.support.plugins.catalog import conformance_plugin_directory


class ArchitectureBoundaryTests(unittest.TestCase):
    def test_connection_plugin_snapshots_are_exact_test_only_external_sources(self) -> None:
        for name in ("core.connections", "integration.mcp", "provider.mcp"):
            with self.subTest(plugin=name):
                root = conformance_plugin_directory(name)
                origin = json.loads((root / "SOURCE.json").read_text())
                manifest = json.loads((root / "plugin.json").read_text())
                self.assertEqual(origin["repository"], name)
                self.assertRegex(origin["commit"], r"^[0-9a-f]{40}$")
                self.assertRegex(origin["core_extraction_commit"], r"^[0-9a-f]{40}$")
                self.assertEqual(manifest["id"], "ai.branespace." + name)
                expected = {"plugin.json", *manifest["runtime_artifacts"]}
                self.assertEqual({item["path"] for item in origin["files"]}, expected)
                self.assertEqual({path.name for path in root.iterdir()}, expected | {"SOURCE.json"})
                for item in origin["files"]:
                    self.assertEqual(
                        hashlib.sha256((root / item["path"]).read_bytes()).hexdigest(),
                        item["sha256"],
                    )

    def test_repository_plugin_catalog_contains_only_core_stewards_and_catalog_caller(self) -> None:
        plugin_root = PROJECT_ROOT / "plugins"
        expected_directories = {
            "core.agent_runtime",
            "core.artifacts",
            "core.computer_resources",
            "core.context_assembly",
            "core.conversations",
            "core.domain_records",
            "core.memory",
            "core.models",
            "core.relevance",
            "core.remote_tool_catalog_caller",
            "core.settings",
            "core.spatial_semantics",
            "core.tools",
        }

        # ADR-159 admits only this exact source-only production catalog caller.
        # Manifest membership ignores empty checkout leftovers and still rejects
        # executable plugins, including sources nested under ADR-007 groups.
        with self.subTest(boundary="source_membership"):
            self.assertEqual(
                {
                    str(path.parent.relative_to(plugin_root))
                    for path in plugin_root.rglob("plugin.json")
                },
                expected_directories,
            )
        with self.subTest(boundary="no_runtime_source"):
            self.assertEqual(
                sorted(str(path.relative_to(plugin_root)) for path in plugin_root.rglob("*.py")),
                [],
            )

    def test_active_capability_registry_does_not_accept_plugin_manifests(self) -> None:
        registry_path = PACKAGE_ROOT / "kernel" / "services" / "capabilities" / "registry.py"
        text = registry_path.read_text(encoding="utf-8")
        forbidden_symbols = (
            "PluginManifest",
            "from_active_manifests",
            "register_active_manifest",
        )

        offenders = [symbol for symbol in forbidden_symbols if symbol in text]

        self.assertEqual(offenders, [])

    def test_source_catalog_paths_do_not_populate_active_capability_registry(self) -> None:
        source_catalog_paths = (
            PACKAGE_ROOT / "app" / "runtime" / "plugins/manifest_io.py",
            PACKAGE_ROOT / "app" / "runtime" / "plugins/sources.py",
            PACKAGE_ROOT / "app" / "runtime" / "inspection/status.py",
            PACKAGE_ROOT / "app/services/governance/capabilities/catalog/queries.py",
            PACKAGE_ROOT / "app/services/extensions/management/contract_inspection/queries.py",
            PACKAGE_ROOT / "app/services/extensions/management/settings_schemas/queries.py",
            PACKAGE_ROOT / "kernel" / "services" / "capabilities" / "catalog.py",
            PACKAGE_ROOT
            / "kernel"
            / "services"
            / "extensions"
            / "plugins"
            / "activation_preflight.py",
            PACKAGE_ROOT
            / "kernel"
            / "services"
            / "extensions"
            / "plugins"
            / "connection_type_catalog.py",
            PACKAGE_ROOT / "kernel" / "services" / "extensions" / "plugins" / "contract_catalog.py",
            PACKAGE_ROOT / "kernel" / "services" / "extensions" / "plugins" / "lifecycle.py",
            PACKAGE_ROOT
            / "kernel"
            / "services"
            / "extensions"
            / "plugins"
            / "metadata_facet_schema_catalog.py",
            PACKAGE_ROOT
            / "kernel"
            / "services"
            / "extensions"
            / "plugins"
            / "settings_schema_catalog.py",
            PACKAGE_ROOT / "kernel" / "services" / "extensions" / "plugins" / "source_catalog.py",
        )
        forbidden_symbols = (
            "ActiveCapabilityRegistry",
            "from_active_manifests",
            "register_active_manifest",
        )
        offenders = []

        for path in source_catalog_paths:
            text = path.read_text(encoding="utf-8")
            for forbidden_symbol in forbidden_symbols:
                if forbidden_symbol in text:
                    offenders.append(
                        f"{path.relative_to(PACKAGE_ROOT)} references {forbidden_symbol}"
                    )

        self.assertEqual(offenders, [])

    def test_only_the_on_demand_preview_read_imports_pillow(self) -> None:
        lifecycle = PACKAGE_ROOT / "app/services/extensions/management/lifecycle"

        def pillow_imports(nodes) -> list[ast.AST]:
            return [
                node
                for node in nodes
                if (isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] == "PIL")
                or (
                    isinstance(node, ast.Import)
                    and any(alias.name.split(".")[0] == "PIL" for alias in node.names)
                )
            ]

        for path in (
            PACKAGE_ROOT / "app/runtime/plugins/catalog_metadata.py",
            PACKAGE_ROOT / "app/runtime/plugins/sources.py",
            lifecycle / "queries.py",
        ):
            with self.subTest(path=path.name):
                tree = ast.parse(path.read_text(encoding="utf-8"))
                self.assertEqual(pillow_imports(ast.walk(tree)), [])
        preview = ast.parse((lifecycle / "preview.py").read_text(encoding="utf-8"))
        self.assertEqual(pillow_imports(preview.body), [])
        self.assertEqual(len(pillow_imports(ast.walk(preview))), 1)

    def test_core_settings_manifest_remains_source_only_contract_data(self) -> None:
        manifest_path = PROJECT_ROOT / "plugins" / "core.settings" / "plugin.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        plugin_files = sorted(
            str(path.relative_to(manifest_path.parent))
            for path in manifest_path.parent.rglob("*")
            if path.is_file()
        )

        self.assertEqual(plugin_files, ["catalog.json", "plugin.json"])
        self.assertEqual(manifest["id"], "ai.branespace.core.settings")
        self.assertEqual(manifest["entrypoints"], {})
        self.assertEqual(manifest["capabilities"], {"provides": [], "requires": []})
        self.assertEqual(manifest["brane_types"], [])
        self.assertEqual(manifest["relation_types"], [])
        self.assertEqual(manifest["event_types"], [])
        self.assertEqual(manifest["projections"], [])
        self.assertEqual(manifest["streams"], [])
        self.assertEqual(manifest["migrations"], [])
        self.assertEqual(
            manifest["settings_schema"],
            {
                "type": "object",
                "additionalProperties": False,
                "description": (
                    "Source-only Core Settings schema boundary. "
                    "It declares no accepted setting keys yet."
                ),
            },
        )

    def test_core_models_manifest_remains_source_only_model_contract_data(
        self,
    ) -> None:
        manifest_path = PROJECT_ROOT / "plugins" / "core.models" / "plugin.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        plugin_files = sorted(
            str(path.relative_to(manifest_path.parent))
            for path in manifest_path.parent.rglob("*")
            if path.is_file()
        )

        self.assertEqual(plugin_files, ["catalog.json", "plugin.json"])
        self.assertEqual(manifest["id"], "ai.branespace.core.models")
        self.assertEqual(manifest["entrypoints"], {})
        self.assertEqual(manifest["version"], "0.1.7")
        self.assertEqual(manifest["capabilities"]["provides"], [])
        self.assertEqual(manifest["capabilities"]["requires"], [])
        self.assertEqual(len(manifest["capabilities"]["contracts"]), 10)
        contracts = {
            contract["contract_id"]: contract for contract in manifest["capabilities"]["contracts"]
        }
        self.assertEqual(
            set(contracts),
            {
                "model.infer.v1",
                "model.infer.contextual.v1",
                "model.embed.v1",
                "model.embed.multimodal.v1",
                "model.infer.tools.v1",
                "model.infer.contextual_tools.v1",
                "model.infer.structured.v1",
                "model.infer.contextual_tools.v2",
                "model.infer.contextual_tools.v3",
                "model.infer.contextual_tools.v4",
            },
        )
        model_contract = contracts["model.infer.v1"]
        self.assertEqual(model_contract["contract_id"], "model.infer.v1")
        self.assertEqual(model_contract["capability_name"], "model.infer")
        self.assertEqual(
            model_contract["semantic_profile"]["profile_id"],
            "model.infer.semantics.v1",
        )
        self.assertEqual(
            model_contract["request_schema"]["schema_id"],
            "model.infer.request.v1",
        )
        self.assertEqual(
            model_contract["response_schema"]["schema_id"],
            "model.infer.response.v1",
        )
        contextual_contract = contracts["model.infer.contextual.v1"]
        self.assertEqual(contextual_contract["capability_name"], "model.infer")
        self.assertEqual(
            contextual_contract["semantic_profile"]["profile_id"],
            "model.infer.semantics.contextual.v1",
        )
        self.assertEqual(
            contextual_contract["request_schema"]["schema_id"],
            "model.infer.request.contextual.v1",
        )
        self.assertEqual(
            contextual_contract["response_schema"]["schema_id"],
            "model.infer.response.v1",
        )
        embedding_contract = contracts["model.embed.v1"]
        self.assertEqual(embedding_contract["capability_name"], "model.embed")
        self.assertEqual(
            embedding_contract["semantic_profile"]["profile_id"],
            "model.embed.semantics.v1",
        )
        self.assertEqual(
            embedding_contract["request_schema"]["schema_id"],
            "model.embed.request.v1",
        )
        self.assertEqual(
            embedding_contract["response_schema"]["schema_id"],
            "model.embed.response.v1",
        )
        multimodal_contract = contracts["model.embed.multimodal.v1"]
        self.assertEqual(multimodal_contract["capability_name"], "model.embed")
        self.assertEqual(
            multimodal_contract["semantic_profile"]["profile_id"],
            "model.embed.semantics.multimodal.v1",
        )
        self.assertEqual(
            multimodal_contract["request_schema"]["schema_id"],
            "model.embed.request.multimodal.v1",
        )
        self.assertEqual(
            multimodal_contract["response_schema"]["schema_id"],
            "model.embed.response.multimodal.v1",
        )
        for contract_id, semantics_id, request_id, response_id in (
            (
                "model.infer.tools.v1",
                "model.infer.semantics.tools.v1",
                "model.infer.request.tools.v1",
                "model.infer.response.tools.v1",
            ),
            (
                "model.infer.contextual_tools.v1",
                "model.infer.semantics.contextual_tools.v1",
                "model.infer.request.contextual_tools.v1",
                "model.infer.response.tools.v1",
            ),
            (
                "model.infer.structured.v1",
                "model.infer.semantics.structured.v1",
                "model.infer.request.structured.v1",
                "model.infer.response.structured.v1",
            ),
            (
                "model.infer.contextual_tools.v2",
                "model.infer.semantics.contextual_tools.v2",
                "model.infer.request.contextual_tools.v2",
                "model.infer.response.tools.v1",
            ),
            (
                "model.infer.contextual_tools.v3",
                "model.infer.semantics.contextual_tools.v3",
                "model.infer.request.contextual_tools.v3",
                "model.infer.response.tools.v1",
            ),
            (
                "model.infer.contextual_tools.v4",
                "model.infer.semantics.contextual_tools.v4",
                "model.infer.request.contextual_tools.v4",
                "model.infer.response.tools.v2",
            ),
        ):
            with self.subTest(contract_id=contract_id):
                contract = contracts[contract_id]
                self.assertEqual(contract["capability_name"], "model.infer")
                self.assertEqual(contract["semantic_profile"]["profile_id"], semantics_id)
                self.assertEqual(contract["request_schema"]["schema_id"], request_id)
                self.assertEqual(contract["response_schema"]["schema_id"], response_id)
        self.assertEqual(manifest["brane_types"], [])
        self.assertEqual(
            manifest["relation_types"],
            ["core.model_invocation.delegated_model_inference"],
        )
        self.assertEqual(manifest["event_types"], [])
        self.assertEqual(manifest["projections"], [])
        self.assertEqual(manifest["streams"], [])
        self.assertEqual(manifest["migrations"], [])
        self.assertEqual(manifest["settings_schema"], {})
        self.assertEqual(
            manifest["metadata_facet_schemas"],
            [
                {
                    "name": "model.infer.provider_metadata",
                    "schema_id": "model.infer.provider_metadata.v1",
                    "subject_type": "provider",
                    "schema": {
                        "type": "object",
                        "additionalProperties": False,
                        "description": (
                            "Source-only model inference provider metadata facet boundary. "
                            "It declares no accepted facet value fields yet."
                        ),
                    },
                },
            ],
        )

    def test_core_memory_manifest_is_contract_only_and_runtime_inert(self) -> None:
        manifest_path = PROJECT_ROOT / "plugins" / "core.memory" / "plugin.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        plugin_files = sorted(
            str(path.relative_to(manifest_path.parent))
            for path in manifest_path.parent.rglob("*")
            if path.is_file()
        )

        self.assertEqual(plugin_files, ["catalog.json", "plugin.json"])
        self.assertEqual(manifest["id"], "ai.branespace.core.memory")
        self.assertEqual(manifest["version"], "0.1.2")
        self.assertEqual(manifest["entrypoints"], {})
        self.assertEqual(manifest["capabilities"]["provides"], [])
        self.assertEqual(manifest["capabilities"]["requires"], [])
        self.assertEqual(
            [contract["contract_id"] for contract in manifest["capabilities"]["contracts"]],
            [
                "memory.observe.v1",
                "memory.recall.v1",
                "memory.revectorize.v1",
                "memory.items.query.v1",
                "memory.item.forget.v1",
            ],
        )
        self.assertEqual(manifest["brane_types"], [])
        self.assertEqual(manifest["relation_types"], [])
        self.assertEqual(manifest["event_types"], [])
        self.assertEqual(manifest["projections"], [])
        self.assertEqual(manifest["streams"], [])
        self.assertEqual(manifest["migrations"], [])
        self.assertEqual(manifest["settings_schema"], {})

    def test_core_artifacts_manifest_remains_source_only_artifact_contract_data(
        self,
    ) -> None:
        manifest_path = PROJECT_ROOT / "plugins" / "core.artifacts" / "plugin.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        plugin_files = sorted(
            str(path.relative_to(manifest_path.parent))
            for path in manifest_path.parent.rglob("*")
            if path.is_file()
        )

        self.assertEqual(plugin_files, ["catalog.json", "plugin.json"])
        self.assertEqual(manifest["id"], "ai.branespace.core.artifacts")
        self.assertEqual(manifest["entrypoints"], {})
        self.assertEqual(manifest["capabilities"], {"provides": [], "requires": []})
        self.assertEqual(
            manifest["brane_types"],
            [
                "core.artifact",
                "core.artifact.version",
            ],
        )
        self.assertEqual(
            manifest["relation_types"],
            [
                "core.artifact.has_version",
                "core.artifact.has_content_object",
            ],
        )
        self.assertEqual(manifest["event_types"], [])
        self.assertEqual(manifest["projections"], [])
        self.assertEqual(manifest["streams"], [])
        self.assertEqual(manifest["migrations"], [])
        self.assertEqual(manifest["settings_schema"], {})

    def test_core_conversations_manifest_remains_source_only_conversation_contract_data(
        self,
    ) -> None:
        manifest_path = PROJECT_ROOT / "plugins" / "core.conversations" / "plugin.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        plugin_files = sorted(
            str(path.relative_to(manifest_path.parent))
            for path in manifest_path.parent.rglob("*")
            if path.is_file()
        )

        self.assertEqual(plugin_files, ["catalog.json", "plugin.json"])
        self.assertEqual(
            sorted(manifest),
            [
                "brane_types",
                "capabilities",
                "entrypoints",
                "event_types",
                "id",
                "migrations",
                "name",
                "projections",
                "relation_types",
                "relevance_routes",
                "semantic_facets",
                "settings_schema",
                "streams",
                "type",
                "version",
            ],
        )
        self.assertEqual(manifest["id"], "ai.branespace.core.conversations")
        self.assertEqual(manifest["name"], "Core Conversations")
        self.assertEqual(manifest["version"], "0.2.6")
        self.assertEqual(manifest["type"], "feature")
        self.assertEqual(manifest["entrypoints"], {})
        self.assertEqual(set(manifest["capabilities"]), {"provides", "requires", "contracts"})
        self.assertEqual(manifest["capabilities"]["provides"], [])
        self.assertEqual(manifest["capabilities"]["requires"], [])
        self.assertEqual(
            [c["contract_id"] for c in manifest["capabilities"]["contracts"]],
            [
                "channel.inspect.v1",
                "channel.receive_text.v1",
                "channel.send_text.v1",
                "channel.setup.inspect.v1",
                "channel.setup.action.v1",
            ],
        )
        self.assertEqual(
            manifest["brane_types"],
            [
                "core.conversation.routing_attempt.v1",
                "core.conversation",
                "core.message",
                "core.conversation.turn",
                "channel.route",
                "channel.admission",
                "channel.delivery",
                "channel.control",
                "channel.review",
            ],
        )
        self.assertEqual(
            manifest["relation_types"],
            [
                "core.conversation.routing_attempt.conversation",
                "core.conversation.routing_attempt.turn",
                "core.conversation.has_message",
                "core.message.has_content_object",
                "core.message.used_as_model_invocation_input",
                "core.message.generated_by_model_invocation",
                "core.conversations.local_main_conversation",
                "core.message.authored_by",
                "core.message.generated_by_capability_invocation",
                "core.model_invocation.requested_capability_invocation",
                "core.conversation.has_turn",
                "core.conversation.turn.submitted_message",
                "core.conversation.turn.generated_message",
                "core.conversation.turn.executed_as_agent_run",
                "core.message.generated_by_agent_run",
                "core.conversation.turn.input_artifact_version",
                "core.conversation.turn.generated_artifact_version",
                "channel.conversation",
                "channel.profile",
                "channel.route",
                "channel.result",
                "channel.source",
                "core.conversation.turn.acquired_artifact_version",
            ],
        )
        self.assertEqual(
            manifest["event_types"],
            [
                "kernel.profile_routing.attempt.updated",
                "kernel.conversation.session.renamed",
                "kernel.conversation.session.archived",
                "kernel.conversation.session.restored",
                "kernel.conversation.session.deleted",
                "kernel.conversation.turn.accepted",
                "kernel.conversation.turn.dispatch_started",
                "kernel.conversation.turn.agent_run_bound",
                "kernel.conversation.turn.cancellation_requested",
                "kernel.conversation.turn.cancelled",
                "kernel.conversation.turn.context_selected",
                "kernel.conversation.turn.completed",
                "kernel.conversation.turn.failed",
                "kernel.conversation.turn.outcome_unknown",
                "kernel.remote_channel.recorded",
                "kernel.remote_channel.control_received",
                "kernel.conversation.turn.artifact_acquired",
                "kernel.conversation.turn.artifact_disclosure_admitted",
            ],
        )
        self.assertEqual(
            manifest["projections"],
            [
                "conversation_routing_attempts",
                "conversation_agent_turns",
                "conversation_agent_sessions",
                "conversation_agent_turn_attachments",
                "conversation_agent_session_content_deletions",
            ],
        )
        self.assertEqual(manifest["streams"], [])
        self.assertEqual(manifest["migrations"], [])
        self.assertEqual(manifest["settings_schema"], {})
        self.assertEqual(
            manifest["semantic_facets"],
            [
                {
                    "facet_id": "message.text",
                    "stable_brane_type": "core.message",
                    "version_brane_type": "core.message",
                    "has_version_relation_type": None,
                    "material_kind": "text",
                    "material_selector": "/text",
                    "representation_recipe_id": "message.text.v1",
                    "presentable_source_relation_type": "core.conversation.has_message",
                },
                *(
                    {
                        "facet_id": f"message.generated_image_{index + 1}",
                        "stable_brane_type": "core.message",
                        "version_brane_type": "core.message",
                        "has_version_relation_type": None,
                        "material_kind": "raster_image",
                        "material_selector": f"/output_artifacts/{index}",
                        "representation_recipe_id": "message.generated_image.original_static.v1",
                        "presentable_source_relation_type": "core.conversation.has_message",
                    }
                    for index in range(4)
                ),
            ],
        )
        self.assertEqual(
            manifest["relevance_routes"],
            [{"authority_mode_id": "local", "kind": "host_local_projection"}],
        )

    def test_core_context_assembly_manifest_remains_inert_stewardship_data(
        self,
    ) -> None:
        manifest_path = PROJECT_ROOT / "plugins" / "core.context_assembly" / "plugin.json"
        self.assertTrue(manifest_path.is_file())
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        plugin_files = sorted(
            str(path.relative_to(manifest_path.parent))
            for path in manifest_path.parent.rglob("*")
            if path.is_file()
        )
        self.assertEqual(plugin_files, ["catalog.json", "plugin.json"])
        self.assertEqual(
            sorted(manifest),
            [
                "brane_types",
                "capabilities",
                "entrypoints",
                "event_types",
                "id",
                "migrations",
                "name",
                "projections",
                "relation_types",
                "settings_schema",
                "streams",
                "type",
                "version",
            ],
        )
        self.assertEqual(manifest["id"], "ai.branespace.core.context_assembly")
        self.assertEqual(manifest["name"], "Core Context Assembly")
        self.assertEqual(manifest["version"], "0.2.0")
        self.assertEqual(manifest["type"], "feature")
        self.assertEqual(manifest["entrypoints"], {})
        capabilities = manifest["capabilities"]
        self.assertEqual(set(capabilities), {"contracts", "provides", "requires"})
        self.assertEqual(capabilities["provides"], [])
        self.assertEqual(capabilities["requires"], [])
        [contract] = capabilities["contracts"]
        self.assertEqual(contract["capability_name"], "context.compact")
        self.assertEqual(contract["contract_id"], "context.compact.v1")
        self.assertEqual(contract["semantic_profile"]["profile_id"], "context.compact.semantics.v1")
        self.assertEqual(contract["request_schema"]["schema_id"], "context.compact.request.v1")
        self.assertEqual(contract["response_schema"]["schema_id"], "context.compact.response.v1")
        self.assertEqual(manifest["brane_types"], [])
        self.assertEqual(manifest["relation_types"], [])
        self.assertEqual(manifest["event_types"], [])
        self.assertEqual(manifest["projections"], [])
        self.assertEqual(manifest["streams"], [])
        self.assertEqual(manifest["migrations"], [])
        self.assertEqual(manifest["settings_schema"], {})
