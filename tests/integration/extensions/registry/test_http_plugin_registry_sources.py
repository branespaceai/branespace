from __future__ import annotations

import unittest
from dataclasses import replace
from typing import Any

from fastapi.testclient import TestClient
from pydantic import ValidationError

from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.extensions.plugin_registry_sources.contracts import (
    PluginRegistryCatalogItemProjection,
    PluginRegistryCatalogProjection,
    PluginRegistryProbeProjection,
    PluginRegistryRecommendedSourceProjection,
    PluginRegistrySourceEndpointConflict,
    PluginRegistrySourceEndpointNotFound,
    PluginRegistrySourceEndpointOutcomeUnknown,
    PluginRegistrySourceEndpointRejected,
    PluginRegistrySourceEndpointUnavailable,
    PluginRegistrySourceListProjection,
    PluginRegistrySourceMutationProjection,
    PluginRegistrySourceProjection,
    PluginRegistryTrustedKeyProjection,
)
from branespace.surfaces.http.features.extensions.plugin_registry_sources.schemas import (
    PluginRegistrySourceCreateRequest,
)
from tests.support.http.fakes import SimpleAuthorityVerifier as _AuthorityVerifier
from tests.support.http.fakes import StaticStatusService

PATH = "/api/v1/plugin-registries"
SOURCE_ID = "registry_source_00000000000000000000000000000001"
REVISION = "rev_00000000000000000000000000000001"
IDENTITY_DIGEST = "sha256:" + "a" * 64
KEY_FINGERPRINT = "sha256:" + "b" * 64
AUTHORIZATION = {"Authorization": "Bearer local-secret"}


class HttpPluginRegistrySourceTests(unittest.TestCase):
    def test_create_schema_is_closed_strict_and_digest_bounded(self) -> None:
        accepted = PluginRegistrySourceCreateRequest.model_validate(create_body())
        self.assertEqual(accepted.expected_registry_id, "ai.branespace.official")
        for rejected in (
            {**create_body(), "priority": True},
            {**create_body(), "allow_insecure_http": 0},
            {**create_body(), "api_key": "must-not-be-here"},
            {**create_body(), "expected_identity_digest": "a" * 64},
            {key: value for key, value in create_body().items() if key != "display_name"},
        ):
            with self.subTest(rejected=rejected), self.assertRaises(ValidationError):
                PluginRegistrySourceCreateRequest.model_validate(rejected)

    def test_catalog_query_is_closed_unique_and_tightly_bounded(self) -> None:
        endpoint = _RecordingEndpoint()
        client = TestClient(route_app(endpoint))
        urls = (
            f"{PATH}/{SOURCE_ID}/catalog?unknown=1",
            f"{PATH}/{SOURCE_ID}/catalog?q=one&q=two",
            f"{PATH}/{SOURCE_ID}/catalog?page=1&page=2",
            f"{PATH}/{SOURCE_ID}/catalog?page_size=1&page_size=2",
            f"{PATH}/{SOURCE_ID}/catalog?q={'é' * 65}",
            f"{PATH}/{SOURCE_ID}/catalog?page=10001",
            f"{PATH}/{SOURCE_ID}/catalog?page_size=51",
            f"{PATH}/registry_source_invalid/catalog",
        )

        responses = [client.get(url, headers=AUTHORIZATION) for url in urls]

        self.assertTrue(all(response.status_code == 422 for response in responses))
        self.assertTrue(
            all(response.headers["cache-control"] == "no-store" for response in responses)
        )
        self.assertEqual(endpoint.calls, [])

    def test_mutation_failures_use_stable_sanitized_statuses(self) -> None:
        cases = (
            (PluginRegistrySourceEndpointConflict("private"), 409),
            (PluginRegistrySourceEndpointRejected("private"), 422),
            (PluginRegistrySourceEndpointOutcomeUnknown("private"), 503),
            (PluginRegistrySourceEndpointUnavailable("private"), 503),
        )
        endpoint = _RecordingEndpoint()
        client = TestClient(route_app(endpoint))
        self.addCleanup(client.close)
        for failure, expected_status in cases:
            with self.subTest(failure=type(failure).__name__):
                endpoint.calls.clear()
                endpoint.failures["create_source"] = failure
                response = client.post(PATH, headers=AUTHORIZATION, json=create_body())
                self.assertEqual(response.status_code, expected_status, response.text)
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertNotIn("private", response.text)
                if expected_status == 503:
                    self.assertEqual(
                        "refetch before another command" in response.json()["detail"],
                        isinstance(failure, PluginRegistrySourceEndpointOutcomeUnknown),
                    )
                self.assertEqual([name for name, _ in endpoint.calls], ["create_source"])

    def test_exact_source_failures_are_sanitized_and_no_store(self) -> None:
        cases = (
            (PluginRegistrySourceEndpointNotFound("private"), 404),
            (PluginRegistrySourceEndpointUnavailable("private"), 503),
        )
        endpoint = _RecordingEndpoint()
        client = TestClient(route_app(endpoint))
        self.addCleanup(client.close)
        for failure, expected_status in cases:
            with self.subTest(failure=type(failure).__name__):
                endpoint.calls.clear()
                endpoint.failures["get_source"] = failure
                response = client.get(f"{PATH}/{SOURCE_ID}", headers=AUTHORIZATION)
                self.assertEqual(response.status_code, expected_status, response.text)
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertNotIn("private", response.text)
                self.assertEqual(endpoint.calls, [("get_source", {"source_id": SOURCE_ID})])


