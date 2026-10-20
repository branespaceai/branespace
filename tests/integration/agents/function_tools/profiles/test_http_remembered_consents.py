"""Remembered-consent listing and revocation cross the HTTP projection boundary."""

import unittest
from dataclasses import replace
from unittest.mock import Mock

from fastapi.testclient import TestClient

from branespace.surfaces.http.application.asgi import create_asgi_app
from tests.integration.agents.function_tools.profiles.test_http_presets import (
    AUTHORIZATION,
    ID,
    OPAQUE,
    services,
)

ROOT = "/api/v1/agent-tools/remembered-approvals"
HEADERS = {
    **AUTHORIZATION,
    "Origin": "http://127.0.0.1:18873",
    "Branespace-Presenter-Session-Id": OPAQUE,
}


def consent(connection_digest=None):
    return {
        "consent_id": OPAQUE,
        "profile_id": ID,
        "conversation_id": "00000000-0000-4000-8000-000000000002",
        "revision": 1,
        "state": "active",
        "scope": "conversation",
        "tool_name": "update_record",
        "source_id": "fixture.records",
        "provider_plugin_id": "fixture.records",
        "connection_binding_digest": connection_digest,
        "issued_at": "2026-09-28T10:00:00Z",
    }


class RememberedConsentHttpProjectionTests(unittest.TestCase):
    def client(self, record):
        endpoint = Mock()
        endpoint.require_surface.return_value = {
            "authority_scope": "local-node:test",
            "shell_origin": HEADERS["Origin"],
            "presenter_session_id": OPAQUE,
        }
        endpoint.remembered_consents.return_value = {
            "profile_id": ID,
            "approvals": [record],
            "next_cursor": None,
        }
        endpoint.revoke_remembered_consent.return_value = {
            **record,
            "state": "revoked",
            "revision": 2,
        }
        app = create_asgi_app(services=replace(services(None), function_tool_web_endpoint=endpoint))
        return TestClient(app), endpoint

    def test_typed_null_and_existing_connection_digests_survive_list_and_revoke(self):
        for digest in (None, "sha256:" + "a" * 64):
            with self.subTest(connection_digest=digest):
                client, endpoint = self.client(consent(digest))
                with client:
                    listed = client.get(ROOT, params={"profile_id": ID}, headers=HEADERS)
                    self.assertEqual(listed.status_code, 200, listed.text)
                    self.assertEqual(listed.json()["approvals"], [consent(digest)])
                    self.assertEqual(listed.headers["cache-control"], "no-store")
                    endpoint.revoke_remembered_consent.assert_not_called()
                    revoked = client.post(
                        ROOT + "/" + OPAQUE + "/revoke",
                        json={"profile_id": ID, "expected_revision": 1},
                        headers=HEADERS,
                    )
                    self.assertEqual(revoked.status_code, 200, revoked.text)
                    self.assertEqual(
                        revoked.json(), {**consent(digest), "state": "revoked", "revision": 2}
                    )
                    endpoint.revoke_remembered_consent.assert_called_once_with(
                        **endpoint.require_surface.return_value,
                        profile_id=ID,
                        consent_id=OPAQUE,
                        expected_revision=1,
                    )

    def test_nullable_does_not_admit_malformed_connection_commitments(self):
        for digest in ("not-a-digest", 7, "sha256:" + "A" * 64):
            with self.subTest(connection_digest=digest):
                client, _ = self.client(consent(digest))
                with client:
                    listed = client.get(ROOT, params={"profile_id": ID}, headers=HEADERS)
                    self.assertEqual(listed.status_code, 503, listed.text)
                    revoked = client.post(
                        ROOT + "/" + OPAQUE + "/revoke",
                        json={"profile_id": ID, "expected_revision": 1},
                        headers=HEADERS,
                    )
                    self.assertEqual(revoked.status_code, 503, revoked.text)
                    self.assertNotIn("connection_binding_digest", revoked.text)
