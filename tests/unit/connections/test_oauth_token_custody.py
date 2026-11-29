"""Adversarial token wire/custody checks with no network or vault side effects."""

import base64
import json
import pickle
import time
import unittest
from unittest.mock import patch

from branespace.app.runtime.oauth import metadata_http as http
from branespace.app.services.governance.authorizations.custody.token import (
    OAuthTokenCustody,
    OAuthTokenCustodyUnavailable,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAuthCodeExchangeRequest,
    OAuthCodeExchangeResponse,
)
from branespace.plugin_api.runtime.connection_authorization_v1.token import (
    OAuthPrivateTokenParameters,
    OAuthPrivateTokenResult,
    encode_token_form,
    parse_token_response,
)
from tests.contract.authorization.protocol.test_oauth_contracts import request
from tests.support.extensions.mcp_gateway import public_dns
from tests.unit.connections.test_oauth_metadata_http import FakeTlsSocket, response


def parameters():
    return {
        "token_endpoint": "https://issuer.example/token",
        "client_id": "client",
        "client_secret": None,
        "client_auth_method": "none",
        "resource": "https://mcp.example/mcp",
        "scope": "read write",
        "grant_type": "authorization_code",
        "code": "test-code",
        "code_verifier": "A" * 43,
        "redirect_uri": "http://127.0.0.1:7189/callback",
    }


def token_body(**overrides):
    return json.dumps(
        {
            "access_token": "access.test",
            "refresh_token": "refresh.test",
            "token_type": "Bearer",
            "expires_in": 3600,
            **overrides,
        }
    ).encode()


