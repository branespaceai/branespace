from __future__ import annotations

import unittest

from fastapi.testclient import TestClient

from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.extensions.domain_record_authorities.contracts import (
    DomainRecordAuthorityListProjection,
    DomainRecordAuthorityModeProjection,
    DomainRecordAuthorityProjection,
)
from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService

AUTHORIZATION = {"Authorization": "Bearer domain-record-authority-test"}


class HttpDomainRecordAuthorityTests(unittest.TestCase):
    def test_list_is_discoverable_bounded_domain_neutral_and_no_store(self) -> None:
        endpoint = _Endpoint()
        response = TestClient(_route_app(endpoint)).get(
            "/api/v1/domain-record-authorities",
            headers=AUTHORIZATION,
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        payload = response.json()
        self.assertEqual(payload["authorities"][0]["plugin_id"], "example.records")
        self.assertEqual(
            payload["authorities"][0]["authority_scope_digest"],
            "sha256:" + "2" * 64,
        )
        self.assertEqual(
            payload["authorities"][0]["disclosure_codes"],
            [
                "remote_canonical_ownership",
                "user_owned_remote_egress",
                "remote_record_mutation",
                "no_synchronization",
                "dataset_switch",
            ],
        )
        serialized = str(payload)
        self.assertNotIn("provider_id", serialized)
        self.assertNotIn("connection_type_id", serialized)
        self.assertNotIn("secret_ref", serialized)

    def test_external_selection_requires_explicit_true_and_passes_cas(self) -> None:
        endpoint = _Endpoint()
        client = TestClient(_route_app(endpoint))
        rejected = client.post(
            "/api/v1/domain-record-authorities/example.records/select-external",
            headers=AUTHORIZATION,
            json={
                "expected_settings_revision": "revision-1",
                "mode_id": "remote",
                "authorize_exact_scope": False,
            },
        )
        accepted = client.post(
            "/api/v1/domain-record-authorities/example.records/select-external",
            headers=AUTHORIZATION,
            json={
                "expected_settings_revision": "revision-1",
                "mode_id": "remote",
                "authorize_exact_scope": True,
            },
        )

        self.assertEqual(rejected.status_code, 422, rejected.text)
        self.assertEqual(accepted.status_code, 200, accepted.text)
        self.assertEqual(
            endpoint.external_calls,
            [
                {
                    "plugin_id": "example.records",
                    "expected_settings_revision": "revision-1",
                    "mode_id": "remote",
                    "authorize_exact_scope": True,
                }
            ],
        )

    def test_authority_is_required_before_command(self) -> None:
        endpoint = _Endpoint()
        response = TestClient(_route_app(endpoint, allowed=False)).post(
            "/api/v1/domain-record-authorities/example.records/select-local",
            headers=AUTHORIZATION,
            json={"expected_settings_revision": "revision-2"},
        )

        self.assertEqual(response.status_code, 401, response.text)
        self.assertEqual(endpoint.local_calls, [])


def _route_app(endpoint: object, *, allowed: bool = True) -> object:
    status = KernelStatus(
        checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
    )
    return create_asgi_app(
        services=HttpServices(
            status_service=StaticStatusService(status),
            local_http_command_authority_verifier=FakeAuthorityVerifier(allowed=allowed),
            domain_record_authority_endpoint=endpoint,
        )
    )


class _Endpoint:
    def __init__(self) -> None:
        self.external_calls: list[dict[str, object]] = []
        self.local_calls: list[dict[str, object]] = []

    def list_authorities(self) -> DomainRecordAuthorityListProjection:
        return DomainRecordAuthorityListProjection(authorities=(self._projection(),))

    def inspect(self, *, plugin_id: str) -> DomainRecordAuthorityProjection:
        if plugin_id != "example.records":
            raise AssertionError(plugin_id)
        return self._projection()

    def select_external(self, **values: object) -> DomainRecordAuthorityProjection:
        self.external_calls.append(values)
        return self._projection(selected="remote")

    def select_local(self, **values: object) -> DomainRecordAuthorityProjection:
        self.local_calls.append(values)
        return self._projection(selected="local")

    def _projection(self, *, selected: str = "local") -> DomainRecordAuthorityProjection:
        return DomainRecordAuthorityProjection(
            plugin_id="example.records",
            plugin_version="1.0.0",
            manifest_digest="sha256:" + "1" * 64,
            settings_revision="revision-1",
            authority_scope_digest="sha256:" + "2" * 64,
            selected_mode_id=selected,
            record_type_ids=("example.record.v1",),
            disclosure_codes=(
                "remote_canonical_ownership",
                "user_owned_remote_egress",
                "remote_record_mutation",
                "no_synchronization",
                "dataset_switch",
            ),
            modes=(
                DomainRecordAuthorityModeProjection(
                    mode_id="local",
                    kind="core_local",
                    selected=selected == "local",
                    ready=True,
                    blocker_codes=(),
                ),
                DomainRecordAuthorityModeProjection(
                    mode_id="remote",
                    kind="external_provider",
                    selected=selected == "remote",
                    ready=False,
                    blocker_codes=("authorization_required",),
                ),
            ),
        )


if __name__ == "__main__":
    unittest.main()
