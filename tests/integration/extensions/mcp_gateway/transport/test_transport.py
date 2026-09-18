from __future__ import annotations

import json
import shutil
import socket
import socketserver
import ssl
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from threading import Event, Thread
from unittest.mock import patch

from tests.contract.tools.remote.test_mcp_contracts import request
from tests.support.extensions.mcp_gateway import (
    Context,
    fault_server,
    load_gateway,
    public_dns,
    reply,
)


class BytesSocket:
    def __init__(self, chunks):
        self.chunks = iter(chunks)
        self.timeouts = []

    def settimeout(self, value):
        self.timeouts.append(value)

    def recv(self, size):
        chunk = next(self.chunks, b"")
        assert len(chunk) <= size
        return chunk


class McpTransportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        _, cls.handlers = load_gateway(Path(cls.temp.name))
        cls.http = cls.handlers["mcp.tool.invoke"].__wrapped__.__globals__["http"]
        cls.wire = cls.handlers["mcp.tool.invoke"].__wrapped__.__globals__["wire"]

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_endpoint_and_all_dns_answers_fail_closed_before_dispatch(self):
        for endpoint in (
            "http://mcp.example/mcp",
            "https://mcp.example:0/mcp",
            "https://user@mcp.example/mcp",
            "https://mcp.example/mcp?",
            "https://mcp.example/mcp#",
            "https://mcp.example\\@elsewhere.invalid/mcp",
            " https://mcp.example/mcp",
            "https://127.0.0.1/mcp",
            "https://[::1]/mcp",
            "https://8.8.8.8/mcp",
            "https://134744072/mcp",
            "https://0x08080808/mcp",
            "https://[2606:4700:4700::1111]/mcp",
            "https://MCP.example/mcp",
            "https://mcp.example:443/mcp",
            "https://mcp.example:08443/mcp",
            "https://mcp.example/a//b",
            "https://mcp.example/../b",
            "https://mcp.example/%2E/b",
            "https://mcp.example/%41",
            "https://mcp.example/%e2%82%ac",
            "https://mcp.example/%FF",
            "https://mcp.example/%2F",
            "https://mcp.example/%25",
            "https://mcp.example/%0A",
            "https://mcp.example/%",
            "https://mcp.example/mcp\r\nInjected:x",
        ):
            with (
                self.subTest(endpoint=endpoint),
                patch.object(self.http.socket, "getaddrinfo") as dns,
            ):
                with self.assertRaises(self.http.TransportRejected):
                    self.http.prepare_endpoint(endpoint, self.http.Budget())
                dns.assert_not_called()
        blocked = (
            "0.0.0.0",
            "10.1.2.3",
            "100.100.100.200",
            "127.0.0.1",
            "169.254.169.254",
            "172.16.0.1",
            "192.0.0.9",
            "192.0.2.1",
            "192.168.1.1",
            "198.18.0.1",
            "198.51.100.1",
            "203.0.113.1",
            "224.0.0.1",
            "240.0.0.1",
            "168.63.129.16",
            "::",
            "::1",
            "::ffff:8.8.8.8",
            "64:ff9b::a00:1",
            "fc00::1",
            "fe80::1",
            "ff02::1",
            "2001:db8::1",
            "2002:0808:0808::1",
            "3fff::1",
            "2001:4860:4860::8888%lo0",
            None,
        )
        for address in blocked:
            with self.subTest(address=address), self.assertRaises(self.http.TransportRejected):
                self.http.public_address(address)
        self.assertEqual(self.http.public_address("8.8.8.8"), "8.8.8.8")
        self.assertEqual(self.http.public_address("2001:4860:4860::8888"), "2001:4860:4860::8888")
        mixed = public_dns("mcp.example", 443) + [
            (socket.AF_INET6, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("::1", 443, 0, 0))
        ]
        for answers in ([], mixed, [(999, socket.SOCK_STREAM, 0, "", ("8.8.8.8", 443))]):
            with (
                patch.object(self.http.socket, "getaddrinfo", return_value=answers),
                self.assertRaises(self.http.TransportRejected),
            ):
                self.http.prepare_endpoint("https://mcp.example/mcp", self.http.Budget())

    def test_root_resource_uses_slash_on_the_http_wire(self):
        with fault_server(self.http, lambda body, _: reply(body, {"content": []})) as seen:
            context = Context("none")
            context.endpoint_projection = type(context.endpoint_projection)(
                dict(context.endpoint_projection.payload) | {"endpoint": "https://mcp.example"}
            )
            self.handlers["mcp.tool.invoke"](request(), context)
            self.assertEqual(len(seen), 1)
            self.assertEqual(seen[0][0], "/")
            self.assertNotIn("Authorization", seen[0][1])

    def test_changed_dns_fails_before_marker_token_or_socket_and_never_falls_back(self):
        changed = [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("8.8.4.4", 443))]
        with (
            patch.object(
                self.http.socket, "getaddrinfo", side_effect=[public_dns("x", 443), changed]
            ),
            patch.object(self.http, "_open_connection") as connect,
        ):
            context = Context("static_bearer")
            result = self.handlers["mcp.tool.invoke"](request(), context)
            self.assertEqual(result["dispatch_evidence"], "proven_no_bytes_sent")
            self.assertEqual(context.calls, ["schema"])
            connect.assert_not_called()

    def test_http_framing_is_bounded_and_no_compression_or_ambiguous_length_is_accepted(self):
        cases = (
            b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 2\r\nContent-Length: 2\r\n\r\n{}",
            b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 2\r\n"
            b"Transfer-Encoding: chunked\r\n\r\n{}",
            b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Encoding: gzip\r\n\r\ncompressed",
            b"HTTP/1.1 200 OK\r\nX: " + b"x" * 16_384 + b"\r\n\r\n",
            b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 3\r\n\r\n{}",
            b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 2\r\n\r\n{}EXTRA",
        )
        for raw in cases:
            connection = BytesSocket(
                [raw[index : index + 1024] for index in range(0, len(raw), 1024)]
            )
            with self.assertRaises((self.http.TransportRejected, UnicodeError)):
                response = self.http.Response(connection, self.http.Budget())
                b"".join(response.body())
        raw = (
            b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nTransfer-Encoding: chunked\r\n\r\n"
            b"1\r\n{\r\n1\r\n}\r\n0\r\n\r\n"
        )
        response = self.http.Response(BytesSocket([raw]), self.http.Budget())
        self.assertEqual(b"".join(response.body()), b"{}")
        self.assertEqual(bytes(response.raw), raw)

    def test_stream_framing_survives_every_byte_boundary_and_discards_no_unterminated_result(self):
        final = {
            "jsonrpc": "2.0",
            "id": "call",
            "result": {"content": [{"type": "text", "text": "é🌍"}]},
        }
        frame = (
            b"\xef\xbb\xbf: comment\r\n\r\ndata: "
            + json.dumps(final, ensure_ascii=False).encode()
            + b"\r\n\r\n"
        )
        self.assertEqual(
            self.wire.read_response((bytes([byte]) for byte in frame), "text/event-stream", "call"),
            final["result"],
        )
        with self.assertRaises(self.wire.WireInvalid):
            self.wire.read_response([frame.rstrip(b"\r\n")], "text/event-stream", "call")
        with self.assertRaises(self.wire.WireInvalid):
            self.wire.read_response([b": comment\n" * 4097 + frame], "text/event-stream", "call")
        with self.assertRaises(self.wire.WireInvalid):
            self.wire.read_response([b"[1,2]"], "application/json", "call")
        for invalid in (
            b'{"a":1,"a":2}',
            rb'{"a":"\ud800"}',
            b'{"a":NaN}',
            b'{"a":-0}',
            b'{"a":9223372036854775808}',
            b"[" * 33 + b"]" * 33,
        ):
            with self.assertRaises(self.wire.WireInvalid):
                self.wire.parse_json(invalid)

    def test_names_are_encoded_without_header_injection_and_protocol_version_is_explicit(self):
        for name in ("echo", "écho", " padded ", "line\r\nInjected: yes", "=?base64?literal?="):
            request_id, body, headers = self.wire.request_message(
                "tools/call", {"name": name, "arguments": {}}
            )
            self.assertNotIn("\r", headers["Mcp-Name"])
            self.assertNotIn("\n", headers["Mcp-Name"])
            self.assertEqual(json.loads(body)["id"], request_id)
            self.assertEqual(json.loads(body)["params"]["name"], name)
            self.assertEqual(headers["MCP-Protocol-Version"], "2026-07-28")
            if name != "echo":
                self.assertTrue(headers["Mcp-Name"].startswith("=?base64?"))
        with self.assertRaises(self.wire.WireInvalid):
            self.wire.request_message("initialize", {})

    def test_budget_includes_headers_control_data_and_prior_pages_without_clock_extension(self):
        budget = self.http.Budget(limit=10)
        budget.consume(10)
        with self.assertRaises(self.http.TransportRejected):
            budget.consume(1)
        with (
            patch.object(self.http.time, "monotonic_ns", return_value=budget.deadline_ns + 1),
            self.assertRaises(self.http.TransportRejected),
        ):
            budget.remaining()
        for invalid in (0, -1, 61, float("inf"), True):
            with self.assertRaises(self.http.TransportRejected):
                self.http.Budget(seconds=invalid)

    def test_host_cutoff_is_an_exact_nonextending_integer_deadline(self):
        with patch.object(self.http.time, "monotonic_ns", return_value=1_000_000_000):
            budget = self.http.Budget()
            budget.tighten(2_000_000_000)
            self.assertEqual(budget.remaining(), 1)
            budget.tighten(3_000_000_000)
            self.assertEqual(budget.deadline_ns, 2_000_000_000)
            for invalid in (None, True, 2_000_000_000.0, 0, 1_000_000_000, 61_000_000_001, 2**63):
                with self.subTest(invalid=invalid), self.assertRaises(self.http.TransportRejected):
                    budget.tighten(invalid)
        with (
            patch.object(self.http.time, "monotonic_ns", return_value=2_000_000_001),
            self.assertRaises(self.http.TransportRejected),
        ):
            budget.remaining()

    def test_dns_timeout_returns_before_dispatch_and_inflight_http_timeout_is_uncertain(self):
        release, completed = Event(), Event()

        def slow_dns(*args):
            release.wait(timeout=1)
            completed.set()
            return public_dns("mcp.example", 443)

        try:
            with (
                patch.object(self.http.socket, "getaddrinfo", slow_dns),
                self.assertRaises(self.http.TransportRejected),
            ):
                self.http.prepare_endpoint(
                    "https://mcp.example/mcp", self.http.Budget(seconds=0.02)
                )
        finally:
            release.set()
            self.assertTrue(completed.wait(timeout=1))

        def delayed(body, _):
            time.sleep(0.25)
            return reply(body, {"content": [{"type": "text", "text": "too late"}]})

        budget_type = self.http.Budget
        with (
            fault_server(self.http, delayed) as seen,
            patch.object(self.http, "Budget", lambda: budget_type(seconds=0.1)),
        ):
            context = Context("static_bearer")
            before = time.monotonic()
            with self.assertRaisesRegex(RuntimeError, "^mcp_outcome_unknown$"):
                self.handlers["mcp.tool.invoke"](request(), context)
            self.assertLess(time.monotonic() - before, 0.2)
            self.assertEqual(len(seen), 1)
            self.assertEqual(context.calls, ["schema", "mark", "secret"])

    def test_numeric_connection_preserves_real_tls_hostname_verification(self):
        executable = shutil.which("openssl")
        if executable is None:
            self.skipTest("openssl is required only to create this disposable TLS fixture")
        folder = Path(self.temp.name)
        cert, key = folder / "tls-cert.pem", folder / "tls-key.pem"
        subprocess.run(
            [
                executable,
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-keyout",
                str(key),
                "-out",
                str(cert),
                "-days",
                "1",
                "-subj",
                "/CN=mcp.example",
                "-addext",
                "subjectAltName=DNS:mcp.example",
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10,
        )
        server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server_context.load_cert_chain(cert, key)

        class Handler(socketserver.BaseRequestHandler):
            def handle(self):
                if self.request.recv(1):
                    self.request.sendall(b"ok")

        server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        server.socket = server_context.wrap_socket(server.socket, server_side=True)
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        original_context = ssl.create_default_context
        contexts = []

        def trusted_fixture_context():
            value = original_context(cafile=str(cert))
            contexts.append(value)
            return value

        try:
            with (
                patch.object(self.http.ssl, "create_default_context", trusted_fixture_context),
                patch.object(
                    self.http.socket,
                    "getaddrinfo",
                    side_effect=AssertionError("numeric connect must not resolve"),
                ),
            ):
                # The private transport seam supplies only this test listener's
                # address. Production prepare_endpoint never admits loopback.
                endpoint = self.http.Endpoint(
                    "mcp.example", server.server_address[1], "/mcp", "mcp.example", ("127.0.0.1",)
                )
                connection = self.http._open_connection(endpoint, self.http.Budget(seconds=2))
                try:
                    connection.sendall(b"x")
                    self.assertEqual(connection.recv(2), b"ok")
                finally:
                    connection.close()
                wrong = self.http.Endpoint(
                    "wrong.example",
                    endpoint.port,
                    endpoint.path,
                    "wrong.example",
                    endpoint.addresses,
                )
                with self.assertRaises(self.http.TransportRejected):
                    self.http._open_connection(wrong, self.http.Budget(seconds=2))
                self.assertEqual(len(contexts), 2)
                self.assertTrue(
                    all(
                        item.check_hostname and item.verify_mode == ssl.CERT_REQUIRED
                        for item in contexts
                    )
                )
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=1)


if __name__ == "__main__":
    unittest.main()
