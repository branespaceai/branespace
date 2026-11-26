from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from fastapi.testclient import TestClient
from pydantic import ValidationError

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.server.features.agents.agent_run_composition_presets.composition import (
    AppAgentRunCompositionPresetEndpoint,
)
from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadingResult,
    load_plugin_runtime_providers,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.presets.composition_presets import (
    AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
)
from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.agents.agent_run_composition_presets.schemas import (
    AgentRunCompositionPresetDocumentRequest,
)
from tests.support.http.fakes import StaticStatusService
from tests.support.models.provider_options import (
    PROVIDER_ID,
    PROVIDER_PLUGIN_ID,
    _build_fixture,
    _resolver_body,
)

PATH = "/api/v1/agent-run-composition-presets"
AUTHORIZATION = {"Authorization": "Bearer local-secret"}


class HttpAgentRunCompositionPresetSchemaTests(unittest.TestCase):
    def test_document_is_closed_and_strict(self) -> None:
        accepted = AgentRunCompositionPresetDocumentRequest.model_validate(document_body())
        self.assertEqual(accepted.model_id, "llama3.2")

        for rejected in (
            {**document_body(), "model_id": 7},
            {**document_body(), "private-sentinel": "raw"},
            {key: value for key, value in document_body().items() if key != "model_id"},
        ):
            with self.subTest(rejected=rejected), self.assertRaises(ValidationError):
                AgentRunCompositionPresetDocumentRequest.model_validate(rejected)


