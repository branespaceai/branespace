from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from pydantic import ValidationError

from branespace.app.server.features.sequential_agent_run_composition_presets import (
    AppSequentialAgentRunCompositionPresetEndpoint,
)
from branespace.app.services.plugin_runtime import (
    PluginRuntimeLoadingResult,
    mount_plugin_runtime,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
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
        ):
            with self.subTest(rejected=rejected), self.assertRaises(ValidationError):
                SequentialAgentRunCompositionPresetDocumentRequest.model_validate(rejected)


class HttpSequentialAgentRunCompositionPresetRouteTests(unittest.TestCase):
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
                "agent.run.composition_preset.sequential_trusted_host.v4",
            )
            self.assertEqual(
                preset["execution_profile"],
                "agent.run.sequential.conversation_tools_trusted_host.v4",
            )
            self.assertEqual(preset["memory_mode"], "bound")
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
                "agent.run.composition_preset.sequential_trusted_host.v4",
            )
            self.assertEqual(replaced_preset["memory_mode"], "disabled")
            self.assertNotEqual(replaced_preset["revision"], preset["revision"])

            listed = client.get(f"{PATH}?limit=100", headers=AUTHORIZATION)
            self.assertEqual(listed.status_code, 200, listed.text)
            self.assertEqual(listed.json()["presets"], [replaced_preset])
            self.assertEqual(listed.json()["default"], default_identity)

            cleared = client.request(
                "DELETE",
                f"{PATH}/default",
                headers=AUTHORIZATION,
                json={
                    "expected_preset_id": default_identity["preset_id"],
                    "expected_preset_revision": default_identity["preset_revision"],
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
            "agent.run.composition_preset.sequential_trusted_host.v4",
        )
        self.assertEqual(
            preset["execution_profile"],
            "agent.run.sequential.conversation_tools_trusted_host.v4",
        )
        self.assertEqual(preset["model_provider_id"], "ai.branespace.provider.ollama.local")
        self.assertEqual(preset["model_id"], "qwen3.8:27b-mxfp8")
        self.assertEqual(response.headers["cache-control"], "no-store")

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
