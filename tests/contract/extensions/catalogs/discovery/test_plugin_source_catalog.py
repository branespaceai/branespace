from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from branespace.app.runtime.plugins.sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.kernel.services.capabilities.catalog import CapabilityCatalog
from branespace.kernel.services.capabilities.registry import ActiveCapabilityRegistry
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
)
from branespace.kernel.services.extensions.plugins.contract_catalog import (
    DeclaredPluginContractCatalog,
    PluginContractKind,
)
from branespace.kernel.services.extensions.plugins.metadata_facet_schema_catalog import (
    DeclaredPluginMetadataFacetSchemaCatalog,
)
from branespace.kernel.services.extensions.plugins.settings_schema_catalog import (
    DeclaredPluginSettingsSchemaCatalog,
)
from branespace.kernel.services.extensions.plugins.source_catalog import PluginLifecycleState
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

CORE_MEMORY_PLUGIN_ID = "ai.branespace.core.memory"
CORE_MODELS_PLUGIN_ID = "ai.branespace.core.models"
MODEL_EMBED_CAPABILITY = "model.embed"
MODEL_INFER_CAPABILITY = "model.infer"
MEMORY_CAPABILITIES = (
    "memory.item.forget",
    "memory.items.query",
    "memory.observe",
    "memory.recall",
    "memory.revectorize",
)
CORE_MODEL_PROVIDER_METADATA_FACET_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "description": (
        "Source-only model inference provider metadata facet boundary. "
        "It declares no accepted facet value fields yet."
    ),
}
CORE_CONTEXT_ASSEMBLY_PLUGIN_ID = "ai.branespace.core.context_assembly"
CORE_CONTEXT_ASSEMBLY_CAPABILITIES = (
    "context.contributor",
    "context.filter",
    "context.scorer",
    "context.ranker",
    "context.packer",
    "context.compactor",
    "context.composer",
    "context.auditor",
)
CORE_ARTIFACTS_PLUGIN_ID = "ai.branespace.core.artifacts"
CORE_ARTIFACT_BRANE_TYPE = "core.artifact"
CORE_ARTIFACT_VERSION_BRANE_TYPE = "core.artifact.version"
CORE_ARTIFACT_HAS_VERSION_RELATION_TYPE = "core.artifact.has_version"
CORE_ARTIFACT_HAS_CONTENT_OBJECT_RELATION_TYPE = "core.artifact.has_content_object"
CORE_CONVERSATIONS_PLUGIN_ID = "ai.branespace.core.conversations"
CORE_CONVERSATION_BRANE_TYPE = "core.conversation"
CORE_MESSAGE_BRANE_TYPE = "core.message"
CORE_CONVERSATION_TURN_BRANE_TYPE = "core.conversation.turn"
CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE = "core.conversation.has_message"
CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE = "core.message.has_content_object"
CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE = (
    "core.message.used_as_model_invocation_input"
)
CORE_MESSAGE_GENERATED_BY_MODEL_INVOCATION_RELATION_TYPE = (
    "core.message.generated_by_model_invocation"
)
CORE_CONVERSATIONS_LOCAL_MAIN_CONVERSATION_RELATION_TYPE = (
    "core.conversations.local_main_conversation"
)
CORE_MESSAGE_AUTHORED_BY_RELATION_TYPE = "core.message.authored_by"
CORE_MESSAGE_GENERATED_BY_CAPABILITY_INVOCATION_RELATION_TYPE = (
    "core.message.generated_by_capability_invocation"
)
CORE_MODEL_INVOCATION_REQUESTED_CAPABILITY_INVOCATION_RELATION_TYPE = (
    "core.model_invocation.requested_capability_invocation"
)
CORE_CONVERSATION_TURN_RELATION_TYPES = (
    "core.conversation.has_turn",
    "core.conversation.turn.submitted_message",
    "core.conversation.turn.generated_message",
    "core.conversation.turn.executed_as_agent_run",
    "core.message.generated_by_agent_run",
    "core.conversation.turn.input_artifact_version",
    "core.conversation.turn.generated_artifact_version",
)
CORE_CONVERSATION_EVENT_TYPES = (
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
)
CORE_CONVERSATION_PROJECTIONS = (
    "conversation_agent_turns",
    "conversation_agent_sessions",
    "conversation_agent_turn_attachments",
    "conversation_agent_session_content_deletions",
)
CORE_MODEL_INVOCATION_DELEGATED_MODEL_INFERENCE_RELATION_TYPE = (
    "core.model_invocation.delegated_model_inference"
)
CORE_SETTINGS_SOURCE_ONLY_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "description": (
        "Source-only Core Settings schema boundary. It declares no accepted setting keys yet."
    ),
}


