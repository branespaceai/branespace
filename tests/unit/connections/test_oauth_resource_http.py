"""One exact typed resource request through the production resolver/HTTP parser."""

import copy
import pickle
import socket
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime import oauth_resource_http as http
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    protected_resource_request_commitment,
)
from branespace.plugin_api.runtime.connection_authorization_v1 import (
    send_protected_resource_request,
)
from tests.support.extensions.mcp_gateway import public_dns
from tests.unit.connections.test_oauth_metadata_http import FakeTlsSocket, response

TARGET = "https://resource.example/api/items?q=one%2Ftwo"
TOKEN = "fixture-user:fixture-grant:fixture.typed.resource.bearer"


class OAuthResourceHttpTests(unittest.TestCase):
    def setUp(self):
        self.consumed, self.reads, self.received = [], [], []
        self.plan = dict(
            method="GET", target=TARGET, headers={"accept": "application/json"}, body=b""
        )
        self.current = True

    def require_current(self):
        if not self.current:
            raise ValueError("synthetic-private-error")

    def consume(self, address, binding):
        self.assertEqual(binding, address.binding_digest)
        self.consumed.append(address)

    def read(self):
        self.assertEqual(len(self.consumed), 1)
        self.reads.append(True)
        return TOKEN

    def receive(self, address, status, raw):
        self.assertEqual(self.consumed, [address])
        self.received.append((status, raw))

    def prepare(self, **changes):
        fields = dict(
            operation_id=str(uuid4()),
            endpoint="https://resource.example/api",
            target=self.plan["target"],
            request_digest=protected_resource_request_commitment(**self.plan),
            deadline_epoch_ms=time.time_ns() // 1_000_000 + 30000,
            resolver=http.OAuthPublicDnsResolver(),
            require_current=self.require_current,
            consume_address=self.consume,
            read_access_token=self.read,
            receive_response=self.receive,
        )
        return http.prepare_oauth_resource_address(**(fields | changes))

    def test_single_exact_request_consumes_address_before_token_and_has_no_ambient_proxy(self):
        connection = FakeTlsSocket(response(b'{"items":[]}'))
        with (
            patch("socket.getaddrinfo", side_effect=public_dns) as dns,
            patch.object(http, "open_oauth_pinned_connection", return_value=connection) as opened,
            patch.dict("os.environ", {"HTTPS_PROXY": "http://127.0.0.1:1"}),
        ):
            address = self.prepare()
            result = send_protected_resource_request(address, **self.plan)
            self.assertEqual(result, (200, b'{"items":[]}'))
            self.assertEqual(self.received, [result])
            self.assertEqual(self.reads, [True])
            self.assertEqual(dns.call_count, 3)
            self.assertEqual(opened.call_args.args[0].addresses, ("8.8.8.8",))
            with self.assertRaises(http.OAuthResourceTransportUnavailable):
                send_protected_resource_request(address, **self.plan)
            opened.assert_called_once()
        self.assertEqual(
            connection.sent,
            [
                b"GET /api/items?q=one%2Ftwo HTTP/1.1\r\nHost: resource.example\r\n"
                b"Accept-Encoding: identity\r\nConnection: close\r\n"
                b"Authorization: Bearer fixture-user:fixture-grant:fixture.typed.resource.bearer\r\n"
                b"Content-Length: 0\r\n"
                b"accept: application/json\r\n\r\n",
            ],
        )
        self.assertTrue(connection.closed)

    def test_request_substitution_and_unacknowledged_dispatch_release_no_token_or_bytes(self):
        for change in (
            {"method": "DELETE"},
            {"target": TARGET + "&other=true"},
            {"headers": {"accept": "text/plain"}},
            {"body": b"changed"},
        ):
            with (
                patch("socket.getaddrinfo", side_effect=public_dns),
                patch.object(http, "open_oauth_pinned_connection") as opened,
            ):
                address = self.prepare()
                with self.assertRaises(http.OAuthResourceTransportUnavailable):
                    send_protected_resource_request(address, **(self.plan | change))
                opened.assert_not_called()
        with (
            patch("socket.getaddrinfo", side_effect=public_dns),
            patch.object(http, "open_oauth_pinned_connection") as opened,
        ):
            address = self.prepare(consume_address=lambda *_: False)
            with self.assertRaises(http.OAuthResourceTransportUnavailable):
                send_protected_resource_request(address, **self.plan)
            opened.assert_not_called()
        self.assertEqual(self.reads, [])

    def test_bad_target_and_mixed_dns_answers_are_rejected_before_token_access(self):
        with patch("socket.getaddrinfo") as dns:
            for target in (
                "http://resource.example/api",
                "https://127.0.0.1/api",
                "https://resource.example/other",
                "https://resource.example/api/../other",
                "https://resource.example/api#fragment",
                "https://other.example/api",
                "https://resource.example/api?q=%0D%0Aheader",
            ):
                with (
                    self.subTest(target=target),
                    self.assertRaises(http.OAuthResourceTransportUnavailable),
                ):
                    self.prepare(target=target)
            dns.assert_not_called()
        mixed = public_dns("resource.example", 443) + [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", 443)),
        ]
        with (
            patch("socket.getaddrinfo", return_value=mixed),
            self.assertRaises(http.OAuthResourceTransportUnavailable),
        ):
            self.prepare()
        self.assertEqual(self.reads, [])

    def test_dns_drift_after_tls_and_currentness_loss_prevent_token_access(self):
        first = public_dns("resource.example", 443)
        changed = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.1.1.1", 443))]
        connection = FakeTlsSocket(response())
        with (
            patch("socket.getaddrinfo", side_effect=[first, first, changed]),
            patch.object(http, "open_oauth_pinned_connection", return_value=connection),
        ):
            address = self.prepare()
            with self.assertRaises(http.OAuthResourceTransportUnavailable):
                send_protected_resource_request(address, **self.plan)
        with patch("socket.getaddrinfo", side_effect=public_dns):
            address = self.prepare()
            self.current = False
            with self.assertRaisesRegex(
                http.OAuthResourceTransportUnavailable, "^oauth_resource_transport_unavailable$"
            ):
                send_protected_resource_request(address, **self.plan)
        self.assertEqual(self.reads, [])
        self.assertEqual(connection.sent, [])

    def test_redirect_does_not_follow_and_401_does_not_refresh_or_retry(self):
        for status in (302, 401):
            self.consumed.clear()
            connection = FakeTlsSocket(response(b"{}", status=status))
            with (
                patch("socket.getaddrinfo", side_effect=public_dns),
                patch.object(
                    http, "open_oauth_pinned_connection", return_value=connection
                ) as opened,
            ):
                address = self.prepare()
                if status == 302:
                    with self.assertRaises(http.OAuthResourceTransportUnavailable):
                        send_protected_resource_request(address, **self.plan)
                else:
                    self.assertEqual(
                        send_protected_resource_request(address, **self.plan), (401, b"{}")
                    )
                opened.assert_called_once()
                self.assertEqual(len(connection.sent), 1)
        self.assertEqual(self.received, [(401, b"{}")])

    def test_request_token_reflection_is_blocked_and_address_cannot_escape(self):
        self.plan["target"] = "https://resource.example/api?ref=" + TOKEN
        connection = FakeTlsSocket(response())
        with (
            patch("socket.getaddrinfo", side_effect=public_dns),
            patch.object(http, "open_oauth_pinned_connection", return_value=connection),
        ):
            address = self.prepare()
            for operation in (copy.copy, copy.deepcopy, pickle.dumps):
                with self.assertRaises(http.OAuthResourceTransportUnavailable):
                    operation(address)
            self.assertNotIn(TARGET, repr(address))
            with self.assertRaises(http.OAuthResourceTransportUnavailable):
                send_protected_resource_request(address, **self.plan)
        self.assertEqual(connection.sent, [])
        self.assertEqual(self.received, [])

    def test_one_mebibyte_response_boundary_and_closed_request_headers(self):
        raw = b"x" * 1048576
        connection = FakeTlsSocket(response(raw))
        with (
            patch("socket.getaddrinfo", side_effect=public_dns),
            patch.object(http, "open_oauth_pinned_connection", return_value=connection),
        ):
            self.assertEqual(
                send_protected_resource_request(self.prepare(), **self.plan), (200, raw)
            )
        for change in (
            {"body": b"x" * 1048577, "method": "POST"},
            {"headers": {"authorization": "Bearer synthetic"}},
            {"headers": {"host": "other.example"}},
            {"headers": {"cookie": "synthetic"}},
            {"headers": {"x-value": "a\r\nb"}},
            {"headers": {"x-value": "x" * 4097}},
            {"method": "CONNECT"},
        ):
            with self.subTest(change=tuple(change)), self.assertRaises(ValueError):
                protected_resource_request_commitment(**(self.plan | change))


if __name__ == "__main__":
    unittest.main()
