from __future__ import annotations

import unittest
from dataclasses import replace

from fastapi.testclient import TestClient
from httpx import Response

from branespace.app.services.models.provider_account_catalog import (
    MODEL_PROVIDER_ACCOUNT_CATALOG_UNAVAILABLE_REASON,
)
from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.models.contracts import (
    ModelProviderAccountCatalogProjection,
    ProviderAccountModelProjection,
)
from tests.support.http.fakes import StaticStatusService

PATH = "/api/v1/model-provider-account-catalog"
PROVIDER_ID = "ai.branespace.provider.openai.default"
AUTHORIZATION = {"Authorization": "Bearer test"}


class HttpModelProviderAccountCatalogTests(unittest.TestCase):
    def test_authority_precedes_private_selector_and_body_validation(self) -> None:
        reader = _Reader(_ready_projection())

        response = self._client(reader).post(
            f"{PATH}/%20PRIVATE_PROVIDER%20/query",
            content='{"max_models":"PRIVATE_INVALID"}',
            headers={"Content-Type": "application/json"},
        )

        self.assertEqual(response.status_code, 401)
        self.assert_no_store(response)
        self.assertNotIn("PRIVATE", response.text)
        self.assertEqual(reader.calls, [])

    def test_ready_catalog_forwards_exact_bound_and_serializes_classifications(self) -> None:
        reader = _Reader(_ready_projection())

        response = self._client(reader).post(
            f"{PATH}/{PROVIDER_ID}/query",
            json={"max_models": 3},
            headers=AUTHORIZATION,
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assert_no_store(response)
        self.assertEqual(reader.calls, [{"provider_id": PROVIDER_ID, "max_models": 3}])
        self.assertEqual(
            response.json()["models"],
            [
                {
                    "model_id": "gpt-5.6",
                    "classification": "recommended",
                    "owned_by": "openai",
                    "created_at": 3,
                    "context_facts": None,
                },
                {
                    "model_id": "gpt-4.1",
                    "classification": "adapter_supported",
                    "owned_by": "openai",
                    "created_at": 2,
                    "context_facts": None,
                },
                {
                    "model_id": "text-embedding-3-small",
                    "classification": "account_available",
                    "owned_by": "openai",
                    "created_at": 1,
                    "context_facts": None,
                },
            ],
        )

    def test_duplicate_unknown_and_out_of_range_fields_fail_before_reader(self) -> None:
        reader = _Reader(_ready_projection())
        client = self._client(reader)

        responses = (
            client.post(
                f"{PATH}/{PROVIDER_ID}/query",
                content='{"max_models":1,"max_models":2}',
                headers={**AUTHORIZATION, "Content-Type": "application/json"},
            ),
            client.post(
                f"{PATH}/{PROVIDER_ID}/query",
                json={"max_models": 1, "private": "value"},
                headers=AUTHORIZATION,
            ),
            client.post(
                f"{PATH}/{PROVIDER_ID}/query",
                json={"max_models": 257},
                headers=AUTHORIZATION,
            ),
        )

        self.assertEqual([response.status_code for response in responses], [400, 422, 422])
        for response in responses:
            self.assert_no_store(response)
        self.assertEqual(reader.calls, [])

    def test_unavailable_and_reader_failure_are_sanitized_and_no_store(self) -> None:
        unavailable = self._client(_Reader(_unavailable_projection())).post(
            f"{PATH}/{PROVIDER_ID}/query",
            json={"max_models": 5},
            headers=AUTHORIZATION,
        )
        failed = self._client(
            _Reader(_ready_projection(), failure=RuntimeError("PRIVATE_FAILURE"))
        ).post(
            f"{PATH}/{PROVIDER_ID}/query",
            json={"max_models": 5},
            headers=AUTHORIZATION,
        )

        self.assertEqual(unavailable.status_code, 503, unavailable.text)
        self.assertEqual(
            unavailable.json()["reason"],
            MODEL_PROVIDER_ACCOUNT_CATALOG_UNAVAILABLE_REASON,
        )
        self.assertEqual(unavailable.json()["models"], [])
        self.assertEqual(failed.status_code, 503, failed.text)
        self.assertNotIn("PRIVATE_FAILURE", failed.text)
        self.assert_no_store(unavailable)
        self.assert_no_store(failed)

    def test_mismatched_or_oversized_projection_fails_closed(self) -> None:
        for projection in (
            replace(_ready_projection(), requested_provider_id="ai.branespace.substituted"),
            replace(_ready_projection(), provider_id="ai.branespace.substituted"),
            replace(_ready_projection(), models=_ready_projection().models * 2),
        ):
            with self.subTest(projection=projection):
                response = self._client(_Reader(projection)).post(
                    f"{PATH}/{PROVIDER_ID}/query",
                    json={"max_models": 3},
                    headers=AUTHORIZATION,
                )
                self.assertEqual(response.status_code, 503, response.text)
                self.assert_no_store(response)

    def assert_no_store(self, response: Response) -> None:
        self.assertEqual(response.headers["cache-control"], "no-store")

    def _client(self, reader: _Reader | None) -> TestClient:
        status = KernelStatus(
            checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
        )
        return TestClient(
            create_asgi_app(
                services=HttpServices(
                    status_service=StaticStatusService(status),
                    local_http_command_authority_verifier=_Verifier(),
                    model_provider_account_catalog_reader=reader,
                )
            )
        )


class _Verifier:
    @property
    def authority_scope(self) -> str:
        return "test-scope"

    def verify(
        self,
        *,
        authorization_header: str | None,
    ) -> LocalHttpCommandAuthorityDecision:
        allowed = authorization_header == AUTHORIZATION["Authorization"]
        return LocalHttpCommandAuthorityDecision(
            allowed=allowed,
            reason="allowed" if allowed else "denied",
            authority_scope="test-scope" if allowed else None,
        )


class _Reader:
    def __init__(
        self,
        projection: ModelProviderAccountCatalogProjection,
        *,
        failure: Exception | None = None,
    ) -> None:
        self.projection = projection
        self.failure = failure
        self.calls: list[dict[str, object]] = []

    def list_account_models(
        self,
        *,
        provider_id: str,
        max_models: int,
    ) -> ModelProviderAccountCatalogProjection:
        self.calls.append({"provider_id": provider_id, "max_models": max_models})
        if self.failure is not None:
            raise self.failure
        return self.projection


def _ready_projection() -> ModelProviderAccountCatalogProjection:
    return ModelProviderAccountCatalogProjection(
        state="ready",
        reason=None,
        requested_provider_id=PROVIDER_ID,
        provider_id=PROVIDER_ID,
        provider_plugin_id="ai.branespace.provider.openai",
        capability_name="model.infer",
        provider_class="cloud_api",
        data_egress_class="external_provider",
        connection_type_id="ai.branespace.provider.openai.connection.account",
        provider_artifact_digest="sha256:" + "a" * 64,
        models=(
            ProviderAccountModelProjection("gpt-5.6", "recommended", "openai", 3),
            ProviderAccountModelProjection("gpt-4.1", "adapter_supported", "openai", 2),
            ProviderAccountModelProjection(
                "text-embedding-3-small", "account_available", "openai", 1
            ),
        ),
    )


def _unavailable_projection() -> ModelProviderAccountCatalogProjection:
    return ModelProviderAccountCatalogProjection(
        state="unavailable",
        reason=MODEL_PROVIDER_ACCOUNT_CATALOG_UNAVAILABLE_REASON,
        requested_provider_id=PROVIDER_ID,
        provider_id=None,
        provider_plugin_id=None,
        capability_name=None,
        provider_class=None,
        data_egress_class=None,
        connection_type_id=None,
        provider_artifact_digest=None,
        models=(),
    )


if __name__ == "__main__":
    unittest.main()
