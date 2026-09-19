from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from typing import Any
from unittest.mock import patch

from fastapi.testclient import TestClient
from pydantic import ValidationError

from branespace.app.server.features.agents.sequential_agent_run_composition_presets import (
    AppSequentialAgentRunCompositionPresetEndpoint,
)
from branespace.app.services.plugin_runtime import (
    PluginRuntimeLoadingResult,
    mount_plugin_runtime,
)
from branespace.app.services.plugin_runtime.computer.computer_mounts import (
    MountedComputerResourceCatalog,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.conversation_agent_turns.store import (
    SQLiteAgentSessionTurnStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.sequential_agent_run_composition_presets import (
    SQLiteSequentialAgentRunCompositionPresetStore,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
    SequentialAgentRunCompositionPresetDocumentV4,
)
from branespace.kernel.domain.computer.resources.resource_selections import (
    ComputerSelectionId,
)
from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.sequential_agent_run_composition_presets.schemas import (
    SequentialAgentRunCompositionPresetDocumentRequest,
)
from tests.support.http.fakes import StaticStatusService

PATH = "/api/v1/agent-run-sequential-composition-presets"
AUTHORIZATION = {"Authorization": "Bearer local-secret"}
COMPUTER_RESOURCE = "00000000-0000-4000-8000-000000000001"
COMPUTER_SELECTION_ID = "sha256:" + "1" * 64


class HttpSequentialAgentRunCompositionPresetSchemaTests(unittest.TestCase):
    def test_document_is_closed_strict_and_validates_memory_cross_product(self) -> None:
        accepted = SequentialAgentRunCompositionPresetDocumentRequest.model_validate(
            document_body(memory_mode="bound")
        )
        self.assertEqual(accepted.memory_scope_id, "research")

        for rejected in (
            {**document_body(), "model_id": 7},
            {**document_body(), "private-sentinel": "raw"},
            {key: value for key, value in document_body().items() if key != "model_id"},
            {**document_body(), "memory_plugin_id": "ai.branespace.memory.default"},
            {
                **{
                    key: value
                    for key, value in document_body().items()
                    if key != "computer_resource_reference"
                },
                "computer_selection_id": COMPUTER_SELECTION_ID,
            },
        ):
            with self.subTest(rejected=rejected), self.assertRaises(ValidationError):
                SequentialAgentRunCompositionPresetDocumentRequest.model_validate(rejected)


class HttpSequentialAgentRunCompositionPresetRouteTests(unittest.TestCase):
    def test_create_rejects_a_reference_that_is_not_currently_mounted(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            mounted_runtime = mount_plugin_runtime(
                home=app_home,
                loading_result=PluginRuntimeLoadingResult.empty(),
                source_roots=(),
            )
            client = TestClient(
                route_app(
                    endpoint=AppSequentialAgentRunCompositionPresetEndpoint(
                        app_home=app_home,
                        plugin_source_roots=(),
                        mounted_runtime=mounted_runtime,
                    )
                )
            )

            response = client.post(
                PATH,
                headers=AUTHORIZATION,
                json=document_body(),
            )
            listing = client.get(PATH, headers=AUTHORIZATION)

        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(listing.json()["presets"], [])

    def test_real_endpoint_supports_default_replace_tombstone_and_no_store(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            mounted_runtime = mount_plugin_runtime(
                home=app_home,
                loading_result=PluginRuntimeLoadingResult.empty(),
                source_roots=(),
            )
            endpoint = AppSequentialAgentRunCompositionPresetEndpoint(
                app_home=app_home,
                plugin_source_roots=(),
                mounted_runtime=mounted_runtime,
            )
            client = TestClient(route_app(endpoint=endpoint))

            with patch.object(
                MountedComputerResourceCatalog,
                "resolve_current_selection_id_for_resource_reference",
                return_value=ComputerSelectionId(value=COMPUTER_SELECTION_ID),
            ) as resolve_selection:
                created = client.post(
                    PATH,
                    headers=AUTHORIZATION,
                    json=document_body(memory_mode="bound"),
                )
                self.assertEqual(created.status_code, 200, created.text)
                created_body = created.json()
                preset = created_body["preset"]
                self.assertTrue(created_body["changed"])
                self.assertEqual(
                    preset["family"],
                    "agent.run.composition_preset.sequential_trusted_host.v5",
                )
                self.assertEqual(
                    preset["execution_profile"],
                    "agent.run.sequential.conversation_tools_trusted_host.v4",
                )
                self.assertEqual(preset["memory_mode"], "bound")
                self.assertEqual(preset["computer_selection_id"], COMPUTER_SELECTION_ID)
                self.assertNotIn("computer_resource_reference", preset)
                self.assertEqual(preset["availability"], "indeterminate")

                defaulted = client.put(
                    f"{PATH}/default",
                    headers=AUTHORIZATION,
                    json={
                        "preset_id": preset["preset_id"],
                        "expected_revision": preset["revision"],
                    },
                )
                self.assertEqual(defaulted.status_code, 200, defaulted.text)
                default_identity = defaulted.json()["default"]

                stale = client.put(
                    f"{PATH}/{preset['preset_id']}",
                    headers=AUTHORIZATION,
                    json={
                        **document_body(display_name="Updated"),
                        "expected_revision": "rev_00000000000000000000000000000000",
                    },
                )
                self.assertEqual(stale.status_code, 409, stale.text)

                replaced = client.put(
                    f"{PATH}/{preset['preset_id']}",
                    headers=AUTHORIZATION,
                    json={
                        **document_body(display_name="Updated", model_id="qwen3:8b"),
                        "expected_revision": preset["revision"],
                    },
                )
                self.assertEqual(replaced.status_code, 200, replaced.text)
                replaced_preset = replaced.json()["preset"]
                self.assertEqual(
                    replaced_preset["family"],
                    "agent.run.composition_preset.sequential_trusted_host.v5",
                )
                self.assertEqual(replaced_preset["memory_mode"], "disabled")
                self.assertNotEqual(replaced_preset["revision"], preset["revision"])

                listed = client.get(f"{PATH}?limit=100", headers=AUTHORIZATION)
                self.assertEqual(listed.status_code, 200, listed.text)
                self.assertEqual(listed.json()["presets"], [replaced_preset])
                refreshed_default = listed.json()["default"]
                self.assertEqual(refreshed_default["preset_id"], default_identity["preset_id"])
                self.assertEqual(
                    refreshed_default["preset_revision"],
                    replaced_preset["revision"],
                )

                cleared = client.request(
                    "DELETE",
                    f"{PATH}/default",
                    headers=AUTHORIZATION,
                    json={
                        "expected_preset_id": refreshed_default["preset_id"],
                        "expected_preset_revision": refreshed_default["preset_revision"],
                    },
                )
                self.assertEqual(cleared.status_code, 200, cleared.text)
                self.assertIsNone(cleared.json()["default"])

                deleted = client.request(
                    "DELETE",
                    f"{PATH}/{preset['preset_id']}",
                    headers=AUTHORIZATION,
                    json={"expected_revision": replaced_preset["revision"]},
                )
                self.assertEqual(deleted.status_code, 200, deleted.text)
                self.assertEqual(deleted.json()["preset"]["status"], "deleted")

                tombstone = client.get(
                    f"{PATH}/{preset['preset_id']}",
                    headers=AUTHORIZATION,
                )
                empty = client.get(PATH, headers=AUTHORIZATION)
                self.assertEqual(resolve_selection.call_count, 3)
            with closing(connect_database(database_path(app_home))) as connection:
                events = SQLiteEventStore(connection).list_events()

        self.assertEqual(tombstone.status_code, 200, tombstone.text)
        self.assertEqual(tombstone.json()["status"], "deleted")
        self.assertEqual(empty.json()["presets"], [])
        self.assertEqual({event.actor_id for event in events}, {"local.node.operator"})
        self.assertEqual(
            {event.payload["command_origin"] for event in events},
            {"local.http"},
        )
        snapshot_events = tuple(
            event
            for event in events
            if event.event_type
            in {
                SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
                SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
            }
        )
        self.assertEqual(len(snapshot_events), 2)
        for event in snapshot_events:
            self.assertEqual(event.payload["computer_selection_id"], COMPUTER_SELECTION_ID)
            self.assertNotIn("computer_resource_reference", event.payload)
        for response in (
            created,
            defaulted,
            stale,
            replaced,
            listed,
            cleared,
            deleted,
            tombstone,
            empty,
        ):
            self.assertEqual(response.headers["cache-control"], "no-store")

    def test_real_endpoint_creates_current_ollama_profile(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            mounted_runtime = mount_plugin_runtime(
                home=app_home,
                loading_result=PluginRuntimeLoadingResult.empty(),
                source_roots=(),
            )
            client = TestClient(
                route_app(
                    endpoint=AppSequentialAgentRunCompositionPresetEndpoint(
                        app_home=app_home,
                        plugin_source_roots=(),
                        mounted_runtime=mounted_runtime,
                    )
                )
            )

            with patch.object(
                MountedComputerResourceCatalog,
                "resolve_current_selection_id_for_resource_reference",
                return_value=ComputerSelectionId(value=COMPUTER_SELECTION_ID),
            ):
                response = client.post(
                    PATH,
                    headers=AUTHORIZATION,
                    json={
                        **document_body(model_id="qwen3.8:27b-mxfp8"),
                        "display_name": "Ollama qwen3.8 27b mxfp8",
                        "model_provider_id": "ai.branespace.provider.ollama.local",
                        "model_provider_plugin_id": "ai.branespace.provider.ollama",
                    },
                )

        self.assertEqual(response.status_code, 200, response.text)
        preset = response.json()["preset"]
        self.assertEqual(
            preset["family"],
            "agent.run.composition_preset.sequential_trusted_host.v5",
        )
        self.assertEqual(
            preset["execution_profile"],
            "agent.run.sequential.conversation_tools_trusted_host.v4",
        )
        self.assertEqual(preset["model_provider_id"], "ai.branespace.provider.ollama.local")
        self.assertEqual(preset["model_id"], "qwen3.8:27b-mxfp8")
        self.assertEqual(response.headers["cache-control"], "no-store")

    def test_explicit_replace_upgrades_v4_identity_and_default_to_v5(self) -> None:
        preset_id = "preset_11111111111111111111111111111111"
        revision = "rev_11111111111111111111111111111111"
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLiteSequentialAgentRunCompositionPresetStore(connection)
                store.create(
                    preset_id=preset_id,
                    document=SequentialAgentRunCompositionPresetDocumentV4(
                        **document_body(memory_mode="bound"),
                        image_generation_provider_id="image.provider",
                        image_generation_provider_plugin_id="image.plugin",
                        image_generation_model_id="image-model",
                        web_search_provider_id="search.provider",
                        web_search_provider_plugin_id="search.plugin",
                        web_search_model_id="search-model",
                    ),
                    revision=revision,
                    timestamp="2026-09-05T10:00:00.000Z",
                )
                store.set_default(
                    preset_id=preset_id,
                    preset_revision=revision,
                    timestamp="2026-09-05T10:01:00.000Z",
                )
                connection.commit()
            mounted_runtime = mount_plugin_runtime(
                home=app_home,
                loading_result=PluginRuntimeLoadingResult.empty(),
                source_roots=(),
            )
            client = TestClient(
                route_app(
                    endpoint=AppSequentialAgentRunCompositionPresetEndpoint(
                        app_home=app_home,
                        plugin_source_roots=(),
                        mounted_runtime=mounted_runtime,
                    )
                )
            )
            with patch.object(
                MountedComputerResourceCatalog,
                "resolve_current_selection_id_for_resource_reference",
                return_value=ComputerSelectionId(value=COMPUTER_SELECTION_ID),
            ):
                response = client.put(
                    f"{PATH}/{preset_id}",
                    headers=AUTHORIZATION,
                    json={
                        **document_body(memory_mode="bound"),
                        "image_generation_provider_id": "image.provider",
                        "image_generation_provider_plugin_id": "image.plugin",
                        "image_generation_model_id": "image-model",
                        "web_search_provider_id": "search.provider",
                        "web_search_provider_plugin_id": "search.plugin",
                        "web_search_model_id": "search-model",
                        "expected_revision": revision,
                    },
                )
            current = client.get(f"{PATH}/{preset_id}", headers=AUTHORIZATION)
            listing = client.get(PATH, headers=AUTHORIZATION)

        self.assertEqual(response.status_code, 200, response.text)
        upgraded = response.json()["preset"]
        self.assertEqual(upgraded["preset_id"], preset_id)
        self.assertEqual(
            upgraded["family"],
            "agent.run.composition_preset.sequential_trusted_host.v5",
        )
        self.assertEqual(upgraded["computer_selection_id"], COMPUTER_SELECTION_ID)
        self.assertNotIn("computer_resource_reference", upgraded)
        self.assertEqual(upgraded["image_generation_provider_id"], "image.provider")
        self.assertEqual(upgraded["web_search_provider_id"], "search.provider")
        self.assertEqual(current.json(), upgraded)
        self.assertEqual(listing.json()["default"]["preset_revision"], upgraded["revision"])

    def test_explicit_v4_upgrade_rejects_a_revision_used_by_nonterminal_turn(self) -> None:
        preset_id = "preset_22222222222222222222222222222222"
        revision = "rev_22222222222222222222222222222222"
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                SQLiteSequentialAgentRunCompositionPresetStore(connection).create(
                    preset_id=preset_id,
                    document=SequentialAgentRunCompositionPresetDocumentV4(
                        **document_body(),
                        image_generation_provider_id=None,
                        image_generation_provider_plugin_id=None,
                        image_generation_model_id=None,
                        web_search_provider_id=None,
                        web_search_provider_plugin_id=None,
                        web_search_model_id=None,
                    ),
                    revision=revision,
                    timestamp="2026-09-05T11:00:00.000Z",
                )
                connection.commit()
            mounted_runtime = mount_plugin_runtime(
                home=app_home,
                loading_result=PluginRuntimeLoadingResult.empty(),
                source_roots=(),
            )
            client = TestClient(
                route_app(
                    endpoint=AppSequentialAgentRunCompositionPresetEndpoint(
                        app_home=app_home,
                        plugin_source_roots=(),
                        mounted_runtime=mounted_runtime,
                    )
                )
            )
            with (
                patch.object(
                    MountedComputerResourceCatalog,
                    "resolve_current_selection_id_for_resource_reference",
                    return_value=ComputerSelectionId(value=COMPUTER_SELECTION_ID),
                ),
                patch(
                    "branespace.data_layer.sqlite.conversation_agent_turns.store."
                    "SQLiteAgentSessionTurnStore.has_nonterminal_for_preset_revision",
                    return_value=True,
                ),
            ):
                response = client.put(
                    f"{PATH}/{preset_id}",
                    headers=AUTHORIZATION,
                    json={**document_body(), "expected_revision": revision},
                )
            current = client.get(f"{PATH}/{preset_id}", headers=AUTHORIZATION)

        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(
            current.json()["family"],
            "agent.run.composition_preset.sequential_trusted_host.v4",
        )
        self.assertEqual(current.json()["revision"], revision)
        self.assertEqual(
            current.json()["computer_resource_reference"],
            COMPUTER_RESOURCE,
        )

    def test_explicit_v4_upgrade_checks_fence_under_the_replacement_write_lock(self) -> None:
        preset_id = "preset_33333333333333333333333333333333"
        revision = "rev_33333333333333333333333333333333"
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            path = database_path(app_home)
            with closing(connect_database(path)) as connection:
                SQLiteSequentialAgentRunCompositionPresetStore(connection).create(
                    preset_id=preset_id,
                    document=SequentialAgentRunCompositionPresetDocumentV4(
                        **document_body(),
                        image_generation_provider_id=None,
                        image_generation_provider_plugin_id=None,
                        image_generation_model_id=None,
                        web_search_provider_id=None,
                        web_search_provider_plugin_id=None,
                        web_search_model_id=None,
                    ),
                    revision=revision,
                    timestamp="2026-09-05T00:00:00.000Z",
                )
                connection.commit()
            mounted_runtime = mount_plugin_runtime(
                home=app_home,
                loading_result=PluginRuntimeLoadingResult.empty(),
                source_roots=(),
            )
            client = TestClient(
                route_app(
                    endpoint=AppSequentialAgentRunCompositionPresetEndpoint(
                        app_home=app_home,
                        plugin_source_roots=(),
                        mounted_runtime=mounted_runtime,
                    )
                )
            )
            original_fence = SQLiteAgentSessionTurnStore.has_nonterminal_for_preset_revision
            fence_observations: list[bool] = []

            def observe_fence(store, *, preset_id: str, preset_revision: str) -> bool:
                fence_observations.append(store._connection.in_transaction)
                with closing(connect_database(path)) as competing_connection:
                    competing_connection.execute("PRAGMA busy_timeout = 0")
                    with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                        competing_connection.execute("BEGIN IMMEDIATE")
                return original_fence(
                    store,
                    preset_id=preset_id,
                    preset_revision=preset_revision,
                )

            with (
                patch.object(
                    MountedComputerResourceCatalog,
                    "resolve_current_selection_id_for_resource_reference",
                    return_value=ComputerSelectionId(value=COMPUTER_SELECTION_ID),
                ),
                patch.object(
                    SQLiteAgentSessionTurnStore,
                    "has_nonterminal_for_preset_revision",
                    autospec=True,
                    side_effect=observe_fence,
                ),
            ):
                response = client.put(
                    f"{PATH}/{preset_id}",
                    headers=AUTHORIZATION,
                    json={**document_body(), "expected_revision": revision},
                )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(fence_observations, [True])

    def test_v5_edit_rejects_a_revision_used_by_a_nonterminal_turn(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            mounted_runtime = mount_plugin_runtime(
                home=app_home,
                loading_result=PluginRuntimeLoadingResult.empty(),
                source_roots=(),
            )
            client = TestClient(
                route_app(
                    endpoint=AppSequentialAgentRunCompositionPresetEndpoint(
                        app_home=app_home,
                        plugin_source_roots=(),
                        mounted_runtime=mounted_runtime,
                    )
                )
            )
            with patch.object(
                MountedComputerResourceCatalog,
                "resolve_current_selection_id_for_resource_reference",
                return_value=ComputerSelectionId(value=COMPUTER_SELECTION_ID),
            ):
                created = client.post(
                    PATH,
                    headers=AUTHORIZATION,
                    json=document_body(),
                ).json()["preset"]
                with patch.object(
                    SQLiteAgentSessionTurnStore,
                    "has_nonterminal_for_preset_revision",
                    return_value=True,
                ) as revision_use:
                    no_op = client.put(
                        f"{PATH}/{created['preset_id']}",
                        headers=AUTHORIZATION,
                        json={
                            **document_body(),
                            "expected_revision": created["revision"],
                        },
                    )
                    response = client.put(
                        f"{PATH}/{created['preset_id']}",
                        headers=AUTHORIZATION,
                        json={
                            **document_body(display_name="Unsafe edit"),
                            "expected_revision": created["revision"],
                        },
                    )
            current = client.get(
                f"{PATH}/{created['preset_id']}",
                headers=AUTHORIZATION,
            )

        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(no_op.status_code, 200, no_op.text)
        self.assertFalse(no_op.json()["changed"])
        revision_use.assert_called_once()
        self.assertEqual(current.json()["revision"], created["revision"])
        self.assertEqual(current.json()["display_name"], created["display_name"])

    def test_delete_rejects_an_exact_nonterminal_revision_without_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            mounted_runtime = mount_plugin_runtime(
                home=app_home,
                loading_result=PluginRuntimeLoadingResult.empty(),
                source_roots=(),
            )
            client = TestClient(
                route_app(
                    endpoint=AppSequentialAgentRunCompositionPresetEndpoint(
                        app_home=app_home,
                        plugin_source_roots=(),
                        mounted_runtime=mounted_runtime,
                    )
                )
            )
            with patch.object(
                MountedComputerResourceCatalog,
                "resolve_current_selection_id_for_resource_reference",
                return_value=ComputerSelectionId(value=COMPUTER_SELECTION_ID),
            ):
                created = client.post(
                    PATH,
                    headers=AUTHORIZATION,
                    json=document_body(),
                ).json()["preset"]
            defaulted = client.put(
                f"{PATH}/default",
                headers=AUTHORIZATION,
                json={
                    "preset_id": created["preset_id"],
                    "expected_revision": created["revision"],
                },
            ).json()["default"]
            with closing(connect_database(database_path(app_home))) as connection:
                events_before = SQLiteEventStore(connection).list_events()
            with patch.object(
                SQLiteAgentSessionTurnStore,
                "has_nonterminal_for_preset_revision",
                return_value=True,
            ):
                blocked = client.request(
                    "DELETE",
                    f"{PATH}/{created['preset_id']}",
                    headers=AUTHORIZATION,
                    json={"expected_revision": created["revision"]},
                )
            current = client.get(
                f"{PATH}/{created['preset_id']}",
                headers=AUTHORIZATION,
            )
            listing = client.get(PATH, headers=AUTHORIZATION)
            with closing(connect_database(database_path(app_home))) as connection:
                events_after = SQLiteEventStore(connection).list_events()
            with patch.object(
                SQLiteAgentSessionTurnStore,
                "has_nonterminal_for_preset_revision",
                return_value=False,
            ):
                allowed = client.request(
                    "DELETE",
                    f"{PATH}/{created['preset_id']}",
                    headers=AUTHORIZATION,
                    json={"expected_revision": created["revision"]},
                )

        self.assertEqual(blocked.status_code, 409, blocked.text)
        self.assertEqual(current.json()["status"], "active")
        self.assertEqual(current.json()["revision"], created["revision"])
        self.assertEqual(listing.json()["default"], defaulted)
        self.assertEqual(events_after, events_before)
        self.assertEqual(allowed.status_code, 200, allowed.text)
        self.assertEqual(allowed.json()["preset"]["status"], "deleted")

    def test_authority_precedes_invalid_path_body_query_and_endpoint_work(self) -> None:
        endpoint = _RecordingEndpoint()
        denied = TestClient(route_app(endpoint=endpoint, verifier=_FakeAuthorityVerifier(False)))

        invalid_write = denied.put(
            f"{PATH}/private%24sentinel",
            headers=AUTHORIZATION,
            content="private-sentinel-not-json",
        )
        invalid_query = denied.get(
            f"{PATH}?private-sentinel=raw",
            headers=AUTHORIZATION,
        )

        for response in (invalid_write, invalid_query):
            self.assertEqual(response.status_code, 401, response.text)
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertNotIn("private-sentinel", response.text)
        self.assertEqual(endpoint.calls, [])


def document_body(
    *,
    display_name: str = "Autonomous workspace",
    model_id: str = "gpt-5.6",
    memory_mode: str = "disabled",
) -> dict[str, Any]:
    memory_bound = memory_mode == "bound"
    return {
        "display_name": display_name,
        "agent_provider_id": "ai.branespace.core.agentic_engine.agent_run",
        "agent_provider_plugin_id": "ai.branespace.core.agentic_engine",
        "model_provider_id": "ai.branespace.provider.openai.default",
        "model_provider_plugin_id": "ai.branespace.provider.openai",
        "model_id": model_id,
        "memory_mode": memory_mode,
        "memory_plugin_id": ("ai.branespace.memory.default" if memory_bound else None),
        "memory_recall_provider_id": (
            "ai.branespace.memory.default.recall" if memory_bound else None
        ),
        "memory_observe_provider_id": (
            "ai.branespace.memory.default.observe" if memory_bound else None
        ),
        "memory_scope_id": "research" if memory_bound else None,
        "computer_resource_reference": COMPUTER_RESOURCE,
    }


def route_app(*, endpoint: object, verifier: object | None = None) -> object:
    status = KernelStatus(
        checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
    )
    return create_asgi_app(
        services=HttpServices(
            status_service=StaticStatusService(status),
            local_http_command_authority_verifier=verifier or _FakeAuthorityVerifier(True),
            sequential_agent_run_composition_preset_endpoint=endpoint,
        )
    )


class _FakeAuthorityVerifier:
    def __init__(self, allowed: bool) -> None:
        self._allowed = allowed

    def verify(
        self,
        *,
        authorization_header: str | None,
    ) -> LocalHttpCommandAuthorityDecision:
        return LocalHttpCommandAuthorityDecision(
            allowed=self._allowed,
            reason="allowed" if self._allowed else "authority rejected",
            authority_scope="local-node:test" if self._allowed else None,
        )


class _RecordingEndpoint:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def __getattr__(self, name: str):
        def record(**kwargs: Any) -> object:
            self.calls.append((name, kwargs))
            raise AssertionError("endpoint must not be reached")

        return record


if __name__ == "__main__":
    unittest.main()
