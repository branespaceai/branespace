from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agent_run_composition_presets import (
    create_agent_run_composition_preset,
    list_agent_run_composition_presets,
    set_default_agent_run_composition_preset,
)
from branespace.app.services.model_embedding_target_presets import (
    ModelEmbeddingTargetPresetCommandConflict,
    create_model_embedding_target_preset,
    delete_model_embedding_target_preset,
    inspect_model_embedding_target_preset_availability,
    list_model_embedding_target_presets,
    replace_model_embedding_target_preset,
    set_default_model_embedding_target_preset,
)
from branespace.app.services.model_embedding_target_presets.dtos import (
    ModelEmbeddingTargetPresetResult,
)
from branespace.app.services.models.provider_options import (
    MODEL_PROVIDER_OPTION_INSPECTION_AVAILABLE,
    ModelProviderOption,
    ModelProviderOptionInspection,
)
from branespace.app.services.plugin_runtime import PluginRuntimeLoadingResult
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    ModelEmbeddingVectorSpace,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
)

PRESET_ID = "embed_preset_00000000000000000000000000000001"
INFERENCE_PRESET_ID = "preset_00000000000000000000000000000001"
OPENAI_PROVIDER = "ai.branespace.provider.openai.embedding"
OPENAI_PLUGIN = "ai.branespace.provider.openai"
ENTERPRISE_PROVIDER = "com.example.enterprise.embedding"
ENTERPRISE_PLUGIN = "com.example.enterprise.provider"


