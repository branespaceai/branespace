from __future__ import annotations

import tempfile
import unittest
import urllib.request
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.extensions.management.settings import (
    PluginSettingsCommandValidationError,
    PluginSettingsRevisionConflictError,
    PluginSettingsUnavailableError,
    get_plugin_settings,
    list_plugin_settings,
    replace_plugin_settings,
)
from branespace.app.services.extensions.runtime import PluginRuntimeLoadingResult
from branespace.app.services.models.provider_options import (
    MODEL_PROVIDER_OPTION_INSPECTION_REJECTED,
    MODEL_PROVIDER_OPTION_INSPECTION_UNAVAILABLE,
    MODEL_PROVIDER_OPTION_UNAVAILABLE,
    MODEL_PROVIDER_OPTIONS_READY,
    ModelProviderOption,
    ModelProviderOptionInspection,
    ModelProviderOptionsError,
    ModelProviderOptionsResult,
    inspect_model_provider_option,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.extensions.plugin_settings import (
    PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
    PluginSettingsSchemaArtifact,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
)
from tests.support.memory.providers.plugin import (
    MEMORY_SETTINGS_PLUGIN_ID,
    install_enable_activate,
    memory_settings_schema,
    write_memory_settings_fixture,
)
from tests.support.plugins.catalog import CONFORMANCE_PLUGIN_SOURCE_ROOT
from tests.support.substrate.home import pinned_sqlite_provider, sqlite_storage_provider

REPOSITORY_PLUGIN_ROOT = CONFORMANCE_PLUGIN_SOURCE_ROOT
OPENAI_PLUGIN_ID = "ai.branespace.provider.openai"

MANUAL_SETTINGS = {
    "retention_target": {
        "provider_id": "ai.branespace.provider.manual.inference",
        "model_id": "manual-inference-model",
    },
    "embedding_target": {
        "provider_id": "ai.branespace.provider.manual.embedding",
        "model_id": "manual-embedding-model",
    },
}
OPENAI_SETTINGS = {
    "retention_target": {
        "provider_id": "ai.branespace.provider.openai.default",
        "model_id": "gpt-5.5",
    },
    "embedding_target": {
        "provider_id": "ai.branespace.provider.openai.embedding",
        "model_id": "text-embedding-3-small",
    },
}


class PluginSettingsCommandTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporary_directory.cleanup)
        root = Path(self._temporary_directory.name)
        self.app_home = ensure_home(root / ".branespace")
        initialize_selected_core(self.app_home)
        self.source_root = root / "plugins"
        write_memory_settings_fixture(self.source_root)
        self.source_roots = (self.source_root,)
        install_enable_activate(
            self.app_home,
            plugin_id=MEMORY_SETTINGS_PLUGIN_ID,
            source_roots=self.source_roots,
        )

    def test_inactive_provider_options_accept_exact_manual_targets_and_round_trip(self) -> None:
        before_events = self._events()

        result = self._replace(settings={**MANUAL_SETTINGS, "label": "first"})
        inspected = get_plugin_settings(
            storage_provider=sqlite_storage_provider(self.app_home),
            home=self.app_home,
            plugin_id=MEMORY_SETTINGS_PLUGIN_ID,
        )
        listed = list_plugin_settings(
            storage_provider=sqlite_storage_provider(self.app_home), home=self.app_home
        )

        self.assertEqual(dict(result.settings), {**MANUAL_SETTINGS, "label": "first"})
        self.assertEqual(inspected.snapshot, result_without_event(result))
        self.assertEqual(listed.snapshots, (inspected.snapshot,))
        delta = self._events()[len(before_events) :]
        self.assertEqual(
            [event.event_type for event in delta], [PLUGIN_SETTINGS_REPLACED_EVENT_TYPE]
        )
        self.assertEqual(dict(delta[0].payload["settings"]), {**MANUAL_SETTINGS, "label": "first"})
        self.assertFalse(any("model" in event.event_type for event in delta))

    def test_complete_replacement_removes_omitted_optional_setting(self) -> None:
        first = self._replace(settings={**MANUAL_SETTINGS, "label": "temporary"})

        second = self._replace(
            settings=MANUAL_SETTINGS,
            expected_revision=first.revision,
        )

        self.assertNotIn("label", second.settings)
        self.assertNotEqual(first.revision, second.revision)

    def test_consumed_revision_conflicts_before_runtime_or_options_resolution(self) -> None:
        self._replace(settings=MANUAL_SETTINGS)

        with (
            patch(
                "branespace.app.services.extensions.management.settings.commands."
                "resolve_activated_plugin_settings_schema",
                side_effect=AssertionError("schema resolution must not run"),
            ),
            patch(
                "branespace.app.services.extensions.management.settings.commands.load_plugin_runtime_providers",
                side_effect=AssertionError("runtime loading must not run"),
            ),
            self.assertRaises(PluginSettingsRevisionConflictError),
        ):
            self._replace(settings=MANUAL_SETTINGS, expected_revision=None)

    def test_unexpected_runtime_loading_defect_fails_settings_write_closed(self) -> None:
        with (
            patch(
                "branespace.app.services.extensions.management.settings.commands.load_plugin_runtime_providers",
                side_effect=RuntimeError("private runtime defect"),
            ),
            self.assertRaises(PluginSettingsUnavailableError) as raised,
        ):
            self._replace(settings=MANUAL_SETTINGS)

        self.assertNotIn("private runtime defect", str(raised.exception))
        self.assertEqual(
            list_plugin_settings(
                storage_provider=sqlite_storage_provider(self.app_home), home=self.app_home
            ).snapshots,
            (),
        )

    def test_unexpected_option_inspection_defect_fails_settings_write_closed(self) -> None:
        with (
            patch(
                "branespace.app.services.extensions.management.settings.commands.inspect_model_provider_option",
                side_effect=RuntimeError("private options defect"),
            ),
            self.assertRaises(PluginSettingsUnavailableError) as raised,
        ):
            self._replace(
                settings=MANUAL_SETTINGS,
                runtime_snapshot=PluginRuntimeLoadingResult.empty(),
            )

        self.assertNotIn("private options defect", str(raised.exception))
        self.assertEqual(
            list_plugin_settings(
                storage_provider=sqlite_storage_provider(self.app_home), home=self.app_home
            ).snapshots,
            (),
        )

    def test_schema_and_secret_rejections_do_not_persist(self) -> None:
        invalid_documents = (
            {**MANUAL_SETTINGS, "unknown": "value"},
            {**MANUAL_SETTINGS, "api_key": "PRIVATE_RAW_SECRET"},
        )
        for document in invalid_documents:
            with self.subTest(document_keys=tuple(document)):
                with self.assertRaises(PluginSettingsCommandValidationError) as raised:
                    self._replace(settings=document)
                self.assertNotIn("PRIVATE_RAW_SECRET", str(raised.exception))
        self.assertEqual(
            list_plugin_settings(
                storage_provider=sqlite_storage_provider(self.app_home), home=self.app_home
            ).snapshots,
            (),
        )

    def test_trusted_negative_inspects_each_exact_selector_and_rejects(self) -> None:
        runtime = PluginRuntimeLoadingResult.empty()
        rejected = ModelProviderOptionInspection(
            state=MODEL_PROVIDER_OPTION_INSPECTION_REJECTED,
            option=None,
        )
        with (
            patch(
                "branespace.app.services.extensions.management.settings.commands.inspect_model_provider_option",
                return_value=rejected,
            ) as inspect,
            self.assertRaises(PluginSettingsCommandValidationError),
        ):
            replace_plugin_settings(
                storage_provider=sqlite_storage_provider(self.app_home),
                home=self.app_home,
                plugin_source_roots=self.source_roots,
                plugin_id=MEMORY_SETTINGS_PLUGIN_ID,
                settings=MANUAL_SETTINGS,
                expected_revision=None,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                runtime_snapshot=runtime,
            )

        self.assertEqual(inspect.call_count, 2)
        exact_pairs = {
            (call.kwargs["provider_id"], call.kwargs["model_id"], call.kwargs["capability_name"])
            for call in inspect.call_args_list
        }
        self.assertEqual(
            exact_pairs,
            {
                (
                    MANUAL_SETTINGS["retention_target"]["provider_id"],
                    MANUAL_SETTINGS["retention_target"]["model_id"],
                    "model.infer",
                ),
                (
                    MANUAL_SETTINGS["embedding_target"]["provider_id"],
                    MANUAL_SETTINGS["embedding_target"]["model_id"],
                    "model.embed",
                ),
            },
        )
        self.assertEqual(
            list_plugin_settings(
                storage_provider=sqlite_storage_provider(self.app_home), home=self.app_home
            ).snapshots,
            (),
        )

    def test_exact_openai_targets_save_through_trusted_static_options_without_network(self) -> None:
        self.source_roots = (self.source_root, REPOSITORY_PLUGIN_ROOT)
        install_enable_activate(
            self.app_home,
            plugin_id=OPENAI_PLUGIN_ID,
            source_roots=self.source_roots,
        )

        with patch.object(
            urllib.request,
            "build_opener",
            side_effect=AssertionError("model options must not call provider inference HTTP"),
        ):
            result = self._replace(settings=OPENAI_SETTINGS)

        self.assertEqual(dict(result.settings), OPENAI_SETTINGS)

    def test_schema_drift_after_options_inspection_aborts_before_write(self) -> None:
        original = PluginSettingsSchemaArtifact(
            plugin_id=MEMORY_SETTINGS_PLUGIN_ID,
            plugin_version="0.1.0",
            manifest_digest="sha256:" + ("1" * 64),
            schema=memory_settings_schema(),
        )
        drifted = PluginSettingsSchemaArtifact(
            plugin_id=MEMORY_SETTINGS_PLUGIN_ID,
            plugin_version="0.1.0",
            manifest_digest="sha256:" + ("2" * 64),
            schema=memory_settings_schema(),
        )
        with (
            patch(
                "branespace.app.services.extensions.management.settings.commands."
                "resolve_activated_plugin_settings_schema",
                return_value=original,
            ),
            patch(
                "branespace.app.services.extensions.management.settings.commands."
                "_resolve_activated_plugin_settings_schema_from_facts",
                return_value=drifted,
            ),
            patch(
                "branespace.app.services.extensions.management.settings.commands.inspect_model_provider_option",
                return_value=ModelProviderOptionInspection(state="unavailable", option=None),
            ),
            self.assertRaises(PluginSettingsUnavailableError),
        ):
            self._replace(
                settings=MANUAL_SETTINGS,
                runtime_snapshot=PluginRuntimeLoadingResult.empty(),
            )

        self.assertEqual(
            list_plugin_settings(
                storage_provider=sqlite_storage_provider(self.app_home), home=self.app_home
            ).snapshots,
            (),
        )

    def test_disable_during_metadata_is_rechecked_inside_settings_transaction(self) -> None:
        inspection_count = 0

        def inspect_then_disable(**_kwargs):
            nonlocal inspection_count
            inspection_count += 1
            if inspection_count == 2:
                disable_plugin(
                    home=self.app_home,
                    plugin_id=MEMORY_SETTINGS_PLUGIN_ID,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )
            return ModelProviderOptionInspection(state="unavailable", option=None)

        with (
            patch(
                "branespace.app.services.extensions.management.settings.commands.inspect_model_provider_option",
                side_effect=inspect_then_disable,
            ),
            self.assertRaises(PluginSettingsUnavailableError),
        ):
            self._replace(
                settings=MANUAL_SETTINGS,
                runtime_snapshot=PluginRuntimeLoadingResult.empty(),
            )

        self.assertEqual(inspection_count, 2)
        self.assertEqual(
            list_plugin_settings(
                storage_provider=sqlite_storage_provider(self.app_home), home=self.app_home
            ).snapshots,
            (),
        )
        self.assertFalse(
            any(event.event_type == PLUGIN_SETTINGS_REPLACED_EVENT_TYPE for event in self._events())
        )

    def test_saved_snapshot_remains_readable_when_schema_artifact_drifts(self) -> None:
        saved = self._replace(settings=MANUAL_SETTINGS)
        drifted_schema = memory_settings_schema()
        drifted_schema["properties"]["new_field"] = {"type": "string"}
        write_memory_settings_fixture(self.source_root, schema=drifted_schema)

        with self.assertRaises(PluginSettingsUnavailableError):
            self._replace(
                settings=MANUAL_SETTINGS,
                expected_revision=saved.revision,
            )

        inspected = get_plugin_settings(
            storage_provider=sqlite_storage_provider(self.app_home),
            home=self.app_home,
            plugin_id=MEMORY_SETTINGS_PLUGIN_ID,
        )
        self.assertEqual(inspected.snapshot, result_without_event(saved))

    def _replace(
        self,
        *,
        settings,
        expected_revision=None,
        runtime_snapshot=None,
    ):
        return replace_plugin_settings(
            storage_provider=pinned_sqlite_provider(self.app_home),
            home=self.app_home,
            plugin_source_roots=self.source_roots,
            plugin_id=MEMORY_SETTINGS_PLUGIN_ID,
            settings=settings,
            expected_revision=expected_revision,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            runtime_snapshot=runtime_snapshot,
        )

    def _events(self):
        with closing(connect_database(database_path(self.app_home))) as connection:
            return SQLiteEventStore(connection).list_events()


