from __future__ import annotations

import unittest
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from fastapi.testclient import TestClient
from httpx import Response

from branespace.app.services.models.provider_account_catalog import (
    MODEL_PROVIDER_ACCOUNT_CATALOG_UNAVAILABLE_REASON,
)
from branespace.app.services.models.provider_options import (
    MODEL_PROVIDER_OPTIONS_MAX_OPTIONS,
    MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON,
)
from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like
from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.models.contracts import (
    ModelProviderAccountCatalogProjection,
    ModelProviderOptionProjection,
    ModelProviderOptionsProjection,
    ProviderAccountModelProjection,
)
from tests.support.http.fakes import StaticStatusService

OPTIONS_PATH = "/api/v1/model-provider-options"
OPTIONS_PROVIDER_ID = "ai.branespace.provider.ollama.embedding"
CATALOG_PATH = "/api/v1/model-provider-account-catalog"
CATALOG_PROVIDER_ID = "ai.branespace.provider.openai.default"
BEARER_SECRET = "test"
AUTHORIZATION = {"Authorization": f"Bearer {BEARER_SECRET}"}
VECTOR_SPACE_DIGEST = "sha256:" + "b" * 64


class _HttpModelProviderSurfaceTestCase(unittest.TestCase):
    def assert_no_store(self, response: Response) -> None:
        self.assertEqual(response.headers["cache-control"], "no-store")

    def _asgi_client(self, **service_kwargs: Any) -> TestClient:
        status = KernelStatus(
            checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
        )
        client = TestClient(
            create_asgi_app(
                services=HttpServices(
                    status_service=StaticStatusService(status),
                    local_http_command_authority_verifier=_Verifier(),
                    **service_kwargs,
                )
            )
        )
        self.addCleanup(client.close)
        return client