class ModelEmbeddingTargetPresetTests(unittest.TestCase):
    def test_inference_and_embedding_defaults_coexist_without_provider_coupling(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(home)
            inference = create_agent_run_composition_preset(
                home=home,
                display_name="OpenAI inference",
                agent_provider_id="ai.branespace.agent.single_move.default",
                agent_provider_plugin_id="ai.branespace.agent.single_move",
                model_provider_id="ai.branespace.provider.openai.default",
                model_provider_plugin_id="ai.branespace.provider.openai",
                model_id="gpt-5-mini",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                preset_id_factory=lambda: INFERENCE_PRESET_ID,
            ).preset
            embedding = create_model_embedding_target_preset(
                home=home,
                display_name="Self-hosted embeddings",
                embedding_provider_id="ai.branespace.provider.ollama.embedding",
                embedding_provider_plugin_id="ai.branespace.provider.ollama",
                embedding_model_id="pplx-embed-context-v1-4B",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                preset_id_factory=lambda: PRESET_ID,
            ).preset

            set_default_agent_run_composition_preset(
                home=home,
                preset_id=inference.preset_id,
                expected_revision=inference.revision,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            set_default_model_embedding_target_preset(
                home=home,
                preset_id=embedding.preset_id,
                expected_revision=embedding.revision,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            inference_result = list_agent_run_composition_presets(home=home)
            embedding_result = list_model_embedding_target_presets(home=home)

        assert inference_result.default is not None
        assert embedding_result.default is not None
        self.assertEqual(inference_result.default.preset_id, INFERENCE_PRESET_ID)
        self.assertEqual(embedding_result.default.preset_id, PRESET_ID)
        self.assertEqual(
            inference_result.presets[0].model_provider_id,
            "ai.branespace.provider.openai.default",
        )
        self.assertEqual(
            embedding_result.presets[0].embedding_provider_id,
            "ai.branespace.provider.ollama.embedding",
        )

    def test_event_first_cas_default_and_tombstone_are_family_specific(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(home)
            created = create_model_embedding_target_preset(
                home=home,
                display_name="Cloud embeddings",
                embedding_provider_id=OPENAI_PROVIDER,
                embedding_provider_plugin_id=OPENAI_PLUGIN,
                embedding_model_id="text-embedding-3-small",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                preset_id_factory=lambda: PRESET_ID,
            ).preset

            with self.assertRaises(ModelEmbeddingTargetPresetCommandConflict):
                replace_model_embedding_target_preset(
                    home=home,
                    preset_id=PRESET_ID,
                    expected_revision="rev_00000000000000000000000000000000",
                    display_name="Organization embeddings",
                    embedding_provider_id=ENTERPRISE_PROVIDER,
                    embedding_provider_plugin_id=ENTERPRISE_PLUGIN,
                    embedding_model_id="org-embed-v1",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )

            replaced = replace_model_embedding_target_preset(
                home=home,
                preset_id=PRESET_ID,
                expected_revision=created.revision,
                display_name="Organization embeddings",
                embedding_provider_id=ENTERPRISE_PROVIDER,
                embedding_provider_plugin_id=ENTERPRISE_PLUGIN,
                embedding_model_id="org-embed-v1",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            ).preset
            selected = set_default_model_embedding_target_preset(
                home=home,
                preset_id=PRESET_ID,
                expected_revision=replaced.revision,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            self.assertTrue(selected.changed)
            listed = list_model_embedding_target_presets(home=home)
            self.assertEqual(listed.default.preset_revision, replaced.revision)
            self.assertEqual(listed.presets, (replaced,))

            deleted = delete_model_embedding_target_preset(
                home=home,
                preset_id=PRESET_ID,
                expected_revision=replaced.revision,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            ).preset
            empty = list_model_embedding_target_presets(home=home)
            with closing(connect_database(database_path(home))) as connection:
                events = SQLiteEventStore(connection).list_events()
                agent_preset_count = connection.execute(
                    "SELECT count(*) FROM agent_run_model_only_composition_presets"
                ).fetchone()[0]

        self.assertEqual(deleted.status, "deleted")
        self.assertEqual(empty.presets, ())
        self.assertIsNone(empty.default)
        self.assertEqual(agent_preset_count, 0)
        self.assertEqual(
            [event.event_type for event in events],
            [
                "kernel.model.embedding_target_preset.created",
                "kernel.model.embedding_target_preset.replaced",
                "kernel.model.embedding_target_preset.default_set",
                "kernel.model.embedding_target_preset.default_cleared",
                "kernel.model.embedding_target_preset.deleted",
            ],
        )
        serialized_payloads = repr([event.payload for event in events]).lower()
        for forbidden in ("api_key", "secret_value", "credential", "authorization"):
            self.assertNotIn(forbidden, serialized_payloads)

    def test_any_exact_model_embed_plugin_resolves_a_transient_vector_space(self) -> None:
        descriptor = ActiveCapabilityProviderDescriptor(
            provider_id=ENTERPRISE_PROVIDER,
            provider_plugin_id=ENTERPRISE_PLUGIN,
            capability_name=MODEL_EMBED_CAPABILITY_NAME,
            risk_class=RiskClass.HIGH,
        )
        registry = ActiveCapabilityRegistry.from_descriptors(
            active_plugins=(ActivePluginDescriptor(ENTERPRISE_PLUGIN),),
            providers=(descriptor,),
        )
        registry.seal()
        runtime = PluginRuntimeLoadingResult(
            plugin_results=(),
            active_capabilities=registry,
        )
        vector_space = ModelEmbeddingVectorSpace.from_parts(
            provider_id=ENTERPRISE_PROVIDER,
            provider_plugin_id=ENTERPRISE_PLUGIN,
            provider_artifact_digest="sha256:" + "a" * 64,
            model_id="org-embed-v1",
            revision_kind="immutable",
            revision_id="org-release-1",
            dimensions=1_024,
            query_preprocessing_id="org.query.v1",
            document_preprocessing_id="org.document.v1",
            normalization="unit_l2",
        )
        option = ModelProviderOption(
            schema_id="model.provider_options.v1",
            provider_id=ENTERPRISE_PROVIDER,
            provider_plugin_id=ENTERPRISE_PLUGIN,
            capability_name=MODEL_EMBED_CAPABILITY_NAME,
            provider_class="local_runtime",
            data_egress_class="local_process",
            connection_type_id=None,
            provider_artifact_digest="sha256:" + "a" * 64,
            model_id="org-embed-v1",
            availability="available",
            vector_space=vector_space,
        )
        inspection = ModelProviderOptionInspection(
            state=MODEL_PROVIDER_OPTION_INSPECTION_AVAILABLE,
            option=option,
        )
        preset = ModelEmbeddingTargetPresetResult(
            family="model.embedding_target_preset.v1",
            preset_id=PRESET_ID,
            display_name="Organization embeddings",
            embedding_provider_id=ENTERPRISE_PROVIDER,
            embedding_provider_plugin_id=ENTERPRISE_PLUGIN,
            embedding_model_id="org-embed-v1",
            revision="rev_00000000000000000000000000000001",
            status="active",
            created_at="2026-08-20T00:00:00.000Z",
            updated_at="2026-08-20T00:00:00.000Z",
            deleted_at=None,
        )

        with patch(
            "branespace.app.services.model_embedding_target_presets.availability."
            "inspect_model_provider_option",
            return_value=inspection,
        ):
            availability = inspect_model_embedding_target_preset_availability(
                preset,
                home=None,
                plugin_source_roots=(),
                runtime_snapshot=runtime,
            )

        self.assertEqual(availability.state, "available")
        self.assertEqual(
            availability.resolved_vector_space_digest,
            vector_space.digest,
        )


if __name__ == "__main__":
    unittest.main()
