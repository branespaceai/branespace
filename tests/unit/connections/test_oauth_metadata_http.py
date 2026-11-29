"""Sealed HTTP wire, complete DNS sets, one-use dispatch and bounded reads."""

from __future__ import annotations

import hashlib
import json
import pickle
import socket
import time
import unittest
from threading import Event
from unittest.mock import patch

from branespace.app.runtime.oauth import metadata_http as http
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAuthMetadataReadRequest,
)
from tests.contract.authorization.protocol.test_oauth_contracts import frozen, request
from tests.support.extensions.mcp_gateway import public_dns

SOURCE = "https://mcp.example/.well-known/oauth-protected-resource/mcp"


class FakeTlsSocket:
    def __init__(self, wire, *, chunk_size=8192):
        self.wire, self.chunk_size = bytearray(wire), chunk_size
        self.sent, self.timeouts, self.connections = [], [], []
        self.closed = False

    def recv(self, count):
        size = min(count, self.chunk_size, len(self.wire))
        result = bytes(self.wire[:size])
        del self.wire[:size]
        return result

    def sendall(self, body):
        self.sent.append(body)

    def settimeout(self, timeout):
        self.timeouts.append(timeout)

    def close(self):
        self.closed = True


def response(body=b"{}", *, status=200, fields=()):
    return (
        f"HTTP/1.1 {status} Response\r\nContent-Type: application/json\r\n".encode()
        + f"Content-Length: {len(body)}\r\n".encode()
        + b"".join(name + b": " + value + b"\r\n" for name, value in fields)
        + b"\r\n"
        + body
    )


