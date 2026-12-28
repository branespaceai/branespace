from __future__ import annotations

import socket
import time
import unittest
from unittest.mock import patch

from branespace.app.services.governance.connections.network.policy import (
    CatalogNetworkPolicy,
    RemoteNetworkPolicyUnavailable,
    _exact_endpoint,
)
from tests.support.extensions.mcp_gateway import projection, public_dns


class RemoteNetworkPolicyTests(unittest.TestCase):
    def test_canonical_endpoint_is_required_without_rewriting_granted_bytes(self):
        for endpoint, expected in (
            ("https://mcp.example", ("mcp.example", 443)),
            ("https://mcp.example/endpoint", ("mcp.example", 443)),
            ("https://mcp.example:8443/a/%E2%82%AC", ("mcp.example", 8443)),
            ("https://xn--bcher-kva.example/a:b/%3A/", ("xn--bcher-kva.example", 443)),
        ):
            with self.subTest(endpoint=endpoint):
                self.assertEqual(_exact_endpoint(endpoint), expected)
        for endpoint in (
            "http://mcp.example/a",
            "HTTPS://mcp.example/a",
            "https://MCP.example/a",
            "https://mcp.example:443/a",
            "https://mcp.example:0443/a",
            "https://mcp.example:0/a",
            "https://mcp.example:65536/a",
            "https://mcp.example./a",
            "https://mcp.example/a?x=y",
            "https://mcp.example/a#x",
            "https://user@mcp.example/a",
            "https://8.8.8.8/a",
            "https://134744072/a",
            "https://0x08080808/a",
            "https://[2606:4700:4700::1111]/a",
            "https://-mcp.example/a",
            "https://mcp..example/a",
            "https://mcp.example/a//b",
            "https://mcp.example/../a",
            "https://mcp.example/%2E/a",
            "https://mcp.example/%41",
            "https://mcp.example/%e2%82%ac",
            "https://mcp.example/%FF",
            "https://mcp.example/%2F",
            "https://mcp.example/%5C",
            "https://mcp.example/%25",
            "https://mcp.example/%0A",
            "https://mcp.example/%7F",
            "https://mcp.example/%",
            "https://mcp.example/é",
            "https://mcp.example/\na",
            "https://mcp.example/a\\b",
        ):
            with self.subTest(endpoint=endpoint), self.assertRaises(ValueError):
                _exact_endpoint(endpoint)

    def test_any_private_special_or_malformed_answer_rejects_the_whole_set(self):
        policy = CatalogNetworkPolicy()
        for address in (
            "127.0.0.1",
            "10.1.1.1",
            "100.64.0.1",
            "169.254.169.254",
            "172.16.0.1",
            "192.0.2.1",
            "192.168.1.1",
            "198.18.0.1",
            "168.63.129.16",
            "224.0.0.1",
            "::1",
            "::ffff:8.8.8.8",
            "2002:0808:0808::1",
            "2001:db8::1",
            "fe80::1",
            "2606:4700:4700::1111%1",
            "invalid",
        ):
            family = socket.AF_INET6 if ":" in address else socket.AF_INET
            sockaddr = (address, 443, 0, 0) if family == socket.AF_INET6 else (address, 443)
            answers = public_dns("mcp.example", 443) + [
                (family, socket.SOCK_STREAM, 6, "", sockaddr)
            ]
            with (
                self.subTest(address=address),
                patch("socket.getaddrinfo", return_value=answers),
                self.assertRaisesRegex(
                    RemoteNetworkPolicyUnavailable, "^remote_catalog_endpoint_unavailable$"
                ),
            ):
                policy.prepare(projection(), deadline_ns=time.monotonic_ns() + 60_000_000_000)
        for answers in ([], (), [True], public_dns("mcp.example", 443) * 65):
            with (
                self.subTest(answers=answers),
                patch("socket.getaddrinfo", return_value=answers),
                self.assertRaises(RemoteNetworkPolicyUnavailable),
            ):
                policy.prepare(projection(), deadline_ns=time.monotonic_ns() + 60_000_000_000)
