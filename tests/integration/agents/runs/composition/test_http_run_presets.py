from __future__ import annotations

import tempfile
import unittest
from contextlib import ExitStack, closing
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from fastapi.testclient import TestClient
from pydantic import ValidationError

from branespace.app.server.features.agents.agent_run_composition_presets.composition import (
    AppAgentRunCompositionPresetEndpoint,
)
from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadingResult,
    load_plugin_runtime_providers,
)
from branespace.kernel.domain.agents.presets.composition_presets import (
    AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
)
from branespace.surfaces.http.features.agents.agent_run_composition_presets.schemas import (
    AgentRunCompositionPresetDocumentRequest,
)
from tests.support.http.fakes import SimpleAuthorityVerifier as _FakeAuthorityVerifier
from tests.support.http.presets import (
    UnexpectedPresetEndpoint,
    assert_preset_events,
    invalid_requests,
    preset_app,
    preset_requests,
    set_default_and_reject_stale,
)
from tests.support.models.provider_options import (
    PROVIDER_ID,
    PROVIDER_PLUGIN_ID,
    _build_fixture,
    _resolver_body,
)
from tests.support.substrate.home import initialized_home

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
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as stack:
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
                runtime_snapshot=stack.enter_context(
                    load_plugin_runtime_providers(home=fixture.app_home, plugin_source_roots=roots)
                ),
            )
            client = stack.enter_context(closing(TestClient(route_app(endpoint=endpoint))))
            stack.enter_context(client)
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
            _, app = _local_app(tmpdir)
            with closing(TestClient(app)) as client, client:

                def create(name):
                    result = client.post(
                        PATH, headers=AUTHORIZATION, json=document_body(display_name=name)
                    )
                    self.assertEqual(result.status_code, 200, result.text)
                    preset = result.json()["preset"]
                    path = f"{PATH}/{preset['preset_id']}/reasoning-effort/model-only"
                    return path, preset["revision"]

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

                def update(**changes):
                    return client.put(first, headers=AUTHORIZATION, json=current | changes)

                changed = update()
                self.assertEqual(changed.status_code, 200, changed.text)
                self.assertEqual(read(first, revision), "high")
                self.assertIsNone(read(second, other_revision))
                self.assertEqual(update().status_code, 409)
                self.assertEqual(update(effort="bogus").status_code, 422)
                self.assertEqual(update(expected_revision=other_revision).status_code, 409)
                self.assertEqual(update(expected_effort="high", effort=None).status_code, 200)
                self.assertIsNone(read(first, revision))

    def test_real_endpoint_supports_cas_default_tombstone_and_no_store(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as stack:
            app_home, app = _local_app(tmpdir)
            client = stack.enter_context(closing(TestClient(app)))

            request = preset_requests(self, client, AUTHORIZATION)
            created_body = request(
                "POST",
                PATH,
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
            preset = created_body["preset"]
            self.assertTrue(created_body["changed"])
            self.assertEqual(preset["availability"], "unavailable")
            self.assertEqual(preset["status"], "active")
            self.assertEqual(preset["model_provider_id"], "ai.branespace.provider.ollama.local")
            self.assertEqual(preset["model_id"], "qwen3.8:27b-mxfp8")

            default_identity = set_default_and_reject_stale(
                request, PATH, preset, document_body(display_name="Updated")
            )
            preset_path = f"{PATH}/{preset['preset_id']}"
            replaced = request(
                "PUT",
                preset_path,
                json={
                    **document_body(display_name="Updated", model_id="qwen3:8b"),
                    "expected_revision": preset["revision"],
                },
            )["preset"]
            self.assertNotEqual(replaced["revision"], preset["revision"])

            listed = request("GET", f"{PATH}?limit=100")
            self.assertEqual(listed["presets"], [replaced])
            self.assertEqual(listed["default"], default_identity)

            cleared = request(
                "DELETE",
                f"{PATH}/default",
                json={
                    "expected_preset_id": default_identity["preset_id"],
                    "expected_preset_revision": default_identity["preset_revision"],
                },
            )
            self.assertIsNone(cleared["default"])
            deleted = request(
                "DELETE", preset_path, json={"expected_revision": replaced["revision"]}
            )
            self.assertEqual(deleted["preset"]["status"], "deleted")
            self.assertEqual(request("GET", preset_path)["status"], "deleted")
            self.assertEqual(request("GET", PATH)["presets"], [])
            assert_preset_events(
                self,
                app_home,
                lambda event: event.source == AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
            )

    def _client(self, endpoint, *, verifier=None):
        app = route_app(endpoint=endpoint, verifier=verifier)
        return self.enterContext(closing(TestClient(app)))

    def test_authority_precedes_path_body_query_and_endpoint_work(self) -> None:
        endpoint = UnexpectedPresetEndpoint()
        denied = self._client(endpoint, verifier=_FakeAuthorityVerifier(False))
        invalid_write, invalid_query = invalid_requests(denied, PATH, AUTHORIZATION)

        duplicate = self._client(endpoint).post(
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
        endpoint = UnexpectedPresetEndpoint()
        client = self._client(endpoint)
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


def _local_app(tmpdir):
    home = initialized_home(tmpdir)
    endpoint = AppAgentRunCompositionPresetEndpoint(
        app_home=home,
        plugin_source_roots=(),
        runtime_snapshot=PluginRuntimeLoadingResult.empty(),
    )
    return home, route_app(endpoint=endpoint)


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
    return preset_app(
        verifier=verifier or _FakeAuthorityVerifier(True),
        agent_run_composition_preset_endpoint=endpoint,
    )


if __name__ == "__main__":
    unittest.main()
