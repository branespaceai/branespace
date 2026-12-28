from __future__ import annotations

import tempfile
import unittest
from contextlib import ExitStack, closing
from pathlib import Path
from typing import Any
from unittest.mock import patch

from fastapi.testclient import TestClient
from pydantic import ValidationError

from branespace.app.server.features.model_embedding_target_presets.composition import (
    AppModelEmbeddingTargetPresetEndpoint,
)
from branespace.app.services.extensions.runtime import PluginRuntimeLoadingResult
from branespace.surfaces.http.features.model_embedding_target_presets.schemas import (
    ModelEmbeddingTargetPresetDocumentRequest,
)
from tests.support.http.fakes import SimpleAuthorityVerifier as _AuthorityVerifier
from tests.support.http.presets import (
    UnexpectedPresetEndpoint,
    assert_preset_events,
    invalid_requests,
    preset_app,
    preset_requests,
    set_default_and_reject_stale,
)
from tests.support.substrate.home import initialized_home

PATH = "/api/v1/model-embedding-target-presets"
AUTHORIZATION = {"Authorization": "Bearer local-secret"}


class HttpModelEmbeddingTargetPresetTests(unittest.TestCase):
    def test_schema_is_closed_and_strict(self) -> None:
        accepted = ModelEmbeddingTargetPresetDocumentRequest.model_validate(document_body())
        self.assertEqual(accepted.embedding_model_id, "org-embed-v1")
        for rejected in (
            {**document_body(), "embedding_model_id": 7},
            {**document_body(), "api_key": "must-not-be-here"},
            {key: value for key, value in document_body().items() if key != "embedding_model_id"},
        ):
            with self.subTest(rejected=rejected), self.assertRaises(ValidationError):
                ModelEmbeddingTargetPresetDocumentRequest.model_validate(rejected)

    def test_real_endpoint_supports_cas_default_tombstone_and_no_store(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as stack:
            home = initialized_home(Path(tmpdir))
            client = _local_client(stack, home)

            request = preset_requests(self, client, AUTHORIZATION)
            preset = request("POST", PATH, json=document_body())["preset"]
            self.assertEqual(preset["availability"], "unavailable")
            self.assertIsNone(preset["resolved_vector_space_digest"])

            set_default_and_reject_stale(
                request, PATH, preset, document_body(display_name="Updated")
            )
            self.assertEqual(request("GET", PATH)["presets"], [preset])
            deleted = request(
                "DELETE",
                f"{PATH}/{preset['preset_id']}",
                json={"expected_revision": preset["revision"]},
            )
            self.assertEqual(deleted["preset"]["status"], "deleted")
            empty = request("GET", PATH)
            self.assertIsNone(empty["default"])
            self.assertEqual(empty["presets"], [])
            assert_preset_events(
                self,
                home,
                lambda event: event.event_type.startswith("kernel.model.embedding_target_preset."),
            )

    def test_default_endpoint_selects_storage_once_for_its_lifetime(self) -> None:
        from branespace.app.server.features.model_embedding_target_presets import (
            composition as storage,
        )

        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as stack:
            home = initialized_home(Path(tmpdir))
            with patch.object(
                storage, "select_core_storage", wraps=storage.select_core_storage
            ) as select:
                with _local_client(stack, home) as client:
                    created = client.post(PATH, headers=AUTHORIZATION, json=document_body())
                    self.assertEqual(created.status_code, 200, created.text)
                    listed = client.get(PATH, headers=AUTHORIZATION)
                    self.assertEqual(listed.status_code, 200, listed.text)
                self.assertEqual(select.call_count, 1)

    def _recording_client(self, *, allowed=True):
        endpoint = UnexpectedPresetEndpoint()
        client = TestClient(route_app(endpoint, allowed=allowed))
        return endpoint, self.enterContext(closing(client))

    def test_authority_precedes_validation_and_idempotency_is_rejected(self) -> None:
        _, denied = self._recording_client(allowed=False)
        response, invalid_query = invalid_requests(denied, PATH, AUTHORIZATION)
        self.assertEqual(response.status_code, 401, response.text)
        self.assertEqual(invalid_query.status_code, 401, invalid_query.text)
        self.assertNotIn("private-sentinel", response.text)
        self.assertNotIn("private-sentinel", invalid_query.text)

        endpoint, client = self._recording_client()
        duplicate = client.post(
            PATH,
            headers=[
                ("Authorization", "Bearer local-secret"),
                ("Authorization", "Bearer other-secret"),
            ],
            json=document_body(),
        )
        idempotency = client.post(
            PATH,
            headers={**AUTHORIZATION, "Idempotency-Key": "unexpected"},
            json=document_body(),
        )
        self.assertEqual(duplicate.status_code, 401, duplicate.text)
        self.assertEqual(idempotency.status_code, 422, idempotency.text)
        self.assertEqual(endpoint.calls, [])
        for rejected in (response, invalid_query, duplicate, idempotency):
            self.assertEqual(rejected.headers["cache-control"], "no-store")

    def test_body_is_bounded_closed_and_does_not_echo_rejected_values(self) -> None:
        endpoint, client = self._recording_client()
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

        self.assertEqual(extra.status_code, 422, extra.text)
        self.assertNotIn("private-sentinel", extra.text)
        self.assertNotIn('"raw"', extra.text)
        self.assertEqual(oversized.status_code, 413, oversized.text)
        self.assertEqual(endpoint.calls, [])
        for rejected in (extra, oversized):
            self.assertEqual(rejected.headers["cache-control"], "no-store")


def _local_client(stack: ExitStack, home: Path) -> TestClient:
    endpoint = stack.enter_context(
        AppModelEmbeddingTargetPresetEndpoint(
            app_home=home,
            plugin_source_roots=(),
            runtime_snapshot=PluginRuntimeLoadingResult.empty(),
        )
    )
    return stack.enter_context(closing(TestClient(route_app(endpoint))))


def document_body(*, display_name: str = "Organization embeddings") -> dict[str, Any]:
    return {
        "display_name": display_name,
        "embedding_provider_id": "com.example.enterprise.embedding",
        "embedding_provider_plugin_id": "com.example.enterprise.provider",
        "embedding_model_id": "org-embed-v1",
    }


def route_app(endpoint: object, *, allowed: bool = True) -> object:
    return preset_app(
        verifier=_AuthorityVerifier(allowed),
        model_embedding_target_preset_endpoint=endpoint,
    )


if __name__ == "__main__":
    unittest.main()