class HttpModelProviderOptionsTests(_HttpModelProviderSurfaceTestCase):
    def _client(self, reader: _OptionsReader | None) -> TestClient:
        return self._asgi_client(model_provider_options_reader=reader)

    def test_authority_precedes_reader_provider_and_query_validation(self) -> None:
        reader = _OptionsReader(_ready_options_projection())
        client = self._client(reader)
        invalid = f"{OPTIONS_PATH}/%20PRIVATE_PADDED_PROVIDER%20?max_options=PRIVATE_INVALID&max_options=2"
        duplicate = [("Authorization", "Bearer test"), ("Authorization", "Bearer second")]
        for case, url, headers in (
            ("missing authorization", invalid, None),
            ("duplicate authorization", f"{OPTIONS_PATH}/{OPTIONS_PROVIDER_ID}", duplicate),
        ):
            with self.subTest(case):
                response = client.get(url, headers=headers)
                self.assertEqual(response.status_code, 401)
                self.assert_no_store(response)
                self.assertNotIn("PRIVATE", response.text)
                self.assertEqual(reader.calls, [])

    def test_ready_result_forwards_exact_selector_and_serializes_frozen_json(self) -> None:
        vector_space = freeze_json_like(
            {
                "schema_id": "model.embed.vector_space.v1",
                "dimensions": 768,
                "provider_extension": {"aliases": ["query", "document"]},
            }
        )
        reader = _OptionsReader(_ready_options_projection(vector_space_payload=vector_space))
        response = self._client(reader).get(
            f"{OPTIONS_PATH}/{OPTIONS_PROVIDER_ID}?max_options=7", headers=AUTHORIZATION
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assert_no_store(response)
        self.assertEqual(reader.calls, [{"provider_id": OPTIONS_PROVIDER_ID, "max_options": 7}])
        self.assertEqual(
            response.json(),
            {
                "state": "ready",
                "reason": None,
                "requested_provider_id": OPTIONS_PROVIDER_ID,
                "provider_id": OPTIONS_PROVIDER_ID,
                "provider_plugin_id": "ai.branespace.provider.ollama",
                "capability_name": "model.embed",
                "provider_class": "local_runtime",
                "data_egress_class": "local_process",
                "connection_type_id": "ollama.local",
                "provider_artifact_digest": "sha256:" + "a" * 64,
                "options": [
                    {
                        "model_id": "nomic-embed-text-v2-moe:latest",
                        "availability": "available",
                        "context_facts": None,
                        "vector_space_digest": VECTOR_SPACE_DIGEST,
                        "vector_space": {
                            "schema_id": "model.embed.vector_space.v1",
                            "dimensions": 768,
                            "provider_extension": {"aliases": ["query", "document"]},
                        },
                    }
                ],
            },
        )

    def test_default_and_explicit_max_options_are_forwarded_exactly(self) -> None:
        reader = _OptionsReader(_ready_options_projection())
        client = self._client(reader)
        for response in (
            client.get(f"{OPTIONS_PATH}/{OPTIONS_PROVIDER_ID}", headers=AUTHORIZATION),
            client.get(
                f"{OPTIONS_PATH}/{OPTIONS_PROVIDER_ID}?max_options=1", headers=AUTHORIZATION
            ),
        ):
            self.assertEqual(response.status_code, 200, response.text)
            self.assert_no_store(response)
        self.assertEqual(
            reader.calls,
            [
                {
                    "provider_id": OPTIONS_PROVIDER_ID,
                    "max_options": MODEL_PROVIDER_OPTIONS_MAX_OPTIONS,
                },
                {"provider_id": OPTIONS_PROVIDER_ID, "max_options": 1},
            ],
        )

    def test_duplicate_and_invalid_max_options_fail_before_reader(self) -> None:
        reader = _OptionsReader(_ready_options_projection())
        client = self._client(reader)
        for query in (
            "max_options=1&max_options=2",
            "max_options=not-an-integer",
            "max_options=0",
            f"max_options={MODEL_PROVIDER_OPTIONS_MAX_OPTIONS + 1}",
        ):
            response = client.get(
                f"{OPTIONS_PATH}/{OPTIONS_PROVIDER_ID}?{query}", headers=AUTHORIZATION
            )
            self.assertEqual(response.status_code, 422, response.text)
            self.assert_no_store(response)
        self.assertEqual(reader.calls, [])

    def test_unavailable_result_is_bounded_and_no_store(self) -> None:
        reader = _OptionsReader(_unavailable_options_projection())
        response = self._client(reader).get(
            f"{OPTIONS_PATH}/{OPTIONS_PROVIDER_ID}?max_options=5", headers=AUTHORIZATION
        )
        self.assertEqual(response.status_code, 503, response.text)
        self.assert_no_store(response)
        self.assertEqual(response.json()["state"], "unavailable")
        self.assertEqual(response.json()["reason"], MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
        self.assertEqual(response.json()["options"], [])
        self.assertEqual(reader.calls, [{"provider_id": OPTIONS_PROVIDER_ID, "max_options": 5}])

    def test_missing_or_failing_reader_is_sanitized_and_no_store(self) -> None:
        missing = self._client(None).get(
            f"{OPTIONS_PATH}/{OPTIONS_PROVIDER_ID}", headers=AUTHORIZATION
        )
        failed = self._client(
            _OptionsReader(_ready_options_projection(), failure=RuntimeError("PRIVATE_FAILURE"))
        ).get(f"{OPTIONS_PATH}/{OPTIONS_PROVIDER_ID}", headers=AUTHORIZATION)
        for response in (missing, failed):
            self.assertEqual(response.status_code, 503, response.text)
            self.assert_no_store(response)
            self.assertNotIn("PRIVATE_FAILURE", response.text)

    def test_malformed_projection_fails_closed_without_echo(self) -> None:
        malformed = _ready_options_projection()
        object.__setattr__(malformed, "state", "PRIVATE_STATE")
        object.__setattr__(malformed, "reason", "PRIVATE_REASON")
        base = _ready_options_projection()
        reader = _OptionsReader(base)
        client = self._client(reader)
        other = "ai.branespace.provider.substituted.embedding"
        expected = {
            "provider_id": OPTIONS_PROVIDER_ID,
            "max_options": MODEL_PROVIDER_OPTIONS_MAX_OPTIONS,
        }
        for projection in (
            malformed,
            replace(base, requested_provider_id=other),
            replace(base, provider_id=other),
        ):
            with self.subTest(projection=projection):
                reader.projection = projection
                reader.calls.clear()
                response = client.get(
                    f"{OPTIONS_PATH}/{OPTIONS_PROVIDER_ID}", headers=AUTHORIZATION
                )
                self.assertEqual(response.status_code, 503, response.text)
                self.assert_no_store(response)
                self.assertNotIn("PRIVATE", response.text)
                self.assertEqual(reader.calls, [expected])

    def test_framework_redirect_and_method_errors_are_no_store(self) -> None:
        reader = _OptionsReader(_ready_options_projection())
        client = self._client(reader)
        redirect = client.get(
            f"{OPTIONS_PATH}/{OPTIONS_PROVIDER_ID}/",
            headers=AUTHORIZATION,
            follow_redirects=False,
        )
        wrong_method = client.post(f"{OPTIONS_PATH}/{OPTIONS_PROVIDER_ID}", headers=AUTHORIZATION)
        self.assertEqual(redirect.status_code, 307, redirect.text)
        self.assertEqual(wrong_method.status_code, 405, wrong_method.text)
        self.assert_no_store(redirect)
        self.assert_no_store(wrong_method)
        self.assertEqual(reader.calls, [])

    def test_authority_and_padded_provider_errors_are_no_store(self) -> None:
        reader = _OptionsReader(_ready_options_projection())
        client = self._client(reader)
        denied = client.get(f"{OPTIONS_PATH}/{OPTIONS_PROVIDER_ID}")
        padded = client.get(f"{OPTIONS_PATH}/%20{OPTIONS_PROVIDER_ID}%20", headers=AUTHORIZATION)
        self.assertEqual(denied.status_code, 401)
        self.assertEqual(padded.status_code, 422)
        self.assert_no_store(denied)
        self.assert_no_store(padded)
        self.assertEqual(reader.calls, [])


class HttpModelProviderAccountCatalogTests(_HttpModelProviderSurfaceTestCase):
    def _client(self, reader: _CatalogReader | None) -> TestClient:
        return self._asgi_client(model_provider_account_catalog_reader=reader)

    def test_authority_precedes_private_selector_and_body_validation(self) -> None:
        reader = _CatalogReader(_ready_catalog_projection())
        response = self._client(reader).post(
            f"{CATALOG_PATH}/%20PRIVATE_PROVIDER%20/query",
            content='{"max_models":"PRIVATE_INVALID"}',
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(response.status_code, 401)
        self.assert_no_store(response)
        self.assertNotIn("PRIVATE", response.text)
        self.assertEqual(reader.calls, [])

    def test_ready_catalog_forwards_exact_bound_and_serializes_classifications(self) -> None:
        reader = _CatalogReader(_ready_catalog_projection())
        response = self._client(reader).post(
            f"{CATALOG_PATH}/{CATALOG_PROVIDER_ID}/query",
            json={"max_models": 3},
            headers=AUTHORIZATION,
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assert_no_store(response)
        self.assertEqual(reader.calls, [{"provider_id": CATALOG_PROVIDER_ID, "max_models": 3}])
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
        reader = _CatalogReader(_ready_catalog_projection())
        client = self._client(reader)
        responses = (
            client.post(
                f"{CATALOG_PATH}/{CATALOG_PROVIDER_ID}/query",
                content='{"max_models":1,"max_models":2}',
                headers={**AUTHORIZATION, "Content-Type": "application/json"},
            ),
            client.post(
                f"{CATALOG_PATH}/{CATALOG_PROVIDER_ID}/query",
                json={"max_models": 1, "private": "value"},
                headers=AUTHORIZATION,
            ),
            client.post(
                f"{CATALOG_PATH}/{CATALOG_PROVIDER_ID}/query",
                json={"max_models": 257},
                headers=AUTHORIZATION,
            ),
        )
        self.assertEqual([response.status_code for response in responses], [400, 422, 422])
        for response in responses:
            self.assert_no_store(response)
        self.assertEqual(reader.calls, [])

    def test_unavailable_and_reader_failure_are_sanitized_and_no_store(self) -> None:
        unavailable = self._client(_CatalogReader(_unavailable_catalog_projection())).post(
            f"{CATALOG_PATH}/{CATALOG_PROVIDER_ID}/query",
            json={"max_models": 5},
            headers=AUTHORIZATION,
        )
        failed = self._client(
            _CatalogReader(_ready_catalog_projection(), failure=RuntimeError("PRIVATE_FAILURE"))
        ).post(
            f"{CATALOG_PATH}/{CATALOG_PROVIDER_ID}/query",
            json={"max_models": 5},
            headers=AUTHORIZATION,
        )
        self.assertEqual(unavailable.status_code, 503, unavailable.text)
        self.assertEqual(
            unavailable.json()["reason"], MODEL_PROVIDER_ACCOUNT_CATALOG_UNAVAILABLE_REASON
        )
        self.assertEqual(unavailable.json()["models"], [])
        self.assertEqual(failed.status_code, 503, failed.text)
        self.assertNotIn("PRIVATE_FAILURE", failed.text)
        self.assert_no_store(unavailable)
        self.assert_no_store(failed)

    def test_mismatched_or_oversized_projection_fails_closed(self) -> None:
        base = _ready_catalog_projection()
        reader = _CatalogReader(base)
        client = self._client(reader)
        for projection in (
            replace(base, requested_provider_id="ai.branespace.substituted"),
            replace(base, provider_id="ai.branespace.substituted"),
            replace(base, models=base.models * 2),
        ):
            with self.subTest(projection=projection):
                reader.projection = projection
                reader.calls.clear()
                response = client.post(
                    f"{CATALOG_PATH}/{CATALOG_PROVIDER_ID}/query",
                    json={"max_models": 3},
                    headers=AUTHORIZATION,
                )
                self.assertEqual(response.status_code, 503, response.text)
                self.assert_no_store(response)
                self.assertEqual(
                    reader.calls, [{"provider_id": CATALOG_PROVIDER_ID, "max_models": 3}]
                )


class _Verifier:
    @property
    def authority_scope(self) -> str:
        return "test-scope"

    def verify(self, *, authorization_header: str | None) -> LocalHttpCommandAuthorityDecision:
        allowed = authorization_header == AUTHORIZATION["Authorization"]
        return LocalHttpCommandAuthorityDecision(
            allowed=allowed,
            reason="allowed" if allowed else "denied",
            authority_scope="test-scope" if allowed else None,
        )


class _OptionsReader:
    def __init__(
        self, projection: ModelProviderOptionsProjection, *, failure: Exception | None = None
    ) -> None:
        self.projection = projection
        self.failure = failure
        self.calls: list[dict[str, object]] = []

    def list_options(self, *, provider_id: str, max_options: int) -> ModelProviderOptionsProjection:
        self.calls.append({"provider_id": provider_id, "max_options": max_options})
        if self.failure is not None:
            raise self.failure
        return self.projection


class _CatalogReader:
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
        self, *, provider_id: str, max_models: int
    ) -> ModelProviderAccountCatalogProjection:
        self.calls.append({"provider_id": provider_id, "max_models": max_models})
        if self.failure is not None:
            raise self.failure
        return self.projection


def _ready_options_projection(
    *, vector_space_payload: Mapping[str, Any] | None = None
) -> ModelProviderOptionsProjection:
    payload = vector_space_payload or freeze_json_like(
        {"schema_id": "model.embed.vector_space.v1", "dimensions": 768}
    )
    return ModelProviderOptionsProjection(
        state="ready",
        reason=None,
        requested_provider_id=OPTIONS_PROVIDER_ID,
        provider_id=OPTIONS_PROVIDER_ID,
        provider_plugin_id="ai.branespace.provider.ollama",
        capability_name="model.embed",
        provider_class="local_runtime",
        data_egress_class="local_process",
        connection_type_id="ollama.local",
        provider_artifact_digest="sha256:" + "a" * 64,
        options=(
            ModelProviderOptionProjection(
                model_id="nomic-embed-text-v2-moe:latest",
                availability="available",
                vector_space_digest=VECTOR_SPACE_DIGEST,
                vector_space_payload=payload,
            ),
        ),
    )


def _unavailable_options_projection() -> ModelProviderOptionsProjection:
    return ModelProviderOptionsProjection(
        state="unavailable",
        reason=MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON,
        requested_provider_id=OPTIONS_PROVIDER_ID,
        provider_id=None,
        provider_plugin_id=None,
        capability_name=None,
        provider_class=None,
        data_egress_class=None,
        connection_type_id=None,
        provider_artifact_digest=None,
        options=(),
    )


def _ready_catalog_projection() -> ModelProviderAccountCatalogProjection:
    return ModelProviderAccountCatalogProjection(
        state="ready",
        reason=None,
        requested_provider_id=CATALOG_PROVIDER_ID,
        provider_id=CATALOG_PROVIDER_ID,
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


def _unavailable_catalog_projection() -> ModelProviderAccountCatalogProjection:
    return ModelProviderAccountCatalogProjection(
        state="unavailable",
        reason=MODEL_PROVIDER_ACCOUNT_CATALOG_UNAVAILABLE_REASON,
        requested_provider_id=CATALOG_PROVIDER_ID,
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
