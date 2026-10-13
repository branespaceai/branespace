from __future__ import annotations

import os
import tempfile
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.composition_presets import (
    create_agent_run_composition_preset,
    list_agent_run_composition_presets,
    set_default_agent_run_composition_preset,
)
from branespace.app.services.extensions.runtime import PluginRuntimeLoadingResult
from branespace.app.services.models.embedding_presets import (
    ModelEmbeddingTargetPresetCommandConflict,
    create_model_embedding_target_preset,
    delete_model_embedding_target_preset,
    inspect_model_embedding_target_preset_availability,
    list_model_embedding_target_presets,
    replace_model_embedding_target_preset,
    set_default_model_embedding_target_preset,
)
from branespace.app.services.models.embedding_presets.dtos import (
    ModelEmbeddingTargetPresetResult,
)
from branespace.app.services.models.provider_options import (
    MODEL_PROVIDER_OPTION_INSPECTION_AVAILABLE,
    ModelProviderOption,
    ModelProviderOptionInspection,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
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
from tests.integration.substrate.persistence import test_conversation_storage as _storage_base
from tests.integration.substrate.persistence import test_runtime_storage as _runtime_base
from tests.support.substrate.home import initialized_home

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
            home = initialized_home(Path(tmpdir))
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
            home = initialized_home(Path(tmpdir))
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
                events = tuple(
                    event
                    for event in SQLiteEventStore(connection).list_events()
                    if event.event_type.startswith("kernel.model.embedding_target_preset.")
                )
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
            "branespace.app.services.models.embedding_presets.availability."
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


class SelectedEmbeddingPresetContract:
    def create(self, *, provider=None, preset_id=PRESET_ID):
        return create_model_embedding_target_preset(
            home=self.home,
            storage_provider=self.provider if provider is None else provider,
            display_name="Selected embeddings",
            embedding_provider_id=OPENAI_PROVIDER,
            embedding_provider_plugin_id=OPENAI_PLUGIN,
            embedding_model_id="text-embedding-3-small",
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            preset_id_factory=lambda: preset_id,
        ).preset

    def test_selected_command_and_http_cas_default_tombstone_survive_reopen(self):
        from fastapi.testclient import TestClient

        from branespace.app.server.features.model_embedding_target_presets.composition import (
            AppModelEmbeddingTargetPresetEndpoint,
        )
        from branespace.app.services.models.embedding_presets import (
            ModelEmbeddingTargetPresetCommandError,
            get_model_embedding_target_preset,
        )
        from tests.integration.models.embedding import (
            test_http_model_embedding_target_presets as http,
        )

        created = self.create(provider=_FalseyProvider(self.provider))
        endpoint = AppModelEmbeddingTargetPresetEndpoint(
            app_home=self.home,
            storage_provider=self.provider,
            plugin_source_roots=(),
            runtime_snapshot=PluginRuntimeLoadingResult.empty(),
        )
        with (
            patch(
                "branespace.app.services.models.embedding_presets.storage.select_core_storage",
                side_effect=AssertionError("selected endpoint must not reselect local storage"),
            ),
            TestClient(http.route_app(endpoint)) as client,
        ):
            denied = client.put(
                f"{http.PATH}/{PRESET_ID}",
                headers=http.AUTHORIZATION,
                json={**http.document_body(), "expected_revision": "rev_" + "0" * 32},
            )
            self.assertEqual(denied.status_code, 409, denied.text)
            replaced = client.put(
                f"{http.PATH}/{PRESET_ID}",
                headers=http.AUTHORIZATION,
                json={**http.document_body(), "expected_revision": created.revision},
            )
            self.assertEqual(replaced.status_code, 200, replaced.text)
            current = replaced.json()["preset"]
            self.assertEqual(current["embedding_provider_id"], ENTERPRISE_PROVIDER)
            self.assertEqual(current["embedding_provider_plugin_id"], ENTERPRISE_PLUGIN)
            self.assertEqual(current["embedding_model_id"], "org-embed-v1")
            defaulted = client.put(
                f"{http.PATH}/default",
                headers=http.AUTHORIZATION,
                json={"preset_id": PRESET_ID, "expected_revision": current["revision"]},
            )
            self.assertEqual(defaulted.status_code, 200, defaulted.text)
            reopened = list_model_embedding_target_presets(
                home=self.home,
                storage_provider=self.reopen(),
            )
            self.assertEqual(reopened.presets[0].revision, current["revision"])
            self.assertEqual(reopened.default.preset_revision, current["revision"])
            stale_clear = client.request(
                "DELETE",
                f"{http.PATH}/default",
                headers=http.AUTHORIZATION,
                json={
                    "expected_preset_id": PRESET_ID,
                    "expected_preset_revision": created.revision,
                },
            )
            self.assertEqual(stale_clear.status_code, 409, stale_clear.text)
            cleared = client.request(
                "DELETE",
                f"{http.PATH}/default",
                headers=http.AUTHORIZATION,
                json={
                    "expected_preset_id": PRESET_ID,
                    "expected_preset_revision": current["revision"],
                },
            )
            self.assertEqual(cleared.status_code, 200, cleared.text)
            self.assertIsNone(cleared.json()["default"])
            deleted = client.request(
                "DELETE",
                f"{http.PATH}/{PRESET_ID}",
                headers=http.AUTHORIZATION,
                json={"expected_revision": current["revision"]},
            )
            self.assertEqual(deleted.status_code, 200, deleted.text)
            self.assertEqual(deleted.json()["preset"]["status"], "deleted")
            listed = client.get(http.PATH, headers=http.AUTHORIZATION)
            self.assertEqual(listed.json()["presets"], [])
        tombstone = get_model_embedding_target_preset(
            home=self.home,
            storage_provider=self.reopen(),
            preset_id=PRESET_ID,
        )
        self.assertEqual(tombstone.status, "deleted")
        with self.assertRaises(ModelEmbeddingTargetPresetCommandError):
            self.create()
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            events = tuple(
                e
                for e in session.events.list_events()
                if e.event_type.startswith("kernel.model.embedding_target_preset.")
            )
        self.assertEqual(len(events), 5)
        self.assertFalse(
            database_path(self.home).exists() if hasattr(self, "destination") else False
        )

    def test_unknown_commit_rollback_and_cleanup_preserve_unknown_without_replay(self):
        from branespace.app.services.models.embedding_presets import (
            ModelEmbeddingTargetPresetCommandOutcomeUnknown,
        )

        for index, mode in enumerate(("commit", "rollback", "cleanup"), 2):
            preset_id = "embed_preset_" + f"{index:032x}"
            provider = _UnknownPresetProvider(self.provider, mode)
            with (
                self.subTest(mode=mode),
                self.assertRaises(ModelEmbeddingTargetPresetCommandOutcomeUnknown),
            ):
                self.create(provider=provider, preset_id=preset_id)
            self.assertEqual(provider.sessions, 1)
            self.assertEqual(provider.transactions, 1)
            with self.reopen().session(readonly=True) as session, session.read_snapshot():
                record = session.embedding_presets.get(preset_id)
            self.assertEqual(record is None, mode == "rollback")

    def test_http_commit_uncertainty_is_distinct_and_never_replayed(self):
        from fastapi.testclient import TestClient

        from branespace.app.server.features.model_embedding_target_presets.composition import (
            AppModelEmbeddingTargetPresetEndpoint,
        )
        from tests.integration.models.embedding import (
            test_http_model_embedding_target_presets as http,
        )

        provider = _UnknownPresetProvider(self.provider, "commit")
        endpoint = AppModelEmbeddingTargetPresetEndpoint(
            app_home=self.home,
            storage_provider=provider,
            plugin_source_roots=(),
            runtime_snapshot=PluginRuntimeLoadingResult.empty(),
        )
        with TestClient(http.route_app(endpoint)) as client:
            response = client.post(http.PATH, headers=http.AUTHORIZATION, json=http.document_body())
        self.assertEqual(response.status_code, 503, response.text)
        self.assertIn("outcome is unknown", response.json()["detail"])
        self.assertNotIn("synthetic", response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(provider.sessions, 1)
        self.assertEqual(provider.transactions, 1)
        result = list_model_embedding_target_presets(home=self.home, storage_provider=self.reopen())
        self.assertEqual(len(result.presets), 1)

    def test_selected_unavailable_never_creates_fallback_sqlite(self):
        from branespace.app.services.models.embedding_presets import (
            ModelEmbeddingTargetPresetCommandUnavailable,
            ModelEmbeddingTargetPresetQueryError,
        )
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError

        class Unavailable:
            @contextmanager
            def session(self, **kwargs):
                raise ConversationStorageError("synthetic inaccessible selected store")
                yield

        before = database_path(self.home).exists()
        with self.assertRaises(ModelEmbeddingTargetPresetCommandUnavailable):
            self.create(provider=Unavailable())
        with self.assertRaises(ModelEmbeddingTargetPresetQueryError):
            list_model_embedding_target_presets(home=self.home, storage_provider=Unavailable())
        self.assertEqual(database_path(self.home).exists(), before)

    def test_actual_options_use_selected_current_connection_and_publication(self):
        from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
        from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
        from branespace.app.services.governance.connections.lifecycle import (
            commands,
            contract_resolution,
        )
        from tests.integration.substrate.persistence import test_runtime_storage as runtime
        from tests.support.models import provider_options as options

        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = options._build_fixture(
                Path(tmpdir),
                create_default=False,
                resolver_body=options._resolver_body(
                    pre_return_source="_append_scope_log({'endpoint': settings['endpoint']})"
                ),
            )
            roots = (fixture.plugin_source_root,)
            runtime.RuntimeStorageContract.activate(self, options.PROVIDER_PLUGIN_ID, roots)
            created_connection = commands.create_connection(
                home=self.home,
                storage_provider=self.provider,
                plugin_source_roots=roots,
                connection_type_id=options.CONNECTION_TYPE_ID,
                display_name="Selected settings",
                settings=options._expected_settings(),
                secret_refs={"api_key": "env:FIXTURE_API_KEY"},
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            commands.set_global_default_connection(
                home=self.home,
                storage_provider=self.provider,
                connection_type_id=options.CONNECTION_TYPE_ID,
                connection_id=created_connection.connection_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            runtime_snapshot = load_plugin_runtime_providers(
                home=self.home,
                storage_provider=self.provider,
                plugin_source_roots=roots,
            )
            preset = create_model_embedding_target_preset(
                home=self.home,
                storage_provider=self.provider,
                display_name="Runtime proof",
                embedding_provider_id=options.PROVIDER_ID,
                embedding_provider_plugin_id=options.PROVIDER_PLUGIN_ID,
                embedding_model_id=options.MODEL_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            ).preset
            from branespace.app.services.models.provider_options import (
                list_model_provider_options,
                resolve_model_provider_option,
            )

            listed = list_model_provider_options(
                home=self.home,
                storage_provider=self.provider,
                plugin_source_roots=roots,
                provider_id=options.PROVIDER_ID,
            )
            self.assertEqual(listed.state, "ready", listed.reason)
            exact = resolve_model_provider_option(
                home=self.home,
                storage_provider=self.provider,
                plugin_source_roots=roots,
                runtime_snapshot=runtime_snapshot,
                provider_id=options.PROVIDER_ID,
                model_id=options.MODEL_ID,
            )
            self.assertEqual(exact.model_id, options.MODEL_ID)
            fixture.clear_query_log()
            args = dict(
                home=self.home,
                storage_provider=self.provider,
                plugin_source_roots=roots,
                runtime_snapshot=runtime_snapshot,
            )
            with patch.object(
                contract_resolution,
                "discover_source_plugins",
                side_effect=AssertionError("unexpected source rediscovery"),
            ) as discovery:
                available = inspect_model_embedding_target_preset_availability(preset, **args)
                self.assertEqual(available.state, "available", available.reason)
                self.assertIsNotNone(available.resolved_vector_space_digest)
                self.assertEqual(len(fixture.query_log()), 1)
                # The separate fixture home has no default connection; success above
                # therefore depends on the exact selected connection closure.
                self.assertEqual(fixture.provider_call_count, 0)
                from branespace.app.runtime.storage.selection import select_core_storage

                foreign = select_core_storage(fixture.app_home).conversation_storage()
                mismatch = inspect_model_embedding_target_preset_availability(
                    preset, **{**args, "storage_provider": foreign}
                )
                self.assertEqual(mismatch.state, "indeterminate")
                self.assertEqual(len(fixture.query_log()), 1)
                commands.disable_connection(
                    home=self.home,
                    storage_provider=self.provider,
                    connection_id=created_connection.connection_id,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )
                denied = inspect_model_embedding_target_preset_availability(preset, **args)
                self.assertEqual(denied.state, "indeterminate")
                self.assertEqual(len(fixture.query_log()), 1)
                disable_plugin(
                    home=self.home,
                    storage_provider=self.provider,
                    plugin_id=options.PROVIDER_PLUGIN_ID,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )
                stale = inspect_model_embedding_target_preset_availability(preset, **args)
                self.assertEqual(stale.state, "indeterminate")
                self.assertEqual(len(fixture.query_log()), 1)
                discovery.assert_not_called()
            self.assertEqual(fixture.provider_call_count, 0)
        if hasattr(self, "destination"):
            self.assertFalse(database_path(self.home).exists())


class _FalseyProvider:
    def __init__(self, provider):
        self.provider = provider

    def __bool__(self):
        return False

    def session(self, **kwargs):
        return self.provider.session(**kwargs)


class _UnknownPresetProvider:
    def __init__(self, provider, mode):
        self.provider, self.mode = provider, mode
        self.sessions = self.transactions = 0

    @contextmanager
    def session(self, **kwargs):
        self.sessions += 1
        with self.provider.session(**kwargs) as session:
            yield _UnknownPresetSession(session, self)
        if self.mode == "cleanup":
            raise RuntimeError("synthetic cleanup acknowledgement loss")


class _UnknownPresetSession:
    def __init__(self, session, owner):
        self.session, self.owner = session, owner

    def __getattr__(self, name):
        return getattr(self.session, name)

    @contextmanager
    def transaction(self):
        from branespace.kernel.ports.substrate.transactions import (
            TransactionCommitOutcomeUnknownError,
            TransactionRollbackOutcomeUnknownError,
        )

        self.owner.transactions += 1
        with self.session.transaction() as scope:
            yield scope
            if self.owner.mode == "rollback":
                raise TransactionRollbackOutcomeUnknownError("synthetic rollback uncertainty")
        if self.owner.mode == "commit":
            raise TransactionCommitOutcomeUnknownError("synthetic commit uncertainty")


class SQLiteSelectedEmbeddingPresetTests(SelectedEmbeddingPresetContract, unittest.TestCase):
    setUp = _runtime_base.SQLiteRuntimeStorageTests.setUp
    reopen = _storage_base.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "disposable PostgreSQL was not explicitly supplied",
)
class PostgreSQLSelectedEmbeddingPresetTests(SelectedEmbeddingPresetContract, unittest.TestCase):
    setUp = _storage_base.PostgreSQLConversationStorageTests.setUp
    reopen = _storage_base.PostgreSQLConversationStorageTests.reopen
