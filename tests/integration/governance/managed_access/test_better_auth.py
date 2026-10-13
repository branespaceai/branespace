from __future__ import annotations

import json
import os
import unittest
from pathlib import Path
from urllib.parse import urlsplit

import httpx2

from branespace.app.services.governance.managed_access.access_token import (
    ManagedAccessTokenVerifier,
)
from branespace.app.services.governance.managed_access.config import (
    ManagedAuthenticationError,
    OidcClientConfiguration,
)
from branespace.app.services.governance.managed_access.oidc import OidcRelyingClient


class BetterAuthInteroperabilityTests(unittest.TestCase):
    """Explicit disposable ID fixture only; never discover/use developer accounts."""

    @unittest.skipUnless(
        os.environ.get("BRANESPACE_ID_FIXTURE"), "disposable ID fixture not supplied"
    )
    def test_real_better_auth_login_and_resource_access_token(self) -> None:
        fixture = json.loads(Path(os.environ["BRANESPACE_ID_FIXTURE"]).read_text())
        configuration = OidcClientConfiguration(
            context_id="disposable-id-proof",
            issuer=fixture["issuer"],
            discovery_url=fixture["issuer"] + "/.well-known/openid-configuration",
            client_id=fixture["clientId"],
            redirect_uri="http://127.0.0.1:31337/oidc/callback",
            signing_algorithm="ES256",
            resource="https://workspace.example.invalid",
            allow_insecure_loopback=True,
        )
        relying_client = OidcRelyingClient(configuration)
        challenge = relying_client.begin()
        with httpx2.Client(trust_env=False, follow_redirects=False, timeout=10) as browser:
            response = browser.get(
                challenge.authorization_url,
                headers={"Origin": configuration.issuer, "Accept": "application/json"},
            )
            self.assertIn(response.status_code, (200, 302))
            target = (
                response.headers["location"]
                if response.status_code == 302
                else response.json()["url"]
            )
            if urlsplit(target).path == "/sign-in":
                response = browser.post(
                    configuration.issuer + "/api/auth/sign-in/email",
                    headers={"Origin": configuration.issuer},
                    json={**fixture["account"], "oauth_query": urlsplit(target).query},
                )
                self.assertEqual(response.status_code, 200, "synthetic account login failed")
                target = response.json()["url"]
            if urlsplit(target).path == "/consent":
                response = browser.post(
                    configuration.issuer + "/api/auth/oauth2/consent",
                    headers={"Origin": configuration.issuer},
                    json={"accept": True, "oauth_query": urlsplit(target).query},
                )
                self.assertEqual(response.status_code, 200, "synthetic account consent failed")
                target = response.json()["url"]
        result = relying_client.complete(target)
        self.assertEqual(result.identity.subject, fixture["userId"])
        self.assertEqual(result.identity.issuer, configuration.issuer)
        verifier = ManagedAccessTokenVerifier(configuration)
        identity = verifier.verify("Bearer " + result.access_token)
        self.assertEqual(identity.subject, fixture["userId"])
        self.assertEqual(identity.audience, configuration.resource)
        with self.assertRaises(ManagedAuthenticationError):
            relying_client.complete(target)


if __name__ == "__main__":
    unittest.main()
