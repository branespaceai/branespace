from __future__ import annotations

import hmac
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.runtime.web_shell.development_binding import prepare_development_shell_binding
from branespace.app.server.application import main
from branespace.app.services.governance.local_access.browser_bindings import (
    decode_canonical_base64url,
    encode_canonical_base64url,
)
from branespace.bootstrap.home.paths import ensure_home

ORIGIN = "http://127.0.0.1:5173"
CONTEXT = {"Origin": ORIGIN, "Branespace-Shell-Host": "127.0.0.1:5173"}


class DevelopmentShellRecoveryTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = ensure_home(Path(temporary.name) / "home")
        self.initialize_storage(self.home)
        self.now = datetime.now(UTC).replace(microsecond=0)
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.binding_id = str(uuid4())

    def initialize_storage(self, home):
        initialize_selected_core(home)

    def start_generation(self):
        presenter_factory = main.InMemoryWebShellPresenterRegistry
        binding_factory = main.BrowserBindingAuthorityCoordinator
        with (
            patch.object(
                main,
                "InMemoryWebShellPresenterRegistry",
                side_effect=lambda **kw: presenter_factory(**kw, utc_now=lambda: self.now),
            ),
            patch.object(
                main,
                "BrowserBindingAuthorityCoordinator",
                side_effect=lambda **kw: binding_factory(**kw, utc_now=lambda: self.now),
            ),
        ):
            binding = prepare_development_shell_binding(app_home=self.home, shell_url=ORIGIN)
            app = main.create_server_app(
                app_home=self.home,
                local_shell_authority_handoff_shell_url=f"{ORIGIN}/",
                installed_runtime_installation_id=binding.installation_id,
                supervisor_lifetime_id=str(uuid4()),
                reconcile_standard_agentic_foundation_on_start=True,
            )
        launch = app.state.shell_authority_handoff_launch_url
        del app.state.shell_authority_handoff_launch_url
        return app, parse_qs(urlsplit(launch).fragment)

    def post(self, client, path, body, headers=CONTEXT):
        response = client.post(path, headers=headers, json=body)
        # The offline preparation monitor serves the Shell's ordinary outage
        # envelope while Core releases and reacquires the listener.
        if (
            response.status_code == 502
            and response.headers.get("cache-control") == "no-store"
            and response.headers.get("content-type") == "text/plain; charset=utf-8"
            and response.content == b"Core is unavailable."
        ):
            response.raise_for_status()
        payload = response.json()
        self.assertIn(
            response.status_code,
            (200, 201),
            payload.get("code", payload.get("detail")),
        )
        self.assertEqual(response.headers["cache-control"], "no-store")
        return payload

    def sign(self, encoded):
        raw = decode_canonical_base64url(encoded)
        der = self.key.sign(raw, ec.ECDSA(hashes.SHA256()))
        r, s = decode_dss_signature(der)
        return encode_canonical_base64url(r.to_bytes(32, "big") + s.to_bytes(32, "big"))

    def pair(self, client, launch):
        command = self.post(
            client,
            "/api/v1/shell/authority-handoff",
            {"handoff_code": launch["branespace_handoff"][0]},
        )
        headers = {**CONTEXT, "Authorization": f"Bearer {command['authority_token']}"}
        presenter = self.post(
            client,
            "/api/v1/shell/presenter-sessions",
            {
                "schema_id": "agent.run.web_shell_presenter_bootstrap.v1",
                "schema_version": 1,
                "handoff_code": launch["branespace_presenter_handoff"][0],
            },
            headers,
        )
        challenge = self.post(
            client,
            "/api/v2/shell/browser-bindings/registration-challenges",
            {
                "schema": "shell.browser_binding.registration_challenge_request.v2",
                "version": 2,
                "binding_id": self.binding_id,
                "registration_request_id": str(uuid4()),
                "launch_presenter_session_id": presenter["presenter_session_id"],
                "credential_schema": "shell.browser_binding_credential.ecdsa_p256.v2",
                "public_spki_base64url": encode_canonical_base64url(
                    self.key.public_key().public_bytes(
                        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
                    )
                ),
            },
            headers,
        )
        self.post(
            client,
            "/api/v2/shell/browser-bindings/registrations",
            {
                "schema": "shell.browser_binding.registration_proof.v2",
                "version": 2,
                "challenge_id": challenge["challenge_id"],
                "binding_id": self.binding_id,
                "launch_presenter_session_id": presenter["presenter_session_id"],
                "ecdsa_signature_base64url": self.sign(challenge["signing_input_base64url"]),
                "launch_presenter_mac": "hmac-sha256:"
                + hmac.digest(
                    decode_canonical_base64url(presenter["presenter_session_key"]),
                    decode_canonical_base64url(challenge["signing_input_base64url"]),
                    "sha256",
                ).hex(),
            },
            headers,
        )

    def renew(self, client):
        prefix = f"/api/v2/shell/browser-bindings/{self.binding_id}"
        challenge = self.post(
            client,
            f"{prefix}/renewal-challenges",
            {
                "schema": "shell.browser_binding.renewal_challenge_request.v2",
                "version": 2,
                "binding_id": self.binding_id,
                "page_instance_id": str(uuid4()),
                "renewal_request_id": str(uuid4()),
            },
        )
        return self.post(
            client,
            f"{prefix}/renewals",
            {
                "schema": "shell.browser_binding.renewal_proof.v2",
                "version": 2,
                "binding_id": self.binding_id,
                "challenge_id": challenge["challenge_id"],
                "ecdsa_signature_base64url": self.sign(challenge["signing_input_base64url"]),
            },
        )["authority_generation"]

    def test_paired_browser_recovers_after_eight_hours_and_a_new_serve_generation(self):
        first_app, launch = self.start_generation()
        with TestClient(first_app) as client:
            self.pair(client, launch)
            first = self.renew(client)
            self.now += timedelta(hours=9)
            after_sleep = self.renew(client)
            self.assertEqual(first["generation_id"], after_sleep["generation_id"])
            self.assertNotEqual(
                first["presenter_session"]["presenter_session_id"],
                after_sleep["presenter_session"]["presenter_session_id"],
            )

        second_app, unused_launch = self.start_generation()
        with TestClient(second_app) as client:
            # Neither an old bearer nor the newly printed launch participates.
            after_restart = self.renew(client)
            self.assertNotEqual(first["generation_id"], after_restart["generation_id"])
            self.assertNotEqual(
                first["supervisor_lifetime_id"], after_restart["supervisor_lifetime_id"]
            )
            self.assertNotEqual(first["authority_token"], after_restart["authority_token"])
            self.assertEqual(after_restart["presenter_session"]["binding_id"], self.binding_id)
            sibling = self.renew(client)
            self.assertNotEqual(
                sibling["presenter_session"]["presenter_session_id"],
                after_restart["presenter_session"]["presenter_session_id"],
            )
            self.assertTrue(unused_launch)