class PluginSourceCatalogTests(unittest.TestCase):
    def test_source_record_is_source_discovered_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir) / "plugins"
            write_manifest(
                root / "core.settings" / "plugin.json",
                plugin_id="ai.branespace.core.settings",
            )

            discovery = discover_source_plugins([root])

        self.assertEqual(discovery.errors, ())
        self.assertEqual(discovery.conflicts, ())
        self.assertEqual(len(discovery.records), 1)
        record = discovery.records[0]
        self.assertEqual(record.manifest.id, "ai.branespace.core.settings")
        self.assertEqual(
            record.lifecycle_states,
            frozenset({PluginLifecycleState.SOURCE_DISCOVERED}),
        )
        self.assertNotIn(PluginLifecycleState.INSTALLED, record.lifecycle_states)
        self.assertNotIn(PluginLifecycleState.ENABLED, record.lifecycle_states)
        self.assertNotIn(PluginLifecycleState.ACTIVATED, record.lifecycle_states)
        self.assertNotIn(PluginLifecycleState.RUNTIME_LOADED, record.lifecycle_states)

    def test_discovery_uses_only_explicit_source_roots(self) -> None:
        discovery = discover_source_plugins([])

        self.assertEqual(discovery.records, ())
        self.assertEqual(discovery.errors, ())
        self.assertEqual(discovery.conflicts, ())

    def test_discovery_reads_root_child_plugin_json_only_in_sorted_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            first_root = Path(tmpdir) / "b_root"
            second_root = Path(tmpdir) / "a_root"
            write_manifest(first_root / "z.plugin" / "plugin.json", plugin_id="ai.branespace.z")
            write_manifest(first_root / "a.plugin" / "plugin.json", plugin_id="ai.branespace.a")
            write_manifest(second_root / "m.plugin" / "plugin.json", plugin_id="ai.branespace.m")
            write_manifest(
                second_root / "nested" / "deeper" / "ignored.plugin" / "plugin.json",
                plugin_id="ai.branespace.ignored",
            )

            discovery = discover_source_plugins([first_root, second_root])

        self.assertEqual(discovery.errors, ())
        self.assertEqual(discovery.conflicts, ())
        self.assertEqual(
            [record.manifest.id for record in discovery.records],
            ["ai.branespace.m", "ai.branespace.a", "ai.branespace.z"],
        )

    def test_discovery_uses_canonical_filesystem_identity_for_equivalent_roots(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir) / "plugins"
            manifest_path = root / "fixture.plugin" / "plugin.json"
            write_manifest(
                manifest_path,
                plugin_id="ai.branespace.fixture.canonical_source",
            )
            relative_root = Path(os.path.relpath(root, Path.cwd()))

            discovery = discover_source_plugins((relative_root, root))

        self.assertEqual(discovery.errors, ())
        self.assertEqual(discovery.conflicts, ())
        self.assertEqual(len(discovery.records), 1)
        self.assertEqual(discovery.records[0].source_root, str(root.resolve()))
        self.assertEqual(
            discovery.records[0].manifest_path,
            str(manifest_path.resolve()),
        )

    def test_discovery_rejects_manifest_symlink_that_escapes_explicit_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            root = base / "plugins"
            external_manifest = base / "external" / "plugin.json"
            write_manifest(
                external_manifest,
                plugin_id="ai.branespace.fixture.outside_source_root",
            )
            linked_plugin_dir = root / "linked.plugin"
            linked_plugin_dir.parent.mkdir(parents=True)
            linked_plugin_dir.symlink_to(external_manifest.parent, target_is_directory=True)

            discovery = discover_source_plugins((root,))

        self.assertEqual(discovery.records, ())
        self.assertEqual(discovery.conflicts, ())
        self.assertEqual(len(discovery.errors), 1)
        self.assertIn("resolves outside source root", discovery.errors[0].message)

    def test_invalid_manifests_are_collected_as_clean_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir) / "plugins"
            invalid_manifest = root / "broken.plugin" / "plugin.json"
            invalid_manifest.parent.mkdir(parents=True)
            invalid_manifest.write_text("[]", encoding="utf-8")

            discovery = discover_source_plugins([root])

        self.assertEqual(discovery.records, ())
        self.assertEqual(discovery.conflicts, ())
        self.assertEqual(len(discovery.errors), 1)
        self.assertEqual(
            discovery.errors[0].manifest_path,
            str(invalid_manifest.resolve()),
        )
        self.assertIn("plugin manifest must be a JSON object", discovery.errors[0].message)

    def test_duplicate_canonical_ids_are_collected_as_conflicts(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir) / "plugins"
            write_manifest(
                root / "one.plugin" / "plugin.json",
                plugin_id="ai.branespace.duplicate",
            )
            write_manifest(
                root / "two.plugin" / "plugin.json",
                plugin_id="ai.branespace.duplicate",
            )

            discovery = discover_source_plugins([root])

        self.assertEqual(discovery.records, ())
        self.assertEqual(discovery.errors, ())
        self.assertEqual(len(discovery.conflicts), 1)
        self.assertEqual(discovery.conflicts[0].canonical_id, "ai.branespace.duplicate")
        self.assertEqual(len(discovery.conflicts[0].manifest_paths), 2)

    def test_source_discovery_does_not_import_runtime_entrypoints(self) -> None:
        module_name = "fixture_runtime_should_not_import"
        sys.modules.pop(module_name, None)
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir) / "plugins"
            runtime_module = Path(tmpdir) / f"{module_name}.py"
            runtime_module.write_text(
                "raise AssertionError('runtime imported')\n", encoding="utf-8"
            )
            write_manifest(
                root / "runtime.plugin" / "plugin.json",
                plugin_id="ai.branespace.runtime_fixture",
                entrypoints={"python": f"{module_name}:Plugin"},
            )
            sys.path.insert(0, tmpdir)
            try:
                discovery = discover_source_plugins([root])
            finally:
                sys.path.remove(tmpdir)

        self.assertEqual(discovery.errors, ())
        self.assertEqual(discovery.conflicts, ())
        self.assertEqual(
            [record.manifest.id for record in discovery.records],
            ["ai.branespace.runtime_fixture"],
        )
        self.assertNotIn(module_name, sys.modules)

    def test_activation_candidate_revalidates_source_manifest_for_activation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir) / "plugins"
            write_manifest(
                root / "source_only.plugin" / "plugin.json",
                plugin_id="ai.branespace.source_only",
                entrypoints={},
            )

            discovery = discover_source_plugins([root])
            candidates = discover_activation_manifest_candidates(discovery)

        self.assertEqual(discovery.errors, ())
        self.assertEqual(discovery.conflicts, ())
        self.assertEqual(len(candidates), 1)
        candidate = candidates[0]
        self.assertEqual(candidate.plugin_id, "ai.branespace.source_only")
        self.assertIsNone(candidate.manifest)
        self.assertIsNotNone(candidate.validation_error)
        self.assertIn("entrypoints must not be empty", candidate.validation_error)

    def test_activation_candidate_does_not_import_runtime_entrypoint(self) -> None:
        module_name = "fixture_activation_runtime_should_not_import"
        sys.modules.pop(module_name, None)
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir) / "plugins"
            runtime_module = Path(tmpdir) / f"{module_name}.py"
            runtime_module.write_text(
                "raise AssertionError('runtime imported')\n", encoding="utf-8"
            )
            write_manifest(
                root / "runtime.plugin" / "plugin.json",
                plugin_id="ai.branespace.activation_runtime_fixture",
                entrypoints={"python": f"{module_name}:Plugin"},
            )
            sys.path.insert(0, tmpdir)
            try:
                discovery = discover_source_plugins([root])
                candidates = discover_activation_manifest_candidates(discovery)
            finally:
                sys.path.remove(tmpdir)

        self.assertEqual(discovery.errors, ())
        self.assertEqual(discovery.conflicts, ())
        self.assertEqual(len(candidates), 1)
        candidate = candidates[0]
        self.assertEqual(candidate.plugin_id, "ai.branespace.activation_runtime_fixture")
        self.assertIsNotNone(candidate.manifest)
        self.assertIsNone(candidate.validation_error)
        self.assertNotIn(module_name, sys.modules)

    def test_activation_candidate_reports_missing_declared_migration_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir) / "plugins"
            manifest_path = root / "migrating.plugin" / "plugin.json"
            write_manifest(
                manifest_path,
                plugin_id="ai.branespace.migrating",
                entrypoints={"python": "fixture_runtime:Plugin"},
                migrations=("migrations/001_init.sql",),
            )

            discovery = discover_source_plugins([root])
            candidates = discover_activation_manifest_candidates(discovery)

        self.assertEqual(discovery.errors, ())
        self.assertEqual(discovery.conflicts, ())
        self.assertEqual(len(candidates), 1)
        candidate = candidates[0]
        self.assertIsNotNone(candidate.manifest)
        self.assertIsNone(candidate.validation_error)
        self.assertEqual(
            candidate.missing_migration_paths,
            (str((manifest_path.parent / "migrations" / "001_init.sql").resolve()),),
        )

    def test_activation_candidate_accepts_existing_declared_migration_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir) / "plugins"
            manifest_path = root / "migrating.plugin" / "plugin.json"
            migration_path = manifest_path.parent / "migrations" / "001_init.sql"
            migration_path.parent.mkdir(parents=True)
            migration_path.write_text("-- migration placeholder\n", encoding="utf-8")
            write_manifest(
                manifest_path,
                plugin_id="ai.branespace.migrating",
                entrypoints={"python": "fixture_runtime:Plugin"},
                migrations=("migrations/001_init.sql",),
            )

            discovery = discover_source_plugins([root])
            candidates = discover_activation_manifest_candidates(discovery)

        self.assertEqual(discovery.errors, ())
        self.assertEqual(discovery.conflicts, ())
        self.assertEqual(len(candidates), 1)
        candidate = candidates[0]
        self.assertIsNotNone(candidate.manifest)
        self.assertIsNone(candidate.validation_error)
        self.assertEqual(candidate.missing_migration_paths, ())

    def test_declared_source_capabilities_are_not_active_providers(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir) / "plugins"
            write_manifest(
                root / "fake.plugin" / "plugin.json",
                plugin_id="ai.branespace.fixture.fake",
                provides=("fixture.fake.run",),
            )

            discovery = discover_source_plugins([root])

        active_registry = ActiveCapabilityRegistry()
        self.assertEqual(
            discovery.records[0].manifest.capabilities.provides[0].name,
            "fixture.fake.run",
        )
        self.assertEqual(active_registry.providers_for("fixture.fake.run"), ())

    def test_repository_core_settings_manifest_is_source_discoverable(self) -> None:
        discovery = discover_source_plugins([PROJECT_ROOT / "plugins"])

        discovered_ids = {record.manifest.id for record in discovery.records}

        self.assertIn("ai.branespace.core.settings", discovered_ids)
        self.assertEqual(discovery.errors, ())
        self.assertEqual(discovery.conflicts, ())

    def test_repository_core_settings_declares_source_only_settings_schema(
        self,
    ) -> None:
        discovery = discover_source_plugins([PROJECT_ROOT / "plugins"])

        records_by_id = {record.manifest.id: record for record in discovery.records}
        manifest = records_by_id["ai.branespace.core.settings"].manifest
        settings_catalog = DeclaredPluginSettingsSchemaCatalog.from_manifests(
            [manifest],
        )

        self.assertEqual(discovery.errors, ())
        self.assertEqual(discovery.conflicts, ())
        self.assertEqual(manifest.entrypoints, {})
        self.assertEqual(manifest.capabilities.provides, ())
        self.assertEqual(manifest.capabilities.requires, ())
        self.assertEqual(manifest.brane_types, ())
        self.assertEqual(manifest.relation_types, ())
        self.assertEqual(manifest.event_types, ())
        self.assertEqual(manifest.projections, ())
        self.assertEqual(manifest.streams, ())
        self.assertEqual(manifest.migrations, ())
        self.assertEqual(manifest.settings_schema, CORE_SETTINGS_SOURCE_ONLY_SCHEMA)
        self.assertEqual(settings_catalog.count(), 1)
        self.assertEqual(
            [(schema.plugin_id, schema.schema) for schema in settings_catalog.schemas()],
            [
                (
                    "ai.branespace.core.settings",
                    CORE_SETTINGS_SOURCE_ONLY_SCHEMA,
                ),
            ],
        )

    def test_repository_core_models_declares_source_only_model_contracts(
        self,
    ) -> None:
        discovery = discover_source_plugins([PROJECT_ROOT / "plugins"])

        records_by_id = {record.manifest.id: record for record in discovery.records}

        self.assertEqual(discovery.errors, ())
        self.assertEqual(discovery.conflicts, ())
        self.assertIn(CORE_MODELS_PLUGIN_ID, records_by_id)
        manifest = records_by_id[CORE_MODELS_PLUGIN_ID].manifest
        capability_catalog = CapabilityCatalog.from_manifests([manifest])
        capability_contract_catalog = DeclaredCapabilityContractCatalog.from_source_records(
            [records_by_id[CORE_MODELS_PLUGIN_ID]]
        )
        metadata_facet_catalog = DeclaredPluginMetadataFacetSchemaCatalog.from_manifests(
            [manifest],
        )
        active_registry = ActiveCapabilityRegistry()

        self.assertEqual(manifest.entrypoints, {})
        self.assertEqual(manifest.capabilities.provides, ())
        self.assertEqual(len(manifest.capabilities.contracts), 9)
        self.assertEqual(
            tuple(contract.contract_id for contract in manifest.capabilities.contracts),
            (
                "model.infer.v1",
                "model.infer.contextual.v1",
                "model.embed.v1",
                "model.embed.multimodal.v1",
                "model.infer.tools.v1",
                "model.infer.contextual_tools.v1",
                "model.infer.structured.v1",
                "model.infer.contextual_tools.v2",
                "model.infer.contextual_tools.v3",
            ),
        )
        self.assertEqual(manifest.capabilities.requires, ())
        self.assertEqual(manifest.brane_types, ())
        self.assertEqual(
            manifest.relation_types,
            (CORE_MODEL_INVOCATION_DELEGATED_MODEL_INFERENCE_RELATION_TYPE,),
        )
        self.assertEqual(manifest.event_types, ())
        self.assertEqual(manifest.projections, ())
        self.assertEqual(manifest.streams, ())
        self.assertEqual(manifest.migrations, ())
        self.assertEqual(manifest.settings_schema, {})
        self.assertEqual(len(manifest.metadata_facet_schemas), 1)
        metadata_facet_schema = manifest.metadata_facet_schemas[0]
        self.assertEqual(metadata_facet_schema.name, "model.infer.provider_metadata")
        self.assertEqual(metadata_facet_schema.schema_id, "model.infer.provider_metadata.v1")
        self.assertEqual(metadata_facet_schema.subject_type, "provider")
        self.assertEqual(
            metadata_facet_schema.schema,
            CORE_MODEL_PROVIDER_METADATA_FACET_SCHEMA,
        )
        self.assertEqual(metadata_facet_catalog.count(), 1)
        self.assertEqual(
            [
                (
                    schema.plugin_id,
                    schema.name,
                    schema.schema_id,
                    schema.subject_type,
                    schema.schema,
                )
                for schema in metadata_facet_catalog.schemas()
            ],
            [
                (
                    CORE_MODELS_PLUGIN_ID,
                    "model.infer.provider_metadata",
                    "model.infer.provider_metadata.v1",
                    "provider",
                    CORE_MODEL_PROVIDER_METADATA_FACET_SCHEMA,
                ),
            ],
        )
        self.assertEqual(
            capability_catalog.providers_for(MODEL_INFER_CAPABILITY),
            (),
        )
        declarations = capability_catalog.provided_declarations_for(
            MODEL_INFER_CAPABILITY,
        )
        self.assertEqual(declarations, ())
        self.assertEqual(capability_contract_catalog.package_count(), 9)
        packages_by_id = {
            package.contract_id: package for package in capability_contract_catalog.packages()
        }
        self.assertEqual(
            packages_by_id["model.infer.v1"].contract_digest,
            "sha256:1ca2594b0557448aaaf948b2eda8f6a0c1e38de6715c4a36d4fbb58cf9118391",
        )
        self.assertEqual(active_registry.providers_for(MODEL_INFER_CAPABILITY), ())
        self.assertEqual(capability_catalog.providers_for(MODEL_EMBED_CAPABILITY), ())
        self.assertEqual(active_registry.providers_for(MODEL_EMBED_CAPABILITY), ())

    def test_repository_core_memory_declares_source_only_memory_contracts(self) -> None:
        discovery = discover_source_plugins([PROJECT_ROOT / "plugins"])
        records_by_id = {record.manifest.id: record for record in discovery.records}

        self.assertEqual(discovery.errors, ())
        self.assertEqual(discovery.conflicts, ())
        self.assertIn(CORE_MEMORY_PLUGIN_ID, records_by_id)
        record = records_by_id[CORE_MEMORY_PLUGIN_ID]
        manifest = record.manifest
        capability_catalog = CapabilityCatalog.from_manifests([manifest])
        contract_catalog = DeclaredCapabilityContractCatalog.from_source_records([record])
        active_registry = ActiveCapabilityRegistry()

        self.assertEqual(manifest.entrypoints, {})
        self.assertEqual(manifest.capabilities.provides, ())
        self.assertEqual(manifest.capabilities.requires, ())
        self.assertEqual(
            tuple(contract.contract_id for contract in manifest.capabilities.contracts),
            (
                "memory.observe.v1",
                "memory.recall.v1",
                "memory.revectorize.v1",
                "memory.items.query.v1",
                "memory.item.forget.v1",
            ),
        )
        self.assertEqual(manifest.brane_types, ())
        self.assertEqual(manifest.relation_types, ())
        self.assertEqual(manifest.event_types, ())
        self.assertEqual(manifest.projections, ())
        self.assertEqual(manifest.streams, ())
        self.assertEqual(manifest.migrations, ())
        self.assertEqual(manifest.settings_schema, {})
        self.assertEqual(contract_catalog.package_count(), 5)
        for capability_name in MEMORY_CAPABILITIES:
            with self.subTest(capability_name=capability_name):
                self.assertEqual(capability_catalog.providers_for(capability_name), ())
                self.assertEqual(active_registry.providers_for(capability_name), ())

    def test_repository_core_context_assembly_stays_inert_and_provider_free(
        self,
    ) -> None:
        discovery = discover_source_plugins([PROJECT_ROOT / "plugins"])

        records_by_id = {record.manifest.id: record for record in discovery.records}

        self.assertEqual(discovery.errors, ())
        self.assertEqual(discovery.conflicts, ())
        self.assertIn(CORE_CONTEXT_ASSEMBLY_PLUGIN_ID, records_by_id)
        manifest = records_by_id[CORE_CONTEXT_ASSEMBLY_PLUGIN_ID].manifest
        capability_catalog = CapabilityCatalog.from_manifests([manifest])
        active_registry = ActiveCapabilityRegistry()

        self.assertEqual(manifest.entrypoints, {})
        self.assertEqual(manifest.capabilities.provides, ())
        self.assertEqual(manifest.capabilities.requires, ())
        self.assertEqual(manifest.brane_types, ())
        self.assertEqual(manifest.relation_types, ())
        self.assertEqual(manifest.event_types, ())
        self.assertEqual(manifest.projections, ())
        self.assertEqual(manifest.streams, ())
        self.assertEqual(manifest.migrations, ())
        self.assertEqual(manifest.settings_schema, {})
        for capability_name in CORE_CONTEXT_ASSEMBLY_CAPABILITIES:
            with self.subTest(capability_name=capability_name):
                self.assertEqual(
                    capability_catalog.providers_for(capability_name),
                    (),
                )
                self.assertEqual(
                    capability_catalog.provided_declarations_for(capability_name),
                    (),
                )
                self.assertEqual(active_registry.providers_for(capability_name), ())

        governing_text = (
            PROJECT_ROOT
            / "docs"
            / "adr"
            / "decisions/conversations/ADR-095-conversation-stage-ownership-boundary.md"
        ).read_text(encoding="utf-8")
        normalized_governing_text = " ".join(governing_text.split())
        required_contract_terms = (
            "## Status Accepted",
            "plugin-owned, explicit, policy-gated, and operation-bound",
            "deterministic binding",
            "ai.branespace.core.context_assembly",
            "entrypoints = {}",
            "capabilities.provides = []",
            "capabilities.requires = []",
            "No static context-role names are authoritative",
        )
        for term in required_contract_terms:
            with self.subTest(governing_term=term):
                self.assertIn(term, normalized_governing_text)
        for capability_name in CORE_CONTEXT_ASSEMBLY_CAPABILITIES:
            with self.subTest(governing_capability_name=capability_name):
                self.assertNotIn(capability_name, governing_text)

    def test_repository_core_artifacts_declares_source_only_artifact_contracts(
        self,
    ) -> None:
        discovery = discover_source_plugins([PROJECT_ROOT / "plugins"])

        records_by_id = {record.manifest.id: record for record in discovery.records}

        self.assertEqual(discovery.errors, ())
        self.assertEqual(discovery.conflicts, ())
        self.assertIn(CORE_ARTIFACTS_PLUGIN_ID, records_by_id)
        manifest = records_by_id[CORE_ARTIFACTS_PLUGIN_ID].manifest
        contract_catalog = DeclaredPluginContractCatalog.from_manifests([manifest])

        self.assertEqual(manifest.entrypoints, {})
        self.assertEqual(manifest.capabilities.provides, ())
        self.assertEqual(manifest.capabilities.requires, ())
        self.assertEqual(
            manifest.brane_types,
            (
                CORE_ARTIFACT_BRANE_TYPE,
                CORE_ARTIFACT_VERSION_BRANE_TYPE,
            ),
        )
        self.assertEqual(
            manifest.relation_types,
            (
                CORE_ARTIFACT_HAS_VERSION_RELATION_TYPE,
                CORE_ARTIFACT_HAS_CONTENT_OBJECT_RELATION_TYPE,
            ),
        )
        self.assertEqual(manifest.event_types, ())
        self.assertEqual(manifest.projections, ())
        self.assertEqual(manifest.streams, ())
        self.assertEqual(manifest.migrations, ())
        self.assertEqual(manifest.settings_schema, {})
        self.assertEqual(
            [
                (declaration.kind, declaration.contract_name, declaration.plugin_id)
                for declaration in contract_catalog.declarations()
            ],
            [
                (
                    PluginContractKind.BRANE_TYPE,
                    CORE_ARTIFACT_BRANE_TYPE,
                    CORE_ARTIFACTS_PLUGIN_ID,
                ),
                (
                    PluginContractKind.BRANE_TYPE,
                    CORE_ARTIFACT_VERSION_BRANE_TYPE,
                    CORE_ARTIFACTS_PLUGIN_ID,
                ),
                (
                    PluginContractKind.RELATION_TYPE,
                    CORE_ARTIFACT_HAS_VERSION_RELATION_TYPE,
                    CORE_ARTIFACTS_PLUGIN_ID,
                ),
                (
                    PluginContractKind.RELATION_TYPE,
                    CORE_ARTIFACT_HAS_CONTENT_OBJECT_RELATION_TYPE,
                    CORE_ARTIFACTS_PLUGIN_ID,
                ),
            ],
        )
        self.assertEqual(contract_catalog.count_for_kind(PluginContractKind.BRANE_TYPE), 2)
        self.assertEqual(contract_catalog.count_for_kind(PluginContractKind.RELATION_TYPE), 2)
        for kind in (
            PluginContractKind.EVENT_TYPE,
            PluginContractKind.PROJECTION,
            PluginContractKind.STREAM,
        ):
            with self.subTest(kind=kind):
                self.assertEqual(contract_catalog.count_for_kind(kind), 0)

    def test_repository_core_conversations_declares_source_only_conversation_contracts(
        self,
    ) -> None:
        discovery = discover_source_plugins([PROJECT_ROOT / "plugins"])

        records_by_id = {record.manifest.id: record for record in discovery.records}

        self.assertEqual(discovery.errors, ())
        self.assertEqual(discovery.conflicts, ())
        self.assertIn(CORE_CONVERSATIONS_PLUGIN_ID, records_by_id)
        manifest = records_by_id[CORE_CONVERSATIONS_PLUGIN_ID].manifest
        contract_catalog = DeclaredPluginContractCatalog.from_manifests([manifest])

        self.assertEqual(manifest.entrypoints, {})
        self.assertEqual(manifest.capabilities.provides, ())
        self.assertEqual(manifest.capabilities.requires, ())
        self.assertEqual(
            manifest.brane_types,
            (
                CORE_CONVERSATION_BRANE_TYPE,
                CORE_MESSAGE_BRANE_TYPE,
                CORE_CONVERSATION_TURN_BRANE_TYPE,
            ),
        )
        self.assertEqual(
            manifest.relation_types,
            (
                CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
                CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
                CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,
                CORE_MESSAGE_GENERATED_BY_MODEL_INVOCATION_RELATION_TYPE,
                CORE_CONVERSATIONS_LOCAL_MAIN_CONVERSATION_RELATION_TYPE,
                CORE_MESSAGE_AUTHORED_BY_RELATION_TYPE,
                CORE_MESSAGE_GENERATED_BY_CAPABILITY_INVOCATION_RELATION_TYPE,
                CORE_MODEL_INVOCATION_REQUESTED_CAPABILITY_INVOCATION_RELATION_TYPE,
                *CORE_CONVERSATION_TURN_RELATION_TYPES,
            ),
        )
        self.assertEqual(manifest.event_types, CORE_CONVERSATION_EVENT_TYPES)
        self.assertEqual(manifest.projections, CORE_CONVERSATION_PROJECTIONS)
        self.assertEqual(manifest.streams, ())
        self.assertEqual(manifest.migrations, ())
        self.assertEqual(manifest.settings_schema, {})
        self.assertEqual(
            [
                (declaration.kind, declaration.contract_name, declaration.plugin_id)
                for declaration in contract_catalog.declarations()
            ],
            [
                (
                    PluginContractKind.BRANE_TYPE,
                    CORE_CONVERSATION_BRANE_TYPE,
                    CORE_CONVERSATIONS_PLUGIN_ID,
                ),
                (
                    PluginContractKind.BRANE_TYPE,
                    CORE_MESSAGE_BRANE_TYPE,
                    CORE_CONVERSATIONS_PLUGIN_ID,
                ),
                (
                    PluginContractKind.BRANE_TYPE,
                    CORE_CONVERSATION_TURN_BRANE_TYPE,
                    CORE_CONVERSATIONS_PLUGIN_ID,
                ),
                (
                    PluginContractKind.RELATION_TYPE,
                    CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
                    CORE_CONVERSATIONS_PLUGIN_ID,
                ),
                (
                    PluginContractKind.RELATION_TYPE,
                    CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
                    CORE_CONVERSATIONS_PLUGIN_ID,
                ),
                (
                    PluginContractKind.RELATION_TYPE,
                    CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,
                    CORE_CONVERSATIONS_PLUGIN_ID,
                ),
                (
                    PluginContractKind.RELATION_TYPE,
                    CORE_MESSAGE_GENERATED_BY_MODEL_INVOCATION_RELATION_TYPE,
                    CORE_CONVERSATIONS_PLUGIN_ID,
                ),
                (
                    PluginContractKind.RELATION_TYPE,
                    CORE_CONVERSATIONS_LOCAL_MAIN_CONVERSATION_RELATION_TYPE,
                    CORE_CONVERSATIONS_PLUGIN_ID,
                ),
                (
                    PluginContractKind.RELATION_TYPE,
                    CORE_MESSAGE_AUTHORED_BY_RELATION_TYPE,
                    CORE_CONVERSATIONS_PLUGIN_ID,
                ),
                (
                    PluginContractKind.RELATION_TYPE,
                    CORE_MESSAGE_GENERATED_BY_CAPABILITY_INVOCATION_RELATION_TYPE,
                    CORE_CONVERSATIONS_PLUGIN_ID,
                ),
                (
                    PluginContractKind.RELATION_TYPE,
                    CORE_MODEL_INVOCATION_REQUESTED_CAPABILITY_INVOCATION_RELATION_TYPE,
                    CORE_CONVERSATIONS_PLUGIN_ID,
                ),
                *[
                    (
                        PluginContractKind.RELATION_TYPE,
                        relation_type,
                        CORE_CONVERSATIONS_PLUGIN_ID,
                    )
                    for relation_type in CORE_CONVERSATION_TURN_RELATION_TYPES
                ],
                *[
                    (
                        PluginContractKind.EVENT_TYPE,
                        event_type,
                        CORE_CONVERSATIONS_PLUGIN_ID,
                    )
                    for event_type in CORE_CONVERSATION_EVENT_TYPES
                ],
                *[
                    (
                        PluginContractKind.PROJECTION,
                        projection,
                        CORE_CONVERSATIONS_PLUGIN_ID,
                    )
                    for projection in CORE_CONVERSATION_PROJECTIONS
                ],
            ],
        )
        self.assertEqual(contract_catalog.count_for_kind(PluginContractKind.BRANE_TYPE), 3)
        self.assertEqual(contract_catalog.count_for_kind(PluginContractKind.RELATION_TYPE), 15)
        self.assertEqual(
            contract_catalog.count_for_kind(PluginContractKind.EVENT_TYPE),
            len(CORE_CONVERSATION_EVENT_TYPES),
        )
        self.assertEqual(
            contract_catalog.count_for_kind(PluginContractKind.PROJECTION),
            len(CORE_CONVERSATION_PROJECTIONS),
        )
        self.assertEqual(contract_catalog.count_for_kind(PluginContractKind.STREAM), 0)


def write_manifest(
    path: Path,
    *,
    plugin_id: str,
    provides: tuple[str, ...] = (),
    entrypoints: dict[str, str] | None = None,
    migrations: tuple[str, ...] = (),
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "id": plugin_id,
                "name": plugin_id,
                "version": "0.1.0",
                "type": "feature",
                "entrypoints": entrypoints if entrypoints is not None else {},
                "capabilities": {
                    "provides": [
                        {"name": capability_name, "risk_class": "low"}
                        for capability_name in provides
                    ],
                    "requires": [],
                },
                "brane_types": [],
                "relation_types": [],
                "event_types": [],
                "projections": [],
                "streams": [],
                "migrations": list(migrations),
                "settings_schema": {},
            }
        ),
        encoding="utf-8",
    )


if __name__ == "__main__":
    unittest.main()
