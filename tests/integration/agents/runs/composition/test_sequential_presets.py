from __future__ import annotations

import os
import tempfile
import unittest
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.agents.sequential_presets import (
    SequentialAgentRunCompositionPresetCommandError,
    create_sequential_agent_run_composition_preset_v5,
    delete_sequential_agent_run_composition_preset,
    get_sequential_agent_run_composition_preset,
    list_sequential_agent_run_composition_presets,
    replace_sequential_agent_run_composition_preset_v5,
    set_default_sequential_agent_run_composition_preset,
)
from branespace.app.services.onboarding.storage import OnboardingStorage
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    load_migrations,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DEFAULT_CLEARED_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DEFAULT_SET_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DELETED_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
)
from branespace.kernel.domain.computer.resources.resource_selections import (
    ComputerSelectionId,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.integration.substrate.persistence import test_conversation_storage as _storage_fixture
from tests.integration.substrate.persistence import test_runtime_storage as _runtime_fixture

PRESET_ID = "preset_11111111111111111111111111111111"
COMPUTER_SELECTION_ID = "sha256:" + "1" * 64
ACTOR_ID = "local.node.operator"


class SequentialAgentRunCompositionPresetPersistenceTests(unittest.TestCase):
    def test_replacing_default_refreshes_its_exact_revision_atomically(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            created = create_sequential_agent_run_composition_preset_v5(
                home=app_home,
                **document_values("Research", memory_mode="disabled"),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id=ACTOR_ID,
                preset_id_factory=lambda: PRESET_ID,
                clock=clock("2026-08-23T10:00:00.000Z"),
            )
            set_default_sequential_agent_run_composition_preset(
                home=app_home,
                preset_id=PRESET_ID,
                expected_revision=created.preset.revision,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id=ACTOR_ID,
                clock=clock("2026-08-23T10:01:00.000Z"),
            )
            replaced = replace_sequential_agent_run_composition_preset_v5(
                home=app_home,
                preset_id=PRESET_ID,
                expected_revision=created.preset.revision,
                **document_values("Updated", memory_mode="disabled"),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id=ACTOR_ID,
                clock=clock("2026-08-23T10:02:00.000Z"),
            )
            replaced_default = list_sequential_agent_run_composition_presets(home=app_home).default
            refreshed = set_default_sequential_agent_run_composition_preset(
                home=app_home,
                preset_id=PRESET_ID,
                expected_revision=replaced.preset.revision,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id=ACTOR_ID,
                clock=clock("2026-08-23T10:03:00.000Z"),
            )

        self.assertIsNotNone(replaced_default)
        self.assertEqual(replaced_default.preset_revision, replaced.preset.revision)
        self.assertFalse(refreshed.changed)
        self.assertEqual(refreshed.default.preset_revision, replaced.preset.revision)

    def test_bound_memory_profile_default_replace_and_tombstone_are_durable(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            created = create_sequential_agent_run_composition_preset_v5(
                home=app_home,
                **document_values("Research", memory_mode="bound"),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id=ACTOR_ID,
                preset_id_factory=lambda: PRESET_ID,
                clock=clock("2026-08-23T10:00:00.000Z"),
            )
            replaced = replace_sequential_agent_run_composition_preset_v5(
                home=app_home,
                preset_id=PRESET_ID,
                expected_revision=created.preset.revision,
                **document_values("Private research", memory_mode="disabled"),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id=ACTOR_ID,
                clock=clock("2026-08-23T10:01:00.000Z"),
            )
            defaulted = set_default_sequential_agent_run_composition_preset(
                home=app_home,
                preset_id=PRESET_ID,
                expected_revision=replaced.preset.revision,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id=ACTOR_ID,
                clock=clock("2026-08-23T10:02:00.000Z"),
            )
            before_delete = list_sequential_agent_run_composition_presets(home=app_home)
            deleted = delete_sequential_agent_run_composition_preset(
                home=app_home,
                preset_id=PRESET_ID,
                expected_revision=replaced.preset.revision,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id=ACTOR_ID,
                clock=clock("2026-08-23T10:03:00.000Z"),
            )
            after_delete = list_sequential_agent_run_composition_presets(home=app_home)
            tombstone = get_sequential_agent_run_composition_preset(
                home=app_home,
                preset_id=PRESET_ID,
            )
            with closing(connect_database(database_path(app_home))) as connection:
                events = tuple(
                    event
                    for event in SQLiteEventStore(connection).list_events()
                    if event.event_type.startswith(
                        "kernel.agent_run.sequential_composition_preset."
                    )
                )

        self.assertEqual(created.preset.memory_mode, "bound")
        self.assertEqual(created.preset.memory_scope_id, "research")
        self.assertEqual(replaced.preset.memory_mode, "disabled")
        self.assertIsNone(replaced.preset.memory_plugin_id)
        self.assertEqual(defaulted.default.preset_revision, replaced.preset.revision)
        self.assertEqual(before_delete.default, defaulted.default)
        self.assertEqual(before_delete.presets, (replaced.preset,))
        self.assertEqual(deleted.preset.status, "deleted")
        self.assertEqual(tombstone, deleted.preset)
        self.assertEqual(after_delete.presets, ())
        self.assertIsNone(after_delete.default)
        self.assertEqual(
            tuple(event.event_type for event in events),
            (
                SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
                SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
                SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DEFAULT_SET_EVENT_TYPE,
                SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DEFAULT_CLEARED_EVENT_TYPE,
                SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DELETED_EVENT_TYPE,
            ),
        )
        self.assertEqual({event.actor_id for event in events}, {ACTOR_ID})
        self.assertEqual(
            {event.payload["command_origin"] for event in events},
            {LOCAL_CLI_COMMAND_ORIGIN},
        )

    def test_memory_cross_product_is_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            with closing(connect_database(database_path(app_home))) as connection:
                before_events = SQLiteEventStore(connection).list_events()
            invalid = document_values("Invalid", memory_mode="disabled")
            invalid["memory_plugin_id"] = "ai.branespace.memory.default"

            with self.assertRaises(SequentialAgentRunCompositionPresetCommandError):
                create_sequential_agent_run_composition_preset_v5(
                    home=app_home,
                    **invalid,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )

            with closing(connect_database(database_path(app_home))) as connection:
                self.assertEqual(SQLiteEventStore(connection).list_events(), before_events)

    def test_baseline_has_separate_family_tables(self) -> None:
        migrations = tuple(
            migration for migration in load_migrations() if migration.name == "agent_configuration"
        )
        self.assertEqual(len(migrations), 1)
        self.assertEqual(
            migrations[0].name,
            "agent_configuration",
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            with closing(connect_database(database_path(app_home))) as connection:
                tables = {
                    row["name"]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    )
                }

        self.assertIn("agent_run_sequential_composition_presets", tables)
        self.assertIn("agent_run_sequential_composition_preset_default", tables)
        self.assertIn("agent_run_model_only_composition_presets", tables)


def initialized_home(root: Path) -> Path:
    app_home = ensure_home(root / ".branespace")
    initialize_selected_core(app_home)
    return app_home


def document_values(
    display_name: str,
    *,
    memory_mode: str,
) -> dict[str, object]:
    memory_bound = memory_mode == "bound"
    return {
        "display_name": display_name,
        "agent_provider_id": "ai.branespace.core.agentic_engine.agent_run",
        "agent_provider_plugin_id": "ai.branespace.core.agentic_engine",
        "model_provider_id": "ai.branespace.provider.openai.default",
        "model_provider_plugin_id": "ai.branespace.provider.openai",
        "model_id": "gpt-5.6",
        "memory_mode": memory_mode,
        "memory_plugin_id": ("ai.branespace.memory.default" if memory_bound else None),
        "memory_recall_provider_id": (
            "ai.branespace.memory.default.recall" if memory_bound else None
        ),
        "memory_observe_provider_id": (
            "ai.branespace.memory.default.observe" if memory_bound else None
        ),
        "memory_scope_id": "research" if memory_bound else None,
        "computer_selection_id": ComputerSelectionId(COMPUTER_SELECTION_ID),
        "image_generation_provider_id": None,
        "image_generation_provider_plugin_id": None,
        "image_generation_model_id": None,
        "web_search_provider_id": None,
        "web_search_provider_plugin_id": None,
        "web_search_model_id": None,
    }


def clock(timestamp: str):
    value = datetime.strptime(timestamp, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC)
    return lambda: value


if __name__ == "__main__":
    unittest.main()


class SelectedSequentialProfileContract:
    def endpoint(self, provider=None):
        from branespace.app.server.features.agents.sequential_agent_run_composition_presets import (
            AppSequentialAgentRunCompositionPresetEndpoint,
        )
        from branespace.app.services.extensions.runtime import (
            PluginRuntimeLoadingResult,
            mount_plugin_runtime,
        )

        runtime = mount_plugin_runtime(
            home=self.home, loading_result=PluginRuntimeLoadingResult.empty(), source_roots=()
        )
        return AppSequentialAgentRunCompositionPresetEndpoint(
            app_home=self.home,
            plugin_source_roots=(),
            mounted_runtime=runtime,
            storage_provider=self.provider if provider is None else provider,
        )

    def test_actual_authenticated_profile_routes_and_cli_reopen_selected_store(self):
        from contextlib import nullcontext
        from unittest.mock import patch

        from fastapi.testclient import TestClient

        from branespace.app.runtime.storage.selection import initialize_selected_core
        from branespace.app.services.agents.sequential_presets import (
            get_sequential_agent_run_composition_preset,
        )
        from branespace.app.services.extensions.runtime.computer.computer_mounts import (
            MountedComputerResourceCatalog,
        )
        from tests.integration.agents.runs.composition import test_cli_sequential_presets as cli
        from tests.integration.agents.runs.composition import test_http_sequential_presets as http

        with (
            TestClient(http.route_app(endpoint=self.endpoint())) as client,
            patch.object(
                MountedComputerResourceCatalog,
                "resolve_current_selection_id_for_resource_reference",
                return_value=ComputerSelectionId(COMPUTER_SELECTION_ID),
            ),
        ):
            self.assertEqual(client.post(http.PATH, json=http.document_body()).status_code, 401)
            created = client.post(http.PATH, headers=http.AUTHORIZATION, json=http.document_body())
            self.assertEqual(created.status_code, 200, created.text)
            current = created.json()["preset"]
            selected = client.put(
                http.PATH + "/default",
                headers=http.AUTHORIZATION,
                json={"preset_id": current["preset_id"], "expected_revision": current["revision"]},
            )
            self.assertEqual(selected.status_code, 200, selected.text)
            replaced = client.put(
                http.PATH + "/" + current["preset_id"],
                headers=http.AUTHORIZATION,
                json={
                    **http.document_body(display_name="Replacement"),
                    "expected_revision": current["revision"],
                },
            )
            self.assertEqual(replaced.status_code, 200, replaced.text)
            current = replaced.json()["preset"]
            self.assertEqual(
                client.get(http.PATH, headers=http.AUTHORIZATION).json()["default"][
                    "preset_revision"
                ],
                current["revision"],
            )
            self.assertEqual(
                get_sequential_agent_run_composition_preset(
                    home=self.home, storage_provider=self.reopen(), preset_id=current["preset_id"]
                ).revision,
                current["revision"],
            )
        from branespace.app.services.agents.composition_presets.storage import preset_write_storage

        # The actual CLI keeps its personal-home admission. Its host-injected
        # application factory is the explicit R&D provider, not eligibility.
        if hasattr(self, "destination"):
            initialize_selected_core(self.home)
        with (
            patch(
                "branespace.app.services.agents.sequential_presets.storage.preset_write_storage",
                side_effect=lambda home, provider: preset_write_storage(home, self.reopen()),
            ),
            patch(
                "branespace.app.services.agents.sequential_presets.queries.sequential_preset_storage_scope",
                side_effect=lambda home, provider: nullcontext(self.reopen()),
            ),
        ):
            for arguments in (
                ("list",),
                ("show", current["preset_id"]),
                ("set-default", current["preset_id"], "--expected-revision", current["revision"]),
                ("delete", current["preset_id"], "--expected-revision", current["revision"]),
            ):
                code, stdout, stderr = cli.run_cli(
                    ["agent-runs", "sequential-presets", *arguments, "--home", str(self.home)]
                )
                self.assertEqual(code, 0, stderr)
                self.assertTrue(stdout)
        deleted = get_sequential_agent_run_composition_preset(
            home=self.home, storage_provider=self.reopen(), preset_id=current["preset_id"]
        )
        self.assertEqual(deleted.status, "deleted")

    def test_uncertain_mutation_acknowledgement_has_no_automatic_replay(self):
        from branespace.app.services.agents.sequential_presets import (
            SequentialAgentRunCompositionPresetCommandOutcomeUnknown,
            create_sequential_agent_run_composition_preset_v5,
        )
        from tests.integration.models.embedding import test_model_embedding_target_presets as shared

        for index, mode in enumerate(("commit", "rollback", "cleanup"), 40):
            provider = shared._UnknownPresetProvider(self.provider, mode)
            preset_id = "preset_" + f"{index:032x}"
            with (
                self.subTest(mode=mode),
                self.assertRaises(SequentialAgentRunCompositionPresetCommandOutcomeUnknown),
            ):
                create_sequential_agent_run_composition_preset_v5(
                    home=self.home,
                    storage_provider=provider,
                    **document_values("Uncertain", memory_mode="disabled"),
                    command_origin="local.cli",
                    preset_id_factory=lambda preset_id=preset_id: preset_id,
                )
            self.assertEqual(provider.sessions, 1)
            self.assertEqual(provider.transactions, 1)
            with self.reopen().session(readonly=True) as session, session.read_snapshot():
                self.assertEqual(
                    session.sequential_presets.get(preset_id) is None, mode == "rollback"
                )

    def test_onboarding_reads_selected_defaults_and_rejects_unported_full_apply(self):
        from unittest.mock import patch

        from fastapi.testclient import TestClient

        from branespace.app.server.features.onboarding.composition import (
            AppOnboardingCommand,
            AppOnboardingReader,
        )
        from branespace.app.services.onboarding.commands import compile_onboarding_plan
        from branespace.app.services.onboarding.managed_profiles import (
            _ensure_embedding_preset,
            _ensure_inference_preset,
        )
        from tests.integration.onboarding import test_http_onboarding as http

        plan = compile_onboarding_plan(
            inference_provider_key="openai",
            inference_model_id="gpt-5.6",
            inference_settings={},
            inference_secret_values={},
            embedding_provider_key="ollama",
            embedding_model_id="embedding-test",
            embedding_settings={},
            embedding_secret_values={},
        )
        for owner, profile in (
            (_ensure_inference_preset, plan.inference_preset),
            (_ensure_embedding_preset, plan.embedding_preset),
        ):
            owner(
                home=self.home,
                storage_provider=self.provider,
                plan=profile,
                command_origin="local.cli",
                actor_id="local.node.operator",
            )
        reader = AppOnboardingReader(
            app_home=self.home, plugin_source_roots=(), storage_provider=self.reopen()
        )
        command = AppOnboardingCommand(
            app_home=self.home,
            plugin_source_roots=(),
            storage_context=OnboardingStorage(self.provider),
        )
        with TestClient(http._app(reader, command=command)) as client:
            response = client.get("/api/v1/onboarding", headers={"Authorization": "Bearer test"})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["default_inference"]["model_id"], "gpt-5.6")
            self.assertEqual(response.json()["default_embedding"]["model_id"], "embedding-test")
            with patch(
                "branespace.app.services.onboarding.commands._prepare_onboarding",
                side_effect=AssertionError("No plan/effect after unsupported admission"),
            ):
                response = client.post(
                    "/api/v1/onboarding/apply",
                    headers={"Authorization": "Bearer test"},
                    json=http._apply_body(),
                )
                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual(response.json()["failure_code"], "onboarding_storage_unavailable")
            with patch(
                "branespace.app.services.onboarding.commands.onboarding_provider_definition",
                side_effect=AssertionError("No provider preparation after unsupported admission"),
            ):
                response = client.post(
                    "/api/v1/onboarding/prepare-provider",
                    headers={"Authorization": "Bearer test"},
                    json={"provider_key": "openai", "settings": {}, "secret_values": {}},
                )
                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual(response.json()["failure_code"], "onboarding_storage_unavailable")


class SQLiteSelectedSequentialProfileTests(SelectedSequentialProfileContract, unittest.TestCase):
    setUp = _runtime_fixture.SQLiteRuntimeStorageTests.setUp
    reopen = _storage_fixture.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "explicit disposable PostgreSQL required",
)
class PostgreSQLSelectedSequentialProfileTests(
    SelectedSequentialProfileContract, unittest.TestCase
):
    setUp = _storage_fixture.PostgreSQLConversationStorageTests.setUp
    reopen = _storage_fixture.PostgreSQLConversationStorageTests.reopen
