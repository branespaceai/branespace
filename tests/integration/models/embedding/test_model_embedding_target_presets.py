from __future__ import annotations

import os
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.extensions.runtime import PluginRuntimeLoadingResult
from branespace.app.services.models.embedding_presets import (
    create_model_embedding_target_preset,
    inspect_model_embedding_target_preset_availability,
    list_model_embedding_target_presets,
)
from branespace.data_layer.sqlite.database.manager import (
    database_path,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.integration.models.embedding import test_http_model_embedding_target_presets as http
from tests.integration.substrate.persistence import test_conversation_storage as _storage_base
from tests.integration.substrate.persistence import test_runtime_storage as _runtime_base

PRESET_ID = "embed_preset_00000000000000000000000000000001"
INFERENCE_PRESET_ID = "preset_00000000000000000000000000000001"
OPENAI_PROVIDER = "ai.branespace.provider.openai.embedding"
OPENAI_PLUGIN = "ai.branespace.provider.openai"
ENTERPRISE_PROVIDER = "com.example.enterprise.embedding"
ENTERPRISE_PLUGIN = "com.example.enterprise.provider"


class ModelEmbeddingTargetPresetTests(unittest.TestCase):
    pass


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

    def preset_client(self, provider):
        from fastapi.testclient import TestClient

        from branespace.app.server.features.model_embedding_target_presets.composition import (
            AppModelEmbeddingTargetPresetEndpoint,
        )

        endpoint = AppModelEmbeddingTargetPresetEndpoint(
            app_home=self.home,
            storage_provider=provider,
            plugin_source_roots=(),
            runtime_snapshot=PluginRuntimeLoadingResult.empty(),
        )
        return TestClient(http.route_app(endpoint))

    def test_selected_command_and_http_cas_default_tombstone_survive_reopen(self):
        from branespace.app.services.models.embedding_presets import (
            ModelEmbeddingTargetPresetCommandError,
            get_model_embedding_target_preset,
        )

        created = self.create(provider=_FalseyProvider(self.provider))
        with (
            patch(
                "branespace.app.runtime.storage.selection.select_core_storage",
                side_effect=AssertionError("selected endpoint must not reselect local storage"),
            ),
            self.preset_client(self.provider) as client,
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
        if hasattr(self, "destination"):
            self.assertFalse(database_path(self.home).exists())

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
        provider = _UnknownPresetProvider(self.provider, "commit")
        with self.preset_client(provider) as client:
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
            _runtime_base.RuntimeStorageContract.activate(self, options.PROVIDER_PLUGIN_ID, roots)
            runtime_inputs = dict(
                home=self.home, storage_provider=self.provider, plugin_source_roots=roots
            )
            created_connection = commands.create_connection(
                **runtime_inputs,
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
            runtime_snapshot = load_plugin_runtime_providers(**runtime_inputs)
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

            listed = list_model_provider_options(**runtime_inputs, provider_id=options.PROVIDER_ID)
            self.assertEqual(listed.state, "ready", listed.reason)
            published = dict(**runtime_inputs, runtime_snapshot=runtime_snapshot)
            exact = resolve_model_provider_option(
                **published,
                provider_id=options.PROVIDER_ID,
                model_id=options.MODEL_ID,
            )
            self.assertEqual(exact.model_id, options.MODEL_ID)
            fixture.clear_query_log()
            with patch.object(
                contract_resolution,
                "discover_source_plugins",
                side_effect=AssertionError("unexpected source rediscovery"),
            ) as discovery:
                available = inspect_model_embedding_target_preset_availability(preset, **published)
                self.assertEqual(available.state, "available", available.reason)
                self.assertIsNotNone(available.resolved_vector_space_digest)
                self.assertEqual(len(fixture.query_log()), 1)
                # The separate fixture home has no default connection; success above
                # therefore depends on the exact selected connection closure.
                self.assertEqual(fixture.provider_call_count, 0)
                with select_core_storage(fixture.app_home) as foreign:
                    mismatch = inspect_model_embedding_target_preset_availability(
                        preset, **(published | {"storage_provider": foreign.conversation_storage()})
                    )
                self.assertEqual(mismatch.state, "indeterminate")
                self.assertEqual(len(fixture.query_log()), 1)
                commands.disable_connection(
                    home=self.home,
                    storage_provider=self.provider,
                    connection_id=created_connection.connection_id,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )
                denied = inspect_model_embedding_target_preset_availability(preset, **published)
                self.assertEqual(denied.state, "indeterminate")
                self.assertEqual(len(fixture.query_log()), 1)
                disable_plugin(
                    home=self.home,
                    storage_provider=self.provider,
                    plugin_id=options.PROVIDER_PLUGIN_ID,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )
                stale = inspect_model_embedding_target_preset_availability(preset, **published)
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
    reopen = _runtime_base.SQLiteRuntimeStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "disposable PostgreSQL was not explicitly supplied",
)
class PostgreSQLSelectedEmbeddingPresetTests(SelectedEmbeddingPresetContract, unittest.TestCase):
    setUp = _storage_base.PostgreSQLConversationStorageTests.setUp
    reopen = _storage_base.PostgreSQLConversationStorageTests.reopen


if __name__ == "__main__":
    unittest.main()