class ModelProviderOptionInspectionTests(unittest.TestCase):
    def test_absent_active_provider_is_unavailable_manual_evidence(self) -> None:
        result = inspect_model_provider_option(
            home=None,
            plugin_source_roots=(),
            runtime_snapshot=PluginRuntimeLoadingResult.empty(),
            provider_id="ai.branespace.provider.manual.embedding",
            model_id="manual-model",
            capability_name="model.embed",
        )

        self.assertEqual(result.state, MODEL_PROVIDER_OPTION_INSPECTION_UNAVAILABLE)
        self.assertIsNone(result.option)

    def test_exact_active_provider_with_wrong_capability_is_trusted_rejection(self) -> None:
        plugin_id = "ai.branespace.fixture.wrong_capability"
        provider_id = "ai.branespace.fixture.wrong_capability.default"
        registry = ActiveCapabilityRegistry.from_descriptors(
            active_plugins=(ActivePluginDescriptor(plugin_id=plugin_id),),
            providers=(
                ActiveCapabilityProviderDescriptor(
                    provider_id=provider_id,
                    provider_plugin_id=plugin_id,
                    capability_name="computer.resource",
                    risk_class="high",
                ),
            ),
        )
        registry.seal()
        runtime = PluginRuntimeLoadingResult(
            plugin_results=(),
            active_capabilities=registry,
        )

        result = inspect_model_provider_option(
            home=None,
            plugin_source_roots=(),
            runtime_snapshot=runtime,
            provider_id=provider_id,
            model_id="manual-model",
            capability_name="model.embed",
        )

        self.assertEqual(result.state, MODEL_PROVIDER_OPTION_INSPECTION_REJECTED)
        self.assertIsNone(result.option)

    def test_trusted_ready_absent_or_explicit_unavailable_option_is_rejected(self) -> None:
        provider_id = "ai.branespace.fixture.options.default"
        runtime = runtime_with_provider(provider_id=provider_id, capability_name="model.infer")
        unavailable = ModelProviderOption(
            schema_id="model.provider_options.v1",
            provider_id=provider_id,
            provider_plugin_id="ai.branespace.fixture.options",
            capability_name="model.infer",
            provider_class="deterministic_test",
            data_egress_class="none",
            connection_type_id=None,
            provider_artifact_digest="sha256:" + ("1" * 64),
            model_id="desired-model",
            availability=MODEL_PROVIDER_OPTION_UNAVAILABLE,
            vector_space=None,
        )
        for options in ((), (unavailable,)):
            with (
                self.subTest(options=options),
                patch(
                    "branespace.app.services.models.provider_options.queries._published_model_inputs",
                    return_value={},
                ),
                patch(
                    "branespace.app.services.models.provider_options.queries.model_options_storage",
                    return_value=(object(), lambda: None),
                ),
                patch(
                    "branespace.app.services.models.provider_options.queries._select_model_provider",
                    return_value=object(),
                ),
                patch(
                    "branespace.app.services.models.provider_options.queries."
                    "_query_selected_model_provider_options",
                    return_value=provider_options_result(
                        provider_id=provider_id,
                        options=options,
                    ),
                ) as query,
            ):
                result = inspect_model_provider_option(
                    home=None,
                    plugin_source_roots=(),
                    runtime_snapshot=runtime,
                    provider_id=provider_id,
                    model_id="desired-model",
                    capability_name="model.infer",
                )

            self.assertEqual(result.state, MODEL_PROVIDER_OPTION_INSPECTION_REJECTED)
            self.assertEqual(query.call_args.kwargs["requested_model_id"], "desired-model")
            self.assertEqual(query.call_args.kwargs["max_options"], 1)

    def test_normalized_metadata_unavailability_is_manual_evidence(self) -> None:
        provider_id = "ai.branespace.fixture.options.default"
        runtime = runtime_with_provider(provider_id=provider_id, capability_name="model.infer")
        with (
            patch(
                "branespace.app.services.models.provider_options.queries._published_model_inputs",
                return_value={},
            ),
            patch(
                "branespace.app.services.models.provider_options.queries.model_options_storage",
                return_value=(object(), lambda: None),
            ),
            patch(
                "branespace.app.services.models.provider_options.queries._select_model_provider",
                return_value=object(),
            ),
            patch(
                "branespace.app.services.models.provider_options.queries."
                "_query_selected_model_provider_options",
                side_effect=ModelProviderOptionsError("model provider options unavailable."),
            ),
        ):
            result = inspect_model_provider_option(
                home=None,
                plugin_source_roots=(),
                runtime_snapshot=runtime,
                provider_id=provider_id,
                model_id="desired-model",
                capability_name="model.infer",
            )

        self.assertEqual(result.state, MODEL_PROVIDER_OPTION_INSPECTION_UNAVAILABLE)
        self.assertIsNone(result.option)

    def test_unexpected_metadata_defect_is_not_silently_treated_as_absence(self) -> None:
        provider_id = "ai.branespace.fixture.options.default"
        runtime = runtime_with_provider(provider_id=provider_id, capability_name="model.infer")
        with (
            patch(
                "branespace.app.services.models.provider_options.queries._published_model_inputs",
                return_value={},
            ),
            patch(
                "branespace.app.services.models.provider_options.queries.model_options_storage",
                return_value=(object(), lambda: None),
            ),
            patch(
                "branespace.app.services.models.provider_options.queries._select_model_provider",
                return_value=object(),
            ),
            patch(
                "branespace.app.services.models.provider_options.queries."
                "_query_selected_model_provider_options",
                side_effect=AssertionError("host defect"),
            ),
            self.assertRaises(AssertionError),
        ):
            inspect_model_provider_option(
                home=None,
                plugin_source_roots=(),
                runtime_snapshot=runtime,
                provider_id=provider_id,
                model_id="desired-model",
                capability_name="model.infer",
            )