def create_body() -> dict[str, Any]:
    return {
        "kind": "official",
        "base_url": "https://registry.branespace.ai",
        "allow_insecure_http": False,
        "display_name": "Branespace Registry",
        "enabled": True,
        "priority": 10,
        "expected_registry_id": "ai.branespace.official",
        "expected_identity_digest": IDENTITY_DIGEST,
    }


def route_app(endpoint: object, *, allowed: bool = True) -> object:
    status = KernelStatus(
        checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
    )
    return create_asgi_app(
        services=HttpServices(
            status_service=StaticStatusService(status),
            local_http_command_authority_verifier=_AuthorityVerifier(allowed),
            plugin_registry_source_endpoint=endpoint,
        )
    )


class _RecordingEndpoint:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.failures: dict[str, Exception] = {}

    def list_sources(self) -> PluginRegistrySourceListProjection:
        self._record("list_sources")
        return PluginRegistrySourceListProjection(
            recommended=PluginRegistryRecommendedSourceProjection(
                kind="official",
                display_name="Branespace Registry",
                base_url="https://registry.branespace.ai",
                allow_insecure_http=False,
            ),
            acquisition_available=False,
            acquisition_unavailable_reason=(
                "Remote plugin acquisition is not admitted in this milestone."
            ),
            sources=(source_projection(),),
        )

    def probe_source(self, **kwargs: Any) -> PluginRegistryProbeProjection:
        self._record("probe_source", **kwargs)
        source = source_projection()
        return PluginRegistryProbeProjection(
            registry_id=source.registry_id,
            registry_name=source.display_name,
            base_url=source.base_url,
            api_base_url=source.api_base_url,
            protocol_version=source.protocol_version,
            anonymous_access=source.anonymous_access,
            identity_digest=source.identity_digest,
            acquisition_ready=source.acquisition_ready,
            acquisition_available=source.acquisition_available,
            acquisition_unavailable_reason=source.acquisition_unavailable_reason,
            trusted_keys=source.trusted_keys,
        )

    def get_source(self, **kwargs: Any) -> PluginRegistrySourceProjection:
        self._record("get_source", **kwargs)
        return source_projection()

    def create_source(self, **kwargs: Any) -> PluginRegistrySourceMutationProjection:
        self._record("create_source", **kwargs)
        return PluginRegistrySourceMutationProjection(source=source_projection(), changed=True)

    def replace_source(self, **kwargs: Any) -> PluginRegistrySourceMutationProjection:
        self._record("replace_source", **kwargs)
        return PluginRegistrySourceMutationProjection(source=source_projection(), changed=True)

    def delete_source(self, **kwargs: Any) -> PluginRegistrySourceMutationProjection:
        self._record("delete_source", **kwargs)
        return PluginRegistrySourceMutationProjection(
            source=replace(
                source_projection(),
                status="deleted",
                enabled=False,
                updated_at="2026-08-20T12:01:00.000Z",
                deleted_at="2026-08-20T12:01:00.000Z",
            ),
            changed=True,
        )

    def list_catalog(self, **kwargs: Any) -> PluginRegistryCatalogProjection:
        self._record("list_catalog", **kwargs)
        return PluginRegistryCatalogProjection(
            source_id=SOURCE_ID,
            registry_id="ai.branespace.official",
            page=kwargs["page"],
            page_size=kwargs["page_size"],
            total=1,
            total_pages=1,
            acquisition_available=False,
            items=(
                PluginRegistryCatalogItemProjection(
                    plugin_id="ai.branespace.memory",
                    display_name="Memory",
                    summary="Local-first memory plugin",
                    current_version="1.0.0",
                    release_channel="stable",
                    publisher_id="ai.branespace",
                    publisher_name="Branespace",
                    publisher_verification="official",
                    trust_mode="trusted-native",
                    verification="official",
                    categories=("memory",),
                ),
            ),
        )

    def _record(self, operation: str, **kwargs: Any) -> None:
        self.calls.append((operation, kwargs))
        failure = self.failures.get(operation)
        if failure is not None:
            raise failure


def source_projection() -> PluginRegistrySourceProjection:
    return PluginRegistrySourceProjection(
        source_id=SOURCE_ID,
        kind="official",
        registry_id="ai.branespace.official",
        display_name="Branespace Registry",
        base_url="https://registry.branespace.ai",
        api_base_url="https://registry.branespace.ai/api/registry/v1",
        protocol_version="1.0",
        anonymous_access=True,
        enabled=True,
        priority=10,
        allow_insecure_http=False,
        identity_digest=IDENTITY_DIGEST,
        revision=REVISION,
        status="active",
        created_at="2026-08-20T12:00:00.000Z",
        updated_at="2026-08-20T12:00:00.000Z",
        deleted_at=None,
        acquisition_ready=False,
        acquisition_available=False,
        acquisition_unavailable_reason=(
            "Remote plugin acquisition is not admitted in this milestone."
        ),
        trusted_keys=(
            PluginRegistryTrustedKeyProjection(
                key_id="official-prototype",
                algorithm="ed25519",
                fingerprint=KEY_FINGERPRINT,
                status="prototype-placeholder",
            ),
        ),
    )


if __name__ == "__main__":
    unittest.main()
