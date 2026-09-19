from __future__ import annotations

import unittest
from dataclasses import replace
from typing import Any

from fastapi.testclient import TestClient
from pydantic import ValidationError

from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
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

    def test_routes_project_closed_public_shapes_and_never_expose_key_bytes(self) -> None:
        endpoint = _RecordingEndpoint()
        client = TestClient(route_app(endpoint))

        listed = client.get(PATH, headers=AUTHORIZATION)
        probed = client.post(
            f"{PATH}/probe",
            headers=AUTHORIZATION,
            json={
                "base_url": "https://registry.branespace.ai",
                "allow_insecure_http": False,
            },
        )
        created = client.post(PATH, headers=AUTHORIZATION, json=create_body())
        inspected = client.get(f"{PATH}/{SOURCE_ID}", headers=AUTHORIZATION)
        replaced = client.put(
            f"{PATH}/{SOURCE_ID}",
            headers=AUTHORIZATION,
            json={
                "expected_revision": REVISION,
                "display_name": "Official registry",
                "enabled": False,
                "priority": 20,
            },
        )
        deleted = client.request(
            "DELETE",
            f"{PATH}/{SOURCE_ID}",
            headers=AUTHORIZATION,
            json={"expected_revision": REVISION},
        )
        catalog = client.get(
            f"{PATH}/{SOURCE_ID}/catalog?q=memory&page=2&page_size=3",
            headers=AUTHORIZATION,
        )

        for response in (listed, probed, created, inspected, replaced, deleted, catalog):
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertNotIn("public_key", response.text)

        self.assertEqual(listed.json()["schema_version"], 1)
        self.assertFalse(listed.json()["acquisition_available"])
        self.assertEqual(
            listed.json()["recommended"]["base_url"],
            "https://registry.branespace.ai",
        )
        self.assertEqual(probed.json()["probe"]["protocol_version"], "1.0")
        self.assertFalse(probed.json()["probe"]["acquisition_available"])
        self.assertEqual(
            set(probed.json()["probe"]),
            {
                "registry_id",
                "registry_name",
                "base_url",
                "api_base_url",
                "protocol_version",
                "anonymous_access",
                "identity_digest",
                "acquisition_ready",
                "acquisition_available",
                "acquisition_unavailable_reason",
                "trusted_keys",
            },
        )
        self.assertEqual(created.json()["source"]["source_id"], SOURCE_ID)
        self.assertEqual(inspected.json()["schema_version"], 1)
        self.assertEqual(inspected.json()["source"]["source_id"], SOURCE_ID)
        self.assertIsNone(inspected.json()["source"]["deleted_at"])
        self.assertFalse(inspected.json()["source"]["acquisition_available"])
        self.assertEqual(
            probed.json()["probe"]["acquisition_unavailable_reason"],
            inspected.json()["source"]["acquisition_unavailable_reason"],
        )
        self.assertEqual(
            set(inspected.json()["source"]),
            {
                "source_id",
                "kind",
                "registry_id",
                "display_name",
                "base_url",
                "api_base_url",
                "protocol_version",
                "anonymous_access",
                "enabled",
                "priority",
                "allow_insecure_http",
                "identity_digest",
                "revision",
                "status",
                "created_at",
                "updated_at",
                "deleted_at",
                "acquisition_ready",
                "acquisition_available",
                "acquisition_unavailable_reason",
                "trusted_keys",
            },
        )
        self.assertEqual(deleted.json()["source"]["deleted_at"], "2026-08-20T12:01:00.000Z")
        self.assertEqual(catalog.json()["items"][0]["plugin_id"], "ai.branespace.memory")
        self.assertFalse(catalog.json()["acquisition_available"])
        self.assertIn(
            (
                "list_catalog",
                {
                    "source_id": SOURCE_ID,
                    "q": "memory",
                    "page": 2,
                    "page_size": 3,
                },
            ),
            endpoint.calls,
        )

    def test_authority_precedes_body_path_query_and_network_work(self) -> None:
        endpoint = _RecordingEndpoint()
        denied = TestClient(route_app(endpoint, allowed=False))

        malformed_probe = denied.post(
            f"{PATH}/probe",
            headers=AUTHORIZATION,
            content="private-sentinel-not-json",
        )
        invalid_catalog = denied.get(
            f"{PATH}/private%24sentinel/catalog?private-sentinel=raw",
            headers=AUTHORIZATION,
        )
        invalid_inspect = denied.get(
            f"{PATH}/private%24sentinel?private-sentinel=raw",
            headers=AUTHORIZATION,
        )
        duplicate = TestClient(route_app(endpoint)).post(
            f"{PATH}/probe",
            headers=[
                ("Authorization", "Bearer local-secret"),
                ("Authorization", "Bearer other-secret"),
            ],
            json={
                "base_url": "https://registry.branespace.ai",
                "allow_insecure_http": False,
            },
        )

        for response in (malformed_probe, invalid_catalog, invalid_inspect, duplicate):
            self.assertEqual(response.status_code, 401, response.text)
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertNotIn("private-sentinel", response.text)
        self.assertEqual(endpoint.calls, [])

    def test_bounded_closed_bodies_and_idempotency_reject_before_endpoint(self) -> None:
        endpoint = _RecordingEndpoint()
        client = TestClient(route_app(endpoint))
        extra = client.post(
            f"{PATH}/probe",
            headers=AUTHORIZATION,
            json={
                "base_url": "https://registry.branespace.ai",
                "allow_insecure_http": False,
                "private-sentinel": "raw",
            },
        )
        oversized = client.post(
            f"{PATH}/probe",
            headers=AUTHORIZATION,
            content="{" + " " * 5_000,
        )
        idempotency = client.post(
            PATH,
            headers={**AUTHORIZATION, "Idempotency-Key": "unexpected"},
            json=create_body(),
        )
        unexpected_query = client.post(
            f"{PATH}/probe?ignored=1",
            headers=AUTHORIZATION,
            json={
                "base_url": "https://registry.branespace.ai",
                "allow_insecure_http": False,
            },
        )
        inspect_idempotency = client.get(
            f"{PATH}/{SOURCE_ID}",
            headers={**AUTHORIZATION, "Idempotency-Key": "unexpected"},
        )
        inspect_query = client.get(
            f"{PATH}/{SOURCE_ID}?ignored=1",
            headers=AUTHORIZATION,
        )

        self.assertEqual(extra.status_code, 422, extra.text)
        self.assertNotIn("private-sentinel", extra.text)
        self.assertNotIn('"raw"', extra.text)
        self.assertEqual(oversized.status_code, 413, oversized.text)
        self.assertEqual(idempotency.status_code, 422, idempotency.text)
        self.assertEqual(unexpected_query.status_code, 422, unexpected_query.text)
        self.assertEqual(inspect_idempotency.status_code, 422, inspect_idempotency.text)
        self.assertEqual(inspect_query.status_code, 422, inspect_query.text)
        self.assertEqual(endpoint.calls, [])
        for response in (
            extra,
            oversized,
            idempotency,
            unexpected_query,
            inspect_idempotency,
            inspect_query,
        ):
            self.assertEqual(response.headers["cache-control"], "no-store")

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
        for failure, expected_status in cases:
            with self.subTest(failure=type(failure).__name__):
                endpoint = _RecordingEndpoint(failures={"create_source": failure})
                response = TestClient(route_app(endpoint)).post(
                    PATH,
                    headers=AUTHORIZATION,
                    json=create_body(),
                )
                self.assertEqual(response.status_code, expected_status, response.text)
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertNotIn("private", response.text)

    def test_exact_source_failures_are_sanitized_and_no_store(self) -> None:
        cases = (
            (PluginRegistrySourceEndpointNotFound("private"), 404),
            (PluginRegistrySourceEndpointUnavailable("private"), 503),
        )
        for failure, expected_status in cases:
            with self.subTest(failure=type(failure).__name__):
                endpoint = _RecordingEndpoint(failures={"get_source": failure})
                response = TestClient(route_app(endpoint)).get(
                    f"{PATH}/{SOURCE_ID}",
                    headers=AUTHORIZATION,
                )

                self.assertEqual(response.status_code, expected_status, response.text)
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertNotIn("private", response.text)

    def test_framework_redirect_method_and_not_found_responses_are_no_store(self) -> None:
        client = TestClient(route_app(_RecordingEndpoint()), follow_redirects=False)
        responses = (
            client.get(f"{PATH}/", headers=AUTHORIZATION),
            client.patch(PATH, headers=AUTHORIZATION),
            client.get(f"{PATH}/{SOURCE_ID}/missing", headers=AUTHORIZATION),
        )

        self.assertEqual([response.status_code for response in responses], [307, 405, 404])
        self.assertTrue(
            all(response.headers["cache-control"] == "no-store" for response in responses)
        )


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
    def __init__(self, *, failures: dict[str, Exception] | None = None) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self._failures = {} if failures is None else failures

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
        failure = self._failures.get(operation)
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