class HttpAgentRunCompositionPresetRouteTests(unittest.TestCase):
    def test_review_lists_image_input_from_the_exact_provider_option(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(
                Path(tmpdir),
                capability_name="model.infer",
                resolver_body=_resolver_body(
                    return_source=(
                        "return _envelope([{'model_id': query.requested_model_id, 'availability': 'available', "
                        "'resolved_target': None, 'supports_image_input': True}])"
                    )
                ),
            )
            roots = (fixture.plugin_source_root,)
            endpoint = AppAgentRunCompositionPresetEndpoint(
                app_home=fixture.app_home,
                plugin_source_roots=roots,
                runtime_snapshot=load_plugin_runtime_providers(
                    home=fixture.app_home, plugin_source_roots=roots
                ),
            )
            client = TestClient(route_app(endpoint=endpoint))
            document = document_body(model_id="gemma4:latest") | {
                "model_provider_id": PROVIDER_ID,
                "model_provider_plugin_id": PROVIDER_PLUGIN_ID,
            }
            self.assertEqual(
                client.post(PATH, headers=AUTHORIZATION, json=document).status_code, 200
            )
            agent_binding = SimpleNamespace(
                agent_provider_plugin_id=document["agent_provider_plugin_id"],
                model_provider_plugin_id=PROVIDER_PLUGIN_ID,
            )
            availability = "branespace.app.services.agents.composition_presets.availability"
            with (
                patch(
                    f"{availability}.prepare_agent_run_surface_binding", return_value=agent_binding
                ),
                patch(f"{availability}.compaction_configuration_error", return_value=None),
            ):
                legacy = client.get(PATH, headers=AUTHORIZATION)
                review = client.get(
                    PATH,
                    headers=AUTHORIZATION
                    | {"Accept": "application/json; profile=model-input-support"},
                )
            self.assertEqual(review.status_code, 200, review.text)
            self.assertEqual(legacy.status_code, 200, legacy.text)
            (legacy_row,) = legacy.json()["presets"]
            self.assertEqual(legacy_row["availability"], "available")
            self.assertEqual(legacy_row["model_id"], "gemma4:latest")
            self.assertNotIn("supports_image_input", legacy_row)
            self.assertEqual(
                review.json()["presets"], [legacy_row | {"supports_image_input": True}]
            )
            self.assertEqual(fixture.provider_call_count, 0)

    def test_reasoning_preferences_are_independent_revision_checked_and_durable(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_selected_core(home)
            endpoint = AppAgentRunCompositionPresetEndpoint(
                app_home=home,
                plugin_source_roots=(),
                runtime_snapshot=PluginRuntimeLoadingResult.empty(),
            )
            with TestClient(route_app(endpoint=endpoint)) as client:

                def create(name):
                    result = client.post(
                        PATH, headers=AUTHORIZATION, json=document_body(display_name=name)
                    )
                    self.assertEqual(result.status_code, 200, result.text)
                    preset = result.json()["preset"]
                    return f"{PATH}/{preset['preset_id']}/reasoning-effort/model-only", preset[
                        "revision"
                    ]

                first, revision = create("Fast")
                second, other_revision = create("Thorough")
                current = {"expected_revision": revision, "expected_effort": None, "effort": "high"}
                self.assertEqual(client.put(first, json=current).status_code, 401)

                def read(path, rev):
                    response = client.get(path, headers=AUTHORIZATION, params={"revision": rev})
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertEqual(response.headers["cache-control"], "no-store")
                    return response.json()["effort"]

                self.assertIsNone(read(first, revision))
                changed = client.put(first, headers=AUTHORIZATION, json=current)
                self.assertEqual(changed.status_code, 200, changed.text)
                self.assertEqual(read(first, revision), "high")
                self.assertIsNone(read(second, other_revision))
                self.assertEqual(
                    client.put(first, headers=AUTHORIZATION, json=current).status_code, 409
                )
                self.assertEqual(
                    client.put(
                        first, headers=AUTHORIZATION, json=current | {"effort": "bogus"}
                    ).status_code,
                    422,
                )
                self.assertEqual(
                    client.put(
                        first,
                        headers=AUTHORIZATION,
                        json=current | {"expected_revision": other_revision},
                    ).status_code,
                    409,
                )
                self.assertEqual(
                    client.put(
                        first,
                        headers=AUTHORIZATION,
                        json=current | {"expected_effort": "high", "effort": None},
                    ).status_code,
                    200,
                )
                self.assertIsNone(read(first, revision))

    def test_real_endpoint_supports_cas_default_tombstone_and_no_store(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            initialize_selected_core(app_home)
            endpoint = AppAgentRunCompositionPresetEndpoint(
                app_home=app_home,
                plugin_source_roots=(),
                runtime_snapshot=PluginRuntimeLoadingResult.empty(),
            )
            client = TestClient(route_app(endpoint=endpoint))

            created = client.post(
                PATH,
                headers=AUTHORIZATION,
                json={
                    **document_body(
                        display_name="Ollama qwen3.8 27b mxfp8",
                        model_id="qwen3.8:27b-mxfp8",
                    ),
                    "agent_provider_id": "ai.branespace.core.agentic_engine.agent_run",
                    "agent_provider_plugin_id": "ai.branespace.core.agentic_engine",
                    "model_provider_id": "ai.branespace.provider.ollama.local",
                },
            )
            self.assertEqual(created.status_code, 200, created.text)
            created_body = created.json()
            preset = created_body["preset"]
            self.assertTrue(created_body["changed"])
            self.assertEqual(preset["availability"], "unavailable")
            self.assertEqual(preset["status"], "active")
            self.assertEqual(
                preset["model_provider_id"],
                "ai.branespace.provider.ollama.local",
            )
            self.assertEqual(preset["model_id"], "qwen3.8:27b-mxfp8")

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
                events = tuple(
                    event
                    for event in SQLiteEventStore(connection).list_events()
                    if event.source == AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE
                )
                idempotency_count = connection.execute(
                    "SELECT count(*) FROM command_idempotency"
                ).fetchone()[0]

        self.assertEqual(tombstone.status_code, 200, tombstone.text)
        self.assertEqual(tombstone.json()["status"], "deleted")
        self.assertEqual(empty.json()["presets"], [])
        self.assertEqual({event.actor_id for event in events}, {"local.node.operator"})
        self.assertEqual({event.payload["command_origin"] for event in events}, {"local.http"})
        self.assertEqual(idempotency_count, 0)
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

    def test_authority_precedes_path_body_query_and_endpoint_work(self) -> None:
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

        duplicate = TestClient(route_app(endpoint=endpoint)).post(
            PATH,
            headers=[
                ("Authorization", "Bearer local-secret"),
                ("Authorization", "Bearer other-secret"),
            ],
            json=document_body(),
        )

        for response in (invalid_write, invalid_query, duplicate):
            self.assertEqual(response.status_code, 401, response.text)
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertNotIn("private-sentinel", response.text)
        self.assertEqual(endpoint.calls, [])

    def test_body_is_bounded_closed_and_rejects_idempotency_header(self) -> None:
        endpoint = _RecordingEndpoint()
        client = TestClient(route_app(endpoint=endpoint))
        extra = client.post(
            PATH,
            headers=AUTHORIZATION,
            json={**document_body(), "private-sentinel": "raw"},
        )
        oversized = client.post(
            PATH,
            headers=AUTHORIZATION,
            content="{" + " " * 5_000,
        )
        idempotency = client.post(
            PATH,
            headers={**AUTHORIZATION, "Idempotency-Key": "unexpected"},
            json=document_body(),
        )

        self.assertEqual(extra.status_code, 422, extra.text)
        self.assertNotIn("private-sentinel", extra.text)
        self.assertNotIn('"raw"', extra.text)
        self.assertEqual(oversized.status_code, 413, oversized.text)
        self.assertEqual(idempotency.status_code, 422, idempotency.text)
        self.assertEqual(endpoint.calls, [])
        for response in (extra, oversized, idempotency):
            self.assertEqual(response.headers["cache-control"], "no-store")


def document_body(
    *,
    display_name: str = "Local starter",
    model_id: str = "llama3.2",
) -> dict[str, Any]:
    return {
        "display_name": display_name,
        "agent_provider_id": "ai.branespace.agent.single_move.default",
        "agent_provider_plugin_id": "ai.branespace.agent.single_move",
        "model_provider_id": "ai.branespace.provider.ollama.default",
        "model_provider_plugin_id": "ai.branespace.provider.ollama",
        "model_id": model_id,
    }


def route_app(
    *,
    endpoint: object,
    verifier: object | None = None,
) -> object:
    status = KernelStatus(
        checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
    )
    return create_asgi_app(
        services=HttpServices(
            status_service=StaticStatusService(status),
            local_http_command_authority_verifier=verifier or _FakeAuthorityVerifier(True),
            agent_run_composition_preset_endpoint=endpoint,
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
