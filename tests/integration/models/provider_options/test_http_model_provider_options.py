from __future__ import annotations

import unittest
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from fastapi.testclient import TestClient
from httpx import Response

from branespace.app.services.models.provider_options import (
    MODEL_PROVIDER_OPTIONS_MAX_OPTIONS,
    MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON,
)
from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like
from branespace.kernel.domain.substrate.status import (
    KernelStatus,
    StatusCheck,
    StatusState,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.models.contracts import (
    ModelProviderOptionProjection,
    ModelProviderOptionsProjection,
)
from tests.support.http.fakes import StaticStatusService

PATH = "/api/v1/model-provider-options"
PROVIDER_ID = "ai.branespace.provider.ollama.embedding"
AUTHORIZATION = {"Authorization": "Bearer test"}
VECTOR_SPACE_DIGEST = "sha256:" + "b" * 64


class HttpModelProviderOptionsTests(unittest.TestCase):
    def test_authority_precedes_reader_provider_and_query_validation(self) -> None:
        reader = _Reader(_ready_projection())

        response = self._client(reader).get(
            f"{PATH}/%20PRIVATE_PADDED_PROVIDER%20?max_options=PRIVATE_INVALID&max_options=2"
        )

        self.assertEqual(response.status_code, 401)
        self.assert_no_store(response)
        self.assertNotIn("PRIVATE", response.text)
        self.assertEqual(reader.calls, [])

    def test_duplicate_authorization_headers_are_rejected_before_reader(self) -> None:
        reader = _Reader(_ready_projection())

        response = self._client(reader).get(
            f"{PATH}/{PROVIDER_ID}",
            headers=[
                ("Authorization", "Bearer test"),
                ("Authorization", "Bearer second"),
            ],
        )

        self.assertEqual(response.status_code, 401)
        self.assert_no_store(response)
        self.assertEqual(reader.calls, [])

    def test_ready_result_forwards_exact_selector_and_serializes_frozen_json(self) -> None:
        vector_space = freeze_json_like(
            {
                "schema_id": "model.embed.vector_space.v1",
                "dimensions": 768,
                "provider_extension": {
                    "aliases": ["query", "document"],
                },
            }
        )
        reader = _Reader(_ready_projection(vector_space_payload=vector_space))

        response = self._client(reader).get(
            f"{PATH}/{PROVIDER_ID}?max_options=7",
            headers=AUTHORIZATION,
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assert_no_store(response)
        self.assertEqual(
            reader.calls,
            [{"provider_id": PROVIDER_ID, "max_options": 7}],
        )
        self.assertEqual(
            response.json(),
            {
                "state": "ready",
                "reason": None,
                "requested_provider_id": PROVIDER_ID,
                "provider_id": PROVIDER_ID,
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
                            "provider_extension": {
                                "aliases": ["query", "document"],
                            },
                        },
                    }
                ],
            },
        )

    def test_default_and_explicit_max_options_are_forwarded_exactly(self) -> None:
        reader = _Reader(_ready_projection())
        client = self._client(reader)

        default_response = client.get(
            f"{PATH}/{PROVIDER_ID}",
            headers=AUTHORIZATION,
        )
        one_response = client.get(
            f"{PATH}/{PROVIDER_ID}?max_options=1",
            headers=AUTHORIZATION,
        )

        for response in (default_response, one_response):
            self.assertEqual(response.status_code, 200, response.text)
            self.assert_no_store(response)
        self.assertEqual(
            reader.calls,
            [
                {
                    "provider_id": PROVIDER_ID,
                    "max_options": MODEL_PROVIDER_OPTIONS_MAX_OPTIONS,
                },
                {"provider_id": PROVIDER_ID, "max_options": 1},
            ],
        )

    def test_duplicate_and_invalid_max_options_fail_before_reader(self) -> None:
        reader = _Reader(_ready_projection())
        client = self._client(reader)

        responses = (
            client.get(
                f"{PATH}/{PROVIDER_ID}?max_options=1&max_options=2",
                headers=AUTHORIZATION,
            ),
            client.get(
                f"{PATH}/{PROVIDER_ID}?max_options=not-an-integer",
                headers=AUTHORIZATION,
            ),
            client.get(
                f"{PATH}/{PROVIDER_ID}?max_options=0",
                headers=AUTHORIZATION,
            ),
            client.get(
                f"{PATH}/{PROVIDER_ID}?max_options={MODEL_PROVIDER_OPTIONS_MAX_OPTIONS + 1}",
                headers=AUTHORIZATION,
            ),
        )

        for response in responses:
            self.assertEqual(response.status_code, 422, response.text)
            self.assert_no_store(response)
        self.assertEqual(reader.calls, [])

    def test_unavailable_result_is_bounded_and_no_store(self) -> None:
        reader = _Reader(_unavailable_projection())

        response = self._client(reader).get(
            f"{PATH}/{PROVIDER_ID}?max_options=5",
            headers=AUTHORIZATION,
        )

        self.assertEqual(response.status_code, 503, response.text)
        self.assert_no_store(response)
        self.assertEqual(response.json()["state"], "unavailable")
        self.assertEqual(
            response.json()["reason"],
            MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON,
        )
        self.assertEqual(response.json()["options"], [])
        self.assertEqual(
            reader.calls,
            [{"provider_id": PROVIDER_ID, "max_options": 5}],
        )

    def test_missing_or_failing_reader_is_sanitized_and_no_store(self) -> None:
        missing = self._client(None).get(
            f"{PATH}/{PROVIDER_ID}",
            headers=AUTHORIZATION,
        )
        failing_reader = _Reader(_ready_projection(), failure=RuntimeError("PRIVATE_FAILURE"))
        failed = self._client(failing_reader).get(
            f"{PATH}/{PROVIDER_ID}",
            headers=AUTHORIZATION,
        )

        for response in (missing, failed):
            self.assertEqual(response.status_code, 503, response.text)
            self.assert_no_store(response)
            self.assertNotIn("PRIVATE_FAILURE", response.text)

    def test_malformed_projection_fails_closed_without_echo(self) -> None:
        malformed = _ready_projection()
        object.__setattr__(malformed, "state", "PRIVATE_STATE")
        object.__setattr__(malformed, "reason", "PRIVATE_REASON")

        response = self._client(_Reader(malformed)).get(
            f"{PATH}/{PROVIDER_ID}",
            headers=AUTHORIZATION,
        )

        self.assertEqual(response.status_code, 503, response.text)
        self.assert_no_store(response)
        self.assertNotIn("PRIVATE", response.text)

        for mismatched in (
            replace(
                _ready_projection(),
                requested_provider_id="ai.branespace.provider.substituted.embedding",
            ),
            replace(
                _ready_projection(),
                provider_id="ai.branespace.provider.substituted.embedding",
            ),
        ):
            with self.subTest(mismatched=mismatched):
                mismatch_response = self._client(_Reader(mismatched)).get(
                    f"{PATH}/{PROVIDER_ID}",
                    headers=AUTHORIZATION,
                )
                self.assertEqual(mismatch_response.status_code, 503)
                self.assert_no_store(mismatch_response)

    def test_framework_redirect_and_method_errors_are_no_store(self) -> None:
        reader = _Reader(_ready_projection())
        client = self._client(reader)

        redirect = client.get(
            f"{PATH}/{PROVIDER_ID}/",
            headers=AUTHORIZATION,
            follow_redirects=False,
        )
        wrong_method = client.post(
            f"{PATH}/{PROVIDER_ID}",
            headers=AUTHORIZATION,
        )

        self.assertEqual(redirect.status_code, 307, redirect.text)
        self.assertEqual(wrong_method.status_code, 405, wrong_method.text)
        self.assert_no_store(redirect)
        self.assert_no_store(wrong_method)
        self.assertEqual(reader.calls, [])

    def test_authority_and_padded_provider_errors_are_no_store(self) -> None:
        reader = _Reader(_ready_projection())
        denied = self._client(reader).get(f"{PATH}/{PROVIDER_ID}")
        padded = self._client(reader).get(
            f"{PATH}/%20{PROVIDER_ID}%20",
            headers=AUTHORIZATION,
        )

        self.assertEqual(denied.status_code, 401)
        self.assertEqual(padded.status_code, 422)
        self.assert_no_store(denied)
        self.assert_no_store(padded)
        self.assertEqual(reader.calls, [])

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
                    model_provider_options_reader=reader,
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
        projection: ModelProviderOptionsProjection,
        *,
        failure: Exception | None = None,
    ) -> None:
        self.projection = projection
        self.failure = failure
        self.calls: list[dict[str, object]] = []

    def list_options(
        self,
        *,
        provider_id: str,
        max_options: int,
    ) -> ModelProviderOptionsProjection:
        self.calls.append(
            {
                "provider_id": provider_id,
                "max_options": max_options,
            }
        )
        if self.failure is not None:
            raise self.failure
        return self.projection


def _ready_projection(
    *,
    vector_space_payload: Mapping[str, Any] | None = None,
) -> ModelProviderOptionsProjection:
    if vector_space_payload is None:
        vector_space_payload = freeze_json_like(
            {
                "schema_id": "model.embed.vector_space.v1",
                "dimensions": 768,
            }
        )
    return ModelProviderOptionsProjection(
        state="ready",
        reason=None,
        requested_provider_id=PROVIDER_ID,
        provider_id=PROVIDER_ID,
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
                vector_space_payload=vector_space_payload,
            ),
        ),
    )


def _unavailable_projection() -> ModelProviderOptionsProjection:
    return ModelProviderOptionsProjection(
        state="unavailable",
        reason=MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON,
        requested_provider_id=PROVIDER_ID,
        provider_id=None,
        provider_plugin_id=None,
        capability_name=None,
        provider_class=None,
        data_egress_class=None,
        connection_type_id=None,
        provider_artifact_digest=None,
        options=(),
    )


if __name__ == "__main__":
    unittest.main()
