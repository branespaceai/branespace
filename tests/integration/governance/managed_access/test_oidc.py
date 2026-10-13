from __future__ import annotations

import base64
import json
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from joserfc import jwt
from joserfc.jwk import ECKey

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

    def test_state_mismatch_does_not_reach_token_endpoint(self) -> None:
        callback = self.callback()
        state = parse_qs(urlsplit(callback).query)["state"][0]
        with self.assertRaises(ManagedAuthenticationError):
            self.client.complete(callback.replace(state, "unknown"))
        self.assertEqual(self.issuer.token_requests, 0)

    def test_wrong_login_claims_fail_closed_without_exposing_tokens(self) -> None:
        now = int(time.time())
        changes = (
            {"iss": "https://other.example"},
            {"aud": "other-client"},
            {"nonce": "wrong"},
            {"at_hash": "wrong"},
            {"iat": now + 100},
            {"iat": now - 400},
            {"exp": now - 1},
            {"sub": 1},
            {"azp": "other-client"},
            {"aud": [self.issuer.client_id, "other-client"]},
        )
        for values in changes:
            with self.subTest(values=values):
                self.issuer.claim_changes = values
                with self.assertRaises(ManagedAuthenticationError) as failure:
                    self.client.complete(self.callback())
                self.assertNotIn(self.issuer.last_id_token, str(failure.exception))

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

    def test_login_attempt_expiration_uses_monotonic_deadline(self) -> None:
        elapsed = [0.0]
        client = OidcRelyingClient(self.configuration, monotonic=lambda: elapsed[0])
        callback = self.issuer.callback(client.begin().authorization_url)
        elapsed[0] = 301
        with self.assertRaises(ManagedAuthenticationError):
            client.complete(callback)
        self.assertEqual(self.issuer.token_requests, 0)

    def test_exchange_finishing_after_login_deadline_cannot_publish_a_new_login(self) -> None:
        elapsed = [0.0]
        client = OidcRelyingClient(self.configuration, monotonic=lambda: elapsed[0])
        callback = self.issuer.callback(client.begin().authorization_url)
        original = self.issuer.server.RequestHandlerClass.do_POST

        def complete_after_deadline(handler):
            # Advance the caller's monotonic clock at the actual issuer exchange.
            elapsed[0] = 301.0
            original(handler)

        with (
            patch.object(
                self.issuer.server.RequestHandlerClass, "do_POST", complete_after_deadline
            ),
            self.assertRaisesRegex(ManagedAuthenticationError, "exceeded its lifetime"),
        ):
            client.complete(callback)
        self.assertEqual(self.issuer.token_requests, 1)
        with self.assertRaises(ManagedAuthenticationError):
            client.complete(callback)

    def test_access_token_rejects_wrong_purpose_audience_client_and_lifetime(self) -> None:
        verifier = ManagedAccessTokenVerifier(self.configuration)
        now = int(time.time())
        changes = (
            {"iss": "https://other.example"},
            {"aud": "https://another.example"},
            {"client_id": "another-client"},
            {"scope": "openid"},
            {"exp": now + 3600},
            {"iat": now + 10},
            {"exp": now - 1},
            {"sub": 1},
        )
        for values in changes:
            with self.subTest(values=values), self.assertRaises(ManagedAuthenticationError):
                verifier.verify("Bearer " + self.issuer.access_token(changes=values))
        for typ in (None, "JWT", "id+jwt"):
            with self.subTest(typ=typ), self.assertRaises(ManagedAuthenticationError):
                verifier.verify("Bearer " + self.issuer.access_token(typ=typ))

    def test_roles_are_not_mapped_and_current_keys_required_on_each_verification(self) -> None:
        verifier = ManagedAccessTokenVerifier(self.configuration)
        token = self.issuer.access_token(changes={"roles": ["admin"], "email": "same@example.test"})
        identity = verifier.verify("Bearer " + token)
        self.assertFalse(hasattr(identity, "roles"))
        self.assertFalse(hasattr(identity, "email"))
        self.issuer.key_failure = True
        with self.assertRaises(ManagedAuthenticationError):
            verifier.verify("Bearer " + token)

    def test_signing_key_replacement_preserves_identity_and_rejects_retired_key(self) -> None:
        verifier = ManagedAccessTokenVerifier(self.configuration)
        old_token = self.issuer.access_token()
        original = verifier.verify("Bearer " + old_token)

        self.issuer.key = ECKey.generate_key("P-256")
        self.issuer.key.ensure_kid()
        current = verifier.verify("Bearer " + self.issuer.access_token())
        self.assertEqual(current.subject, original.subject)
        self.assertEqual(current.issuer, original.issuer)
        self.assertFalse(hasattr(current, "roles"))
        with self.assertRaises(ManagedAuthenticationError):
            verifier.verify("Bearer " + old_token)

    def test_loopback_exception_cannot_disable_lan_tls(self) -> None:
        for issuer in (
            "http://10.0.0.1",
            "http://example.test",
            "https://user:password@example.test",
            "https://example.test/#fragment",
        ):
            with self.subTest(issuer=issuer), self.assertRaises(ManagedAuthenticationError):
                replace(self.configuration, issuer=issuer)

    def test_unqualified_signing_algorithms_are_not_admitted(self) -> None:
        for algorithm in ("none", "HS256", "Ed25519"):
            with self.subTest(algorithm=algorithm), self.assertRaises(ManagedAuthenticationError):
                replace(self.configuration, signing_algorithm=algorithm)

    def test_oversized_chunked_exchange_is_bounded_and_never_retried(self) -> None:
        self.issuer.oversized_token_response = True
        callback = self.callback()
        with self.assertRaisesRegex(ManagedAuthenticationError, "exceeds the admitted size"):
            self.client.complete(callback)
        with self.assertRaises(ManagedAuthenticationError):
            self.client.complete(callback)
        self.assertEqual(self.issuer.token_requests, 1)

    def test_private_ca_is_explicit_and_certificate_verification_cannot_be_disabled(self) -> None:
        issuer = ProtocolIssuer(tls=True)
        self.addCleanup(issuer.close)
        configuration = replace(
            self.configuration,
            issuer=issuer.url,
            discovery_url=issuer.url + "/.well-known/openid-configuration",
            allow_insecure_loopback=False,
        )
        with self.assertRaises(ManagedAuthenticationError):
            OidcRelyingClient(configuration).begin()
        challenge = OidcRelyingClient(replace(configuration, tls_ca_file=issuer.ca_file)).begin()
        self.assertTrue(challenge.authorization_url.startswith(issuer.url + "/authorize?"))

    def test_unsigned_tampered_and_embedded_key_tokens_are_rejected(self) -> None:
        verifier = ManagedAccessTokenVerifier(self.configuration)
        legitimate = self.issuer.access_token()
        header, payload, signature = legitimate.split(".")
        tampered = ".".join(
            (header, payload, ("A" if signature[0] != "A" else "B") + signature[1:])
        )
        unsigned_header = (
            base64.urlsafe_b64encode(b'{"alg":"none","typ":"at+jwt"}').decode().rstrip("=")
        )
        unsigned = unsigned_header + "." + payload + "."
        general = json.dumps({"payload": payload, "signatures": []}, separators=(",", ":"))
        attacker = ECKey.generate_key("P-256")
        claims = jwt.decode(legitimate, self.issuer.key, algorithms=["ES256"]).claims
        embedded = jwt.encode(
            {
                "alg": "ES256",
                "typ": "at+jwt",
                "kid": "unknown",
                "jwk": attacker.as_dict(private=False),
            },
            claims,
            attacker,
        )
        for token in (tampered, unsigned, general, embedded):
            with self.assertRaises(ManagedAuthenticationError):
                verifier.verify("Bearer " + token)


if __name__ == "__main__":
    unittest.main()
