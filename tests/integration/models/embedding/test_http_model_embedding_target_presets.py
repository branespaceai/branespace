from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from typing import Any
from unittest.mock import patch

from fastapi.testclient import TestClient
from pydantic import ValidationError

from branespace.app.server.features.model_embedding_target_presets.composition import (
    AppModelEmbeddingTargetPresetEndpoint,
)
from branespace.app.services.extensions.runtime import PluginRuntimeLoadingResult
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.model_embedding_target_presets.schemas import (
    ModelEmbeddingTargetPresetDocumentRequest,
)
from tests.support.http.fakes import StaticStatusService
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
        with tempfile.TemporaryDirectory() as tmpdir:
            home = initialized_home(Path(tmpdir))
            endpoint = self.enterContext(
                AppModelEmbeddingTargetPresetEndpoint(
                    app_home=home,
                    plugin_source_roots=(),
                    runtime_snapshot=PluginRuntimeLoadingResult.empty(),
                )
            )
            client = TestClient(route_app(endpoint))

            created = client.post(PATH, headers=AUTHORIZATION, json=document_body())
            self.assertEqual(created.status_code, 200, created.text)
            preset = created.json()["preset"]
            self.assertEqual(preset["availability"], "unavailable")
            self.assertIsNone(preset["resolved_vector_space_digest"])

            defaulted = client.put(
                f"{PATH}/default",
                headers=AUTHORIZATION,
                json={
                    "preset_id": preset["preset_id"],
                    "expected_revision": preset["revision"],
                },
            )
            self.assertEqual(defaulted.status_code, 200, defaulted.text)

            stale = client.put(
                f"{PATH}/{preset['preset_id']}",
                headers=AUTHORIZATION,
                json={
                    **document_body(display_name="Updated"),
                    "expected_revision": "rev_00000000000000000000000000000000",
                },
            )
            self.assertEqual(stale.status_code, 409, stale.text)

            listed = client.get(PATH, headers=AUTHORIZATION)
            self.assertEqual(listed.status_code, 200, listed.text)
            self.assertEqual(listed.json()["presets"], [preset])

            deleted = client.request(
                "DELETE",
                f"{PATH}/{preset['preset_id']}",
                headers=AUTHORIZATION,
                json={"expected_revision": preset["revision"]},
            )
            self.assertEqual(deleted.status_code, 200, deleted.text)
            empty = client.get(PATH, headers=AUTHORIZATION)
            with closing(connect_database(database_path(home))) as connection:
                events = tuple(
                    event
                    for event in SQLiteEventStore(connection).list_events()
                    if event.event_type.startswith("kernel.model.embedding_target_preset.")
                )
                idempotency_count = connection.execute(
                    "SELECT count(*) FROM command_idempotency"
                ).fetchone()[0]

        self.assertEqual(deleted.json()["preset"]["status"], "deleted")
        self.assertIsNone(empty.json()["default"])
        self.assertEqual(empty.json()["presets"], [])
        self.assertEqual({event.actor_id for event in events}, {"local.node.operator"})
        self.assertEqual(
            {event.payload["command_origin"] for event in events},
            {"local.http"},
        )
        self.assertEqual(idempotency_count, 0)
        for response in (created, defaulted, stale, listed, deleted, empty):
            self.assertEqual(response.headers["cache-control"], "no-store")

    def test_default_endpoint_selects_storage_once_for_its_lifetime(self) -> None:
        from branespace.app.server.features.model_embedding_target_presets import (
            composition as storage,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            home = initialized_home(Path(tmpdir))
            with patch.object(
                storage, "select_core_storage", wraps=storage.select_core_storage
            ) as select:
                endpoint = self.enterContext(
                    AppModelEmbeddingTargetPresetEndpoint(
                        app_home=home,
                        plugin_source_roots=(),
                        runtime_snapshot=PluginRuntimeLoadingResult.empty(),
                    )
                )
                with TestClient(route_app(endpoint)) as client:
                    created = client.post(PATH, headers=AUTHORIZATION, json=document_body())
                    self.assertEqual(created.status_code, 200, created.text)
                    listed = client.get(PATH, headers=AUTHORIZATION)
                    self.assertEqual(listed.status_code, 200, listed.text)
                self.assertEqual(select.call_count, 1)

    def test_authority_precedes_validation_and_idempotency_is_rejected(self) -> None:
        denied = TestClient(route_app(_RecordingEndpoint(), allowed=False))
        response = denied.put(
            f"{PATH}/private%24sentinel",
            headers=AUTHORIZATION,
            content="private-sentinel-not-json",
        )
        invalid_query = denied.get(
            f"{PATH}?private-sentinel=raw",
            headers=AUTHORIZATION,
        )
        self.assertEqual(response.status_code, 401, response.text)
        self.assertEqual(invalid_query.status_code, 401, invalid_query.text)
        self.assertNotIn("private-sentinel", response.text)
        self.assertNotIn("private-sentinel", invalid_query.text)

        endpoint = _RecordingEndpoint()
        client = TestClient(route_app(endpoint))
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
        endpoint = _RecordingEndpoint()
        client = TestClient(route_app(endpoint))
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


def document_body(*, display_name: str = "Organization embeddings") -> dict[str, Any]:
    return {
        "display_name": display_name,
        "embedding_provider_id": "com.example.enterprise.embedding",
        "embedding_provider_plugin_id": "com.example.enterprise.provider",
        "embedding_model_id": "org-embed-v1",
    }


def route_app(endpoint: object, *, allowed: bool = True) -> object:
    status = KernelStatus(
        checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
    )
    return create_asgi_app(
        services=HttpServices(
            status_service=StaticStatusService(status),
            local_http_command_authority_verifier=_AuthorityVerifier(allowed),
            model_embedding_target_preset_endpoint=endpoint,
        )
    )


class _AuthorityVerifier:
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