class OAuthMetadataHttpTests(unittest.TestCase):
    def test_actual_fixed_network_policy_matches_the_frozen_commitment(self):
        expected = frozen("Frozen public metadata network policy")
        actual = to_json_compatible(http.PUBLIC_METADATA_POLICY)
        self.assertEqual(actual, expected["policy"])
        independent = (
            "sha256:"
            + hashlib.sha256(
                json.dumps(
                    {"protocol": http.PUBLIC_METADATA_POLICY_ID, "value": actual},
                    sort_keys=True,
                    separators=(",", ":"),
                    ensure_ascii=False,
                    allow_nan=False,
                ).encode()
            ).hexdigest()
        )
        self.assertEqual(independent, expected["digest"])
        self.assertEqual(http.PUBLIC_METADATA_POLICY_DIGEST, independent)
        with self.assertRaises(TypeError):
            http.PUBLIC_METADATA_POLICY["maximum_dns_answers"] = 1000
        with self.assertRaises(TypeError):
            http.PUBLIC_METADATA_POLICY["address_rules"]["allowed_ipv6_network"] = "::/0"

    def setUp(self):
        self.sent = OAuthMetadataReadRequest(
            request() | {"deadline_epoch_ms": time.time_ns() // 1_000_000 + 30_000}
        )
        self.calls = []

    def transport(self, guard=None, source=SOURCE):
        def admitted(sent, uri):
            self.assertIs(sent, self.sent)
            self.assertEqual(uri, source)
            self.calls.append("admitted")

        return http.OAuthMetadataHttpTransport(
            request=self.sent,
            source_uri=source,
            resolver=http.OAuthPublicDnsResolver(),
            require_authorized_dispatch=admitted if guard is None else guard,
        )

    def test_exact_get_has_no_ambient_credentials_proxy_cookie_or_retry(self):
        transport, connection = self.transport(), FakeTlsSocket(response())
        with (
            patch.object(http.socket, "getaddrinfo", side_effect=public_dns) as dns,
            patch.object(transport, "_open_connection", return_value=connection) as opened,
            patch.dict(
                "os.environ",
                {"HTTPS_PROXY": "http://127.0.0.1:9999", "HTTP_PROXY": "http://127.0.0.1:9999"},
            ),
        ):
            self.assertEqual(transport.get_once(), (200, b"{}"))
            self.assertEqual(dns.call_count, 3)
            self.assertEqual(opened.call_args.args[0].addresses, ("8.8.8.8",))
            with self.assertRaisesRegex(
                http.OAuthMetadataTransportUnavailable, "^oauth_metadata_transport_unavailable$"
            ):
                transport.get_once()
            self.assertEqual(opened.call_count, 1)
        self.assertEqual(
            connection.sent,
            [
                b"GET /.well-known/oauth-protected-resource/mcp HTTP/1.1\r\nHost: mcp.example\r\n"
                b"Accept: application/json\r\nAccept-Encoding: identity\r\nConnection: close\r\n\r\n",
            ],
        )
        self.assertTrue(connection.closed)
        self.assertTrue(all(0 < value <= 10 for value in connection.timeouts))
        # Three DNS lookups, connect, request send and result release each have
        # a currentness gate. The final lookup owns the post-response gate.
        self.assertEqual(self.calls, ["admitted"] * 6)

    def test_revocation_before_final_dns_or_result_release_returns_no_document(self):
        for revoked_after_dns in (2, 3):
            with self.subTest(revoked_after_dns=revoked_after_dns):
                connection, dns_calls = FakeTlsSocket(response()), []

                def dns(*args, dns_calls=dns_calls, **kwargs):
                    dns_calls.append(True)
                    return public_dns(*args, **kwargs)

                def guard(
                    *_,
                    connection=connection,
                    dns_calls=dns_calls,
                    revoked_after_dns=revoked_after_dns,
                ):
                    if (
                        connection.sent
                        and not connection.wire
                        and len(dns_calls) >= revoked_after_dns
                    ):
                        raise RuntimeError("Synthetic revoked dispatch.")

                transport = self.transport(guard=guard)
                with (
                    patch.object(http.socket, "getaddrinfo", side_effect=dns),
                    patch.object(transport, "_open_connection", return_value=connection),
                    self.assertRaises(http.OAuthMetadataTransportUnavailable),
                ):
                    transport.get_once()
                self.assertEqual(len(dns_calls), revoked_after_dns)
                self.assertEqual(len(connection.sent), 1)
                self.assertTrue(connection.closed)
                with self.assertRaises(http.OAuthMetadataTransportUnavailable):
                    transport.get_once()
                self.assertEqual(len(dns_calls), revoked_after_dns)

    def test_unacknowledged_or_wrong_dispatch_is_latched_before_any_dns(self):
        for result in (True, False, self.sent.digest):
            transport = self.transport(guard=lambda *_, result=result: result)
            with (
                patch.object(http.socket, "getaddrinfo") as dns,
                patch.object(http.socket, "socket") as connect,
            ):
                with self.assertRaises(http.OAuthMetadataTransportUnavailable):
                    transport.get_once()
                with self.assertRaises(http.OAuthMetadataTransportUnavailable):
                    transport.get_once()
                dns.assert_not_called()
                connect.assert_not_called()

    def test_endpoint_is_canonical_before_dispatch_and_transport_is_not_serializable(self):
        with patch.object(http.socket, "getaddrinfo") as dns:
            for source in (
                "http://mcp.example/path",
                "https://127.0.0.1/path",
                "https://MCP.example/path",
                SOURCE + "?authorization=forbidden",
                "https://mcp.example:443/path",
                "https://mcp.example/%2F",
                "https://mcp.example/%41",
            ):
                with (
                    self.subTest(source=source),
                    self.assertRaises(http.OAuthMetadataTransportUnavailable),
                ):
                    self.transport(source=source)
            dns.assert_not_called()
        with self.assertRaises(TypeError):
            pickle.dumps(self.transport())
        self.assertNotIn(SOURCE, repr(self.transport()))

    def test_drift_before_connect_or_after_response_releases_no_document(self):
        first = public_dns("mcp.example", 443)
        changed = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.1.1.1", 443))]
        for observations, expected_opens in (([first, changed], 0), ([first, first, changed], 1)):
            transport, connection = self.transport(), FakeTlsSocket(response())
            with (
                patch.object(http.socket, "getaddrinfo", side_effect=observations),
                patch.object(transport, "_open_connection", return_value=connection) as opened,
            ):
                with self.assertRaises(http.OAuthMetadataTransportUnavailable):
                    transport.get_once()
                self.assertEqual(opened.call_count, expected_opens)
                if expected_opens:
                    self.assertTrue(connection.closed)

    def test_whole_dns_set_rejects_private_mixed_malformed_and_excessive_answers(self):
        resolver = http.OAuthPublicDnsResolver()
        valid = public_dns("mcp.example", 443)
        bad = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", 443))
        for answers in (
            [],
            (),
            [True],
            valid + [bad],
            valid * 33,
            [(socket.AF_INET, True, 6, "", ("8.8.8.8", 443))],
            [(socket.AF_INET, socket.SOCK_STREAM, False, "", ("8.8.8.8", 443))],
            [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 80))],
            [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2606:4700:4700::1111", 443, 0, 1))],
        ):
            with (
                self.subTest(answers=len(answers)),
                patch.object(http.socket, "getaddrinfo", return_value=answers),
                self.assertRaises(http.OAuthMetadataTransportUnavailable),
            ):
                resolver.resolve("mcp.example", 443, remaining=lambda: 1.0)
        with patch.object(http.socket, "getaddrinfo", return_value=valid * 32):
            self.assertEqual(
                resolver.resolve("mcp.example", 443, remaining=lambda: 1.0), ("8.8.8.8",)
            )

    def test_timed_out_resolvers_keep_their_slots_until_the_native_call_finishes(self):
        resolver, release = http.OAuthPublicDnsResolver(), Event()
        finished, calls = [Event() for _ in range(4)], []

        def blocked(*args):
            index = len(calls)
            calls.append(args)
            try:
                release.wait(2)
                return public_dns(*args)
            finally:
                finished[index].set()

        try:
            with patch.object(http.socket, "getaddrinfo", side_effect=blocked):
                for _ in range(5):
                    with self.assertRaises(http.OAuthMetadataTransportUnavailable):
                        resolver.resolve("mcp.example", 443, remaining=lambda: 0.02)
                self.assertEqual(len(calls), 4)
        finally:
            release.set()
            for event in finished:
                self.assertTrue(event.wait(1))
        with patch.object(http.socket, "getaddrinfo", side_effect=public_dns):
            self.assertEqual(
                resolver.resolve("mcp.example", 443, remaining=lambda: 1), ("8.8.8.8",)
            )

    def test_wall_clock_rollback_cannot_extend_the_monotonic_cutoff(self):
        epoch = time.time_ns()
        with (
            patch.object(http.time, "time_ns", return_value=epoch) as wall,
            patch.object(http.time, "monotonic_ns", return_value=1_000_000_000) as mono,
        ):
            transport = self.transport()
            wall.return_value -= 20_000_000_000
            mono.return_value += 31_000_000_000
            with (
                patch.object(http.socket, "getaddrinfo") as dns,
                self.assertRaises(http.OAuthMetadataTransportUnavailable),
            ):
                transport.get_once()
            dns.assert_not_called()

    def test_known_absence_discards_error_body_and_redirect_is_never_followed(self):
        for status in (404, 301, 302, 307, 401, 429, 500):
            transport, connection = (
                self.transport(),
                FakeTlsSocket(response(b"private diagnostics", status=status)),
            )
            with (
                patch.object(http.socket, "getaddrinfo", side_effect=public_dns),
                patch.object(transport, "_open_connection", return_value=connection) as opened,
            ):
                if status == 404:
                    self.assertEqual(transport.get_once(), (404, b""))
                else:
                    with self.assertRaisesRegex(
                        http.OAuthMetadataTransportUnavailable,
                        "^oauth_metadata_transport_unavailable$",
                    ):
                        transport.get_once()
                self.assertEqual(opened.call_count, 1)
                self.assertTrue(connection.closed)

    def test_chunked_fixed_and_eof_delimited_bodies_preserve_exact_bytes(self):
        prefix = b"HTTP/1.1 200 OK\r\nContent-Type: application/json; charset=utf-8\r\n"
        for wire in (
            response(b"{}"),
            prefix + b"\r\n{}",
            prefix + b"Transfer-Encoding: chunked\r\n\r\n1\r\n{\r\n1\r\n}\r\n0\r\n\r\n",
        ):
            parsed = http._MetadataResponse(FakeTlsSocket(wire, chunk_size=1), lambda: 1)
            self.assertEqual(parsed.body(), b"{}")

    def test_oversize_duplicate_ambiguous_or_malformed_http_framing_is_rejected(self):
        self.assertEqual(
            (http.MAX_DOCUMENT, http.MAX_HEADERS, http.MAX_FRAMING), (131_072, 16_384, 16_384)
        )
        prefix = b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
        cases = (
            prefix + b"Content-Length: 1\r\nContent-Length: 1\r\n\r\nx",
            prefix + b"Content-Length: 1\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n",
            prefix + b"Content-Length: 131073\r\n\r\n",
            prefix + b"Content-Length: -1\r\n\r\n",
            prefix + b"Content-Length: 2\r\n\r\nx",
            prefix + b"Content-Length: 1\r\n\r\nxy",
            prefix + b"Content-Encoding: gzip\r\n\r\nx",
            prefix + b" Bad-Fold: value\r\n\r\nx",
            prefix + b"X-Header: " + b"x" * http.MAX_HEADERS + b"\r\n\r\n",
            prefix + b"Transfer-Encoding: chunked\r\n\r\n1;extension=x\r\nx\r\n0\r\n\r\n",
            prefix + b"Transfer-Encoding: chunked\r\n\r\n1\r\nx!\n0\r\n\r\n",
            prefix + b"Transfer-Encoding: chunked\r\n\r\n0\r\nX-Trailer: x\r\n\r\n",
            prefix + b"Transfer-Encoding: chunked\r\n\r\n20001\r\n",
            prefix + b"Transfer-Encoding: chunked\r\n\r\n" + b"1\r\nx\r\n" * 4000 + b"0\r\n\r\n",
            prefix + b"\r\n" + b"x" * (http.MAX_DOCUMENT + 1),
        )
        for index, wire in enumerate(cases):
            with (
                self.subTest(index=index),
                self.assertRaises(http.OAuthMetadataTransportUnavailable),
            ):
                http._MetadataResponse(FakeTlsSocket(wire), lambda: 1).body()
        body = b"x" * http.MAX_DOCUMENT
        self.assertEqual(
            http._MetadataResponse(FakeTlsSocket(response(body)), lambda: 1).body(), body
        )

    def test_unused_response_fields_are_validated_then_discarded(self):
        cookies = ((b"Set-Cookie", b"a=1; Secure"), (b"set-cookie", b"b=2; HttpOnly"))
        fields = cookies + (
            (b"Vary", b"Origin"),
            (b"vary", b"Accept-Encoding"),
            (b"X-Extension", b"one"),
            (b"X-Extension", b"two"),
            (b"WWW-Authenticate", b'Bearer realm="test"'),
            (b"www-authenticate", b'Basic realm="test"'),
        )
        parsed = http._MetadataResponse(FakeTlsSocket(response(fields=fields)), lambda: 1)
        self.assertEqual(parsed.body(), b"{}")
        self.assertEqual(
            parsed.headers,
            {
                "content-type": "application/json",
                "content-length": "2",
                "www-authenticate": 'Bearer realm="test", Basic realm="test"',
            },
        )
        for fields in (
            ((b"Vary", b"bad\x7f"),),
            ((b"Transfer-Encoding", b"chunked"), (b"transfer-encoding", b"chunked")),
            ((b"Content-Encoding", b"identity"), (b"content-encoding", b"identity")),
            ((b"Set-Cookie", b"a=\x7f"),),
            ((b"Set-Cookie", b"a=1"), (b"Content-Type", b"text/html")),
        ):
            with (
                self.subTest(fields=fields),
                self.assertRaises(http.OAuthMetadataTransportUnavailable),
            ):
                http._MetadataResponse(FakeTlsSocket(response(fields=fields)), lambda: 1).body()