class OAuthTokenCustodyTests(unittest.TestCase):
    def test_large_scope_grants_are_preserved_with_a_bounded_count(self):
        scopes = [f"resource{i:03}:read" for i in range(512)]
        observed = parse_token_response(
            status=200, body=token_body(scope=" ".join(scopes)), requested_scopes=[]
        )
        self.assertEqual(list(observed["scopes"]), scopes)
        with self.assertRaises(ValueError):
            parse_token_response(
                status=200,
                body=token_body(scope=" ".join(scopes + ["one.too.many"])),
                requested_scopes=[],
            )

    def test_opaque_access_tokens_preserve_punctuation_and_reject_header_injection(self):
        for value in ("fixture-user:fixture-grant:fixture-secret", "opaque!#$%&'*+,;=@[]{}"):
            with self.subTest(value=value):
                observed = parse_token_response(
                    status=200, body=token_body(access_token=value), requested_scopes=[]
                )
                self.assertEqual(observed["access_token"], value)
        for value in (
            "",
            "has space",
            "\ttoken",
            "token\r\nX-Injected: yes",
            "token\x00",
            "token\x7f",
            "tökén",
            "x" * 8193,
        ):
            with (
                self.subTest(value=value),
                self.assertRaisesRegex(ValueError, "^oauth_private_token_response_invalid$"),
            ):
                parse_token_response(
                    status=200, body=token_body(access_token=value), requested_scopes=[]
                )

    def setUp(self):
        self.sent = OAuthCodeExchangeRequest(
            request("code_exchange") | {"deadline_epoch_ms": time.time_ns() // 1_000_000 + 30000}
        )
        self.calls = []

    def custody(self):
        def post(**kwargs):
            self.assertEqual(self.calls, ["dispatch"])
            self.calls.append("post")
            return 200, token_body()

        return OAuthTokenCustody(
            request=self.sent,
            require_current=lambda: None,
            mark_dispatch=lambda d: (
                self.calls.append("dispatch") if d == self.sent.digest else self.fail()
            ),
            load_parameters=lambda: OAuthPrivateTokenParameters(self.sent, parameters=parameters()),
            post_once=post,
        )

    def test_exact_form_response_and_one_use_pair(self):
        custody = self.custody()
        with self.assertRaises(TypeError):
            pickle.dumps(custody)
        values = custody.context.token_parameters.consume_for(self.sent)
        body, authorization = encode_token_form(values)
        result = custody.context.transport.exchange_token(
            request_commitment_digest=self.sent.digest, body=body, authorization=authorization
        )
        status, received = result.consume_for(self.sent)
        observation = parse_token_response(
            status=status, body=received, requested_scopes=["read", "write"]
        )
        digest = custody.context.result_sink.submit_token(
            OAuthPrivateTokenResult(self.sent, observation=observation)
        )
        public = OAuthCodeExchangeResponse(
            {
                "schema_version": 1,
                "operation_id": self.sent.payload["operation_id"],
                "outcome": "succeeded",
                "private_result_commitment_digest": digest,
                "private_payload_serialized": False,
            }
        )
        _, private = custody.finish(public)
        self.assertEqual(private.consume_for(self.sent)["access_token"], "access.test")
        with self.assertRaises(OAuthTokenCustodyUnavailable):
            custody.finish(public)
        with self.assertRaises(OAuthTokenCustodyUnavailable):
            custody.context.transport.exchange_token(
                request_commitment_digest=self.sent.digest, body=body, authorization=authorization
            )
        self.assertEqual(self.calls, ["dispatch", "post"])
        self.assertNotIn("access.test", repr(custody))
        custody.close()
        with self.assertRaises(OAuthTokenCustodyUnavailable):
            custody.context.require_token_operation(self.sent)

    def test_altered_form_or_client_auth_never_dispatches_and_is_not_retryable(self):
        for replacement in (
            b"resource=https%3A%2F%2Fevil.example",
            b"resource=x&resource=y",
            b"code=other",
        ):
            custody = self.custody()
            custody.context.token_parameters.consume_for(self.sent)
            for body in (replacement, encode_token_form(parameters())[0]):
                with self.assertRaises(OAuthTokenCustodyUnavailable):
                    custody.context.transport.exchange_token(
                        request_commitment_digest=self.sent.digest, body=body, authorization=None
                    )
            self.assertEqual(self.calls, [])
            custody.close()
        custody = self.custody()
        custody.context.token_parameters.consume_for(self.sent)
        with self.assertRaises(OAuthTokenCustodyUnavailable):
            custody.context.transport.exchange_token(
                request_commitment_digest=self.sent.digest,
                body=encode_token_form(parameters())[0],
                authorization="Basic ZXZpbA==",
            )
        self.assertEqual(self.calls, [])

    def test_provider_cannot_replace_the_observed_token_or_submit_before_post(self):
        custody = self.custody()
        observation = parse_token_response(
            status=200, body=token_body(), requested_scopes=["read", "write"]
        )
        with self.assertRaises(OAuthTokenCustodyUnavailable):
            custody.context.result_sink.submit_token(
                OAuthPrivateTokenResult(self.sent, observation=observation)
            )
        values = custody.context.token_parameters.consume_for(self.sent)
        body, authorization = encode_token_form(values)
        custody.context.transport.exchange_token(
            request_commitment_digest=self.sent.digest, body=body, authorization=authorization
        )
        with self.assertRaises(OAuthTokenCustodyUnavailable):
            custody.context.result_sink.submit_token(
                OAuthPrivateTokenResult(
                    self.sent, observation=dict(observation, access_token="substituted")
                )
            )
        retained = custody.quarantine_observation().consume_for(self.sent)
        self.assertEqual(retained["access_token"], "access.test")
        custody.close()

    def test_access_token_needs_a_bounded_disclosed_lifetime(self):
        token = json.loads(token_body())
        del token["expires_in"]
        with self.assertRaisesRegex(ValueError, "^oauth_private_token_response_invalid$"):
            parse_token_response(status=200, body=json.dumps(token).encode(), requested_scopes=[])
        for seconds in (1, 86400):
            with self.subTest(seconds=seconds):
                result = parse_token_response(
                    status=200, body=token_body(expires_in=seconds), requested_scopes=[]
                )
                self.assertEqual(result["expires_in"], seconds)

    def test_scope_evidence_and_expiry_are_strict_and_extensions_are_discarded(self):
        for changes in (
            {"scope": "read read"},
            {"scope": "read  write"},
            {"scope": "read\twrite"},
            {"scope": None},
            {"expires_in": True},
            {"expires_in": "3600"},
            {"expires_in": 0},
            {"expires_in": 86401},
            {"token_type": "DPoP"},
            {"access_token": "line\r\nbreak"},
            {"refresh_token": None},
        ):
            with (
                self.subTest(changes=changes),
                self.assertRaisesRegex(ValueError, "^oauth_private_token_response_invalid$"),
            ):
                parse_token_response(
                    status=200, body=token_body(**changes), requested_scopes=["read"]
                )
        with self.assertRaises(ValueError):
            parse_token_response(
                status=200, body=b'{"access_token":"a","access_token":"b"}', requested_scopes=[]
            )
        for scope, expected in (("", []), ("write read", ["read", "write"]), ("admin", ["admin"])):
            observed = parse_token_response(
                status=200,
                body=token_body(scope=scope, provider_private_extension="discard"),
                requested_scopes=["read"],
            )
            self.assertEqual(list(observed["scopes"]), expected)
            self.assertNotIn("provider_private_extension", observed)

    def test_basic_auth_encodes_each_credential_and_never_puts_it_in_body(self):
        value = parameters() | {
            "client_id": "id: x",
            "client_auth_method": "client_secret_basic",
            "client_secret": "s:+ /",
        }
        body, header = encode_token_form(value)
        self.assertEqual(base64.b64decode(header[6:]), b"id%3A+x:s%3A%2B+%2F")
        self.assertNotIn(b"client_secret", body)
        self.assertNotIn(b"client_id", body)

    def test_token_transport_posts_once_with_smaller_body_limit_and_no_redirect(self):
        for reply, succeeds in (
            (response(token_body()), True),
            (response(b"{}", status=302), False),
            (response(b"x" * 65537), False),
        ):
            transport = http.OAuthTokenHttpTransport(
                request=self.sent,
                source_uri=parameters()["token_endpoint"],
                resolver=http.OAuthPublicDnsResolver(),
                require_authorized_dispatch=lambda *_: None,
            )
            connection = FakeTlsSocket(reply)
            with (
                patch.object(http.socket, "getaddrinfo", side_effect=public_dns),
                patch.object(transport, "_open_connection", return_value=connection) as opened,
            ):
                if succeeds:
                    self.assertEqual(
                        transport.post_once(body=b"grant_type=authorization_code"),
                        (200, token_body()),
                    )
                else:
                    with self.assertRaises(http.OAuthMetadataTransportUnavailable):
                        transport.post_once(body=b"grant_type=authorization_code")
                with self.assertRaises(http.OAuthMetadataTransportUnavailable):
                    transport.post_once(body=b"grant_type=authorization_code")
                self.assertEqual(opened.call_count, 1)
            self.assertTrue(
                connection.sent[0].startswith(b"POST /token HTTP/1.1\r\nHost: issuer.example\r\n")
            )
            self.assertTrue(connection.closed)