def result_without_event(result):
    from branespace.app.services.extensions.management.settings import PluginSettingsSnapshotResult

    return PluginSettingsSnapshotResult(
        plugin_id=result.plugin_id,
        plugin_version=result.plugin_version,
        manifest_digest=result.manifest_digest,
        revision=result.revision,
        settings=result.settings,
        created_at=result.created_at,
        updated_at=result.updated_at,
    )


def runtime_with_provider(
    *,
    provider_id: str,
    capability_name: str,
) -> PluginRuntimeLoadingResult:
    plugin_id = "ai.branespace.fixture.options"
    registry = ActiveCapabilityRegistry.from_descriptors(
        active_plugins=(ActivePluginDescriptor(plugin_id=plugin_id),),
        providers=(
            ActiveCapabilityProviderDescriptor(
                provider_id=provider_id,
                provider_plugin_id=plugin_id,
                capability_name=capability_name,
                risk_class="high",
            ),
        ),
    )
    registry.seal()
    return PluginRuntimeLoadingResult(plugin_results=(), active_capabilities=registry)


def provider_options_result(
    *,
    provider_id: str,
    options: tuple[ModelProviderOption, ...],
) -> ModelProviderOptionsResult:
    return ModelProviderOptionsResult(
        app_home=Path("/tmp/plugin-settings-options"),
        state=MODEL_PROVIDER_OPTIONS_READY,
        reason=None,
        requested_provider_id=provider_id,
        provider_id=provider_id,
        provider_plugin_id="ai.branespace.fixture.options",
        capability_name="model.infer",
        provider_class="deterministic_test",
        data_egress_class="none",
        connection_type_id=None,
        provider_artifact_digest="sha256:" + ("1" * 64),
        options=options,
    )


if __name__ == "__main__":
    unittest.main()
