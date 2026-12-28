from __future__ import annotations

import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from urllib.parse import parse_qs, urlsplit

from branespace.app.services.governance.managed_access.access_token import (
    ManagedAccessTokenVerifier,
)
from branespace.app.services.governance.managed_access.config import (
    ManagedAuthenticationError,
    OidcClientConfiguration,
)
from branespace.app.services.governance.managed_access.oidc import OidcRelyingClient

from .issuer_fixture import ProtocolIssuer


class ManagedOidcTests(unittest.TestCase):
    def setUp(self) -> None:
        self.issuer = ProtocolIssuer()
        self.addCleanup(self.issuer.close)
        self.configuration = OidcClientConfiguration(
            context_id="managed-test",
            issuer=self.issuer.url,
            discovery_url=self.issuer.url + "/.well-known/openid-configuration",
            client_id=self.issuer.client_id,
            redirect_uri="http://127.0.0.1:31337/oidc/callback",
            signing_algorithm="ES256",
            allow_insecure_loopback=True,
            resource=self.issuer.resource,
        )
        self.client = OidcRelyingClient(self.configuration)

    def callback(self) -> str:
        return self.issuer.callback(self.client.begin().authorization_url)

    def test_real_http_code_pkce_login_preserves_subject_and_separates_token_purpose(self) -> None:
        challenge = self.client.begin()
        parameters = parse_qs(urlsplit(challenge.authorization_url).query)
        self.assertEqual(parameters["code_challenge_method"], ["S256"])
        self.assertEqual(parameters["scope"], ["openid branespace:connect"])
        self.assertEqual(parameters["resource"], [self.issuer.resource])
        self.assertNotIn("code_verifier", parameters)
        result = self.client.complete(self.issuer.callback(challenge.authorization_url))
        self.assertEqual(result.identity.subject, "case-Sensitive-Subject")
        self.assertEqual(result.identity.issuer, self.issuer.url)
        self.assertNotIn(result.access_token, repr(result))
        self.assertFalse(hasattr(result, "id_token"))
        verifier = ManagedAccessTokenVerifier(self.configuration)
        identity = verifier.verify("Bearer " + result.access_token)
        self.assertEqual(identity.subject, result.identity.subject)
        with self.assertRaises(ManagedAuthenticationError):
            verifier.verify("Bearer " + self.issuer.last_id_token)

    def test_callback_consumption_precedes_exchange_and_replay(self) -> None:
        callback = self.callback()

        def complete() -> bool:
            try:
                self.client.complete(callback)
                return True
            except ManagedAuthenticationError:
                return False

        with ThreadPoolExecutor(max_workers=2) as executor:
            self.assertEqual(sorted(executor.map(lambda _: complete(), range(2))), [False, True])
        self.assertEqual(self.issuer.token_requests, 1)

    def test_restart_loses_pending_attempts(self) -> None:
        callback = self.callback()
        with self.assertRaises(ManagedAuthenticationError):
            OidcRelyingClient(self.configuration).complete(callback)
        self.assertEqual(self.issuer.token_requests, 0)

    def test_invalid_callback_location_and_duplicates_do_not_reach_token_endpoint(self) -> None:
        callback = self.callback()
        for value in (
            callback.replace("31337", "31338"),
            callback + "&state=duplicate",
            callback + "#x",
        ):
            with self.subTest(callback=value), self.assertRaises(ManagedAuthenticationError):
                self.client.complete(value)
        self.assertEqual(self.issuer.token_requests, 0)

    def test_discovery_cannot_enroll_new_issuer_or_remote_key_destination(self) -> None:
        for values in (
            {"issuer": "https://other.example"},
            {"jwks_uri": "https://other.example/keys"},
            {"code_challenge_methods_supported": ["plain"]},
        ):
            with self.subTest(values=values):
                self.issuer.discovery_changes = values
                with self.assertRaises(ManagedAuthenticationError):
                    self.client.begin()

    def test_loopback_exception_cannot_disable_lan_tls(self) -> None:
        for issuer in (
            "http://10.0.0.1",
            "http://example.test",
            "https://user:password@example.test",
            "https://example.test/#fragment",
        ):
            with self.subTest(issuer=issuer), self.assertRaises(ManagedAuthenticationError):
                replace(self.configuration, issuer=issuer)

    def test_oversized_chunked_exchange_is_bounded_and_never_retried(self) -> None:
        self.issuer.oversized_token_response = True
        callback = self.callback()
        with self.assertRaisesRegex(ManagedAuthenticationError, "exceeds the admitted size"):
            self.client.complete(callback)
        with self.assertRaises(ManagedAuthenticationError):
            self.client.complete(callback)
        self.assertEqual(self.issuer.token_requests, 1)


if __name__ == "__main__":
    unittest.main()
