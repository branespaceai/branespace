from __future__ import annotations

import socket
import time
import unittest
from threading import Event
from unittest.mock import patch

from branespace.app.services.governance.connections.network.policy import (
    CatalogNetworkPolicy,
    RemoteNetworkPolicyUnavailable,
    _exact_endpoint,
)
from branespace.kernel.domain.tools.agent.declarations.facets import (
    AgentToolRemoteEndpointProjection,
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

    def test_root_resource_keeps_exact_url_identity_through_network_pin(self):
        policy = CatalogNetworkPolicy()
        root = AgentToolRemoteEndpointProjection(
            dict(projection().payload) | {"endpoint": "https://mcp.example"}
        )
        slash = AgentToolRemoteEndpointProjection(
            dict(projection().payload) | {"endpoint": "https://mcp.example/"}
        )
        deadline = time.monotonic_ns() + 60_000_000_000
        with patch("socket.getaddrinfo", side_effect=public_dns):
            pin = policy.prepare(root, deadline_ns=deadline)
            policy.require_current(pin, deadline_ns=deadline)
            slash_pin = policy.prepare(slash, deadline_ns=deadline)
        self.assertIs(pin.projection, root)
        self.assertEqual(pin.projection.payload["endpoint"], "https://mcp.example")
        self.assertEqual((pin.host, pin.port, pin.addresses), ("mcp.example", 443, ("8.8.8.8",)))
        self.assertEqual(
            (pin.host, pin.port, pin.addresses),
            (
                slash_pin.host,
                slash_pin.port,
                slash_pin.addresses,
            ),
        )
        self.assertNotEqual(pin, slash_pin)
        self.assertNotEqual(root.digest, slash.digest)

    def test_full_public_address_set_is_pinned_and_order_does_not_matter(self):
        policy = CatalogNetworkPolicy()
        answers = public_dns("mcp.example", 443) + [
            (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2606:4700:4700::1111", 443, 0, 0)),
        ]
        deadline = time.monotonic_ns() + 60_000_000_000
        with patch("socket.getaddrinfo", return_value=answers) as resolver:
            pin = policy.prepare(projection(), deadline_ns=deadline)
            self.assertEqual(pin.addresses, ("2606:4700:4700::1111", "8.8.8.8"))
            resolver.return_value = list(reversed(answers)) + answers
            policy.require_current(pin, deadline_ns=deadline)
            resolver.return_value = answers[:1]
            with self.assertRaises(RemoteNetworkPolicyUnavailable):
                policy.require_current(pin, deadline_ns=deadline)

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

    def test_invalid_endpoint_or_cutoff_performs_no_dns(self):
        policy = CatalogNetworkPolicy()
        noncanonical = AgentToolRemoteEndpointProjection(
            dict(projection().payload)
            | {
                "endpoint": "https://mcp.example:443/endpoint",
            }
        )
        with patch(
            "socket.getaddrinfo", side_effect=AssertionError("DNS was not admitted")
        ) as resolver:
            for deadline in (True, 1.5, None, 0, time.monotonic_ns() + 61_000_000_000):
                with (
                    self.subTest(deadline=deadline),
                    self.assertRaises(RemoteNetworkPolicyUnavailable),
                ):
                    policy.prepare(projection(), deadline_ns=deadline)
            with self.assertRaises(RemoteNetworkPolicyUnavailable):
                policy.prepare(noncanonical, deadline_ns=time.monotonic_ns() + 60_000_000_000)
            resolver.assert_not_called()

    def test_timed_out_os_resolver_retains_its_slot_without_replacement_or_queue(self):
        policy, release = CatalogNetworkPolicy(), Event()
        completed = [Event() for _ in range(4)]
        calls = []

        def blocked(*args):
            index = len(calls)
            calls.append(args)
            try:
                release.wait(2)
                return public_dns(*args)
            finally:
                completed[index].set()

        try:
            with patch("socket.getaddrinfo", blocked):
                for _ in range(5):
                    with self.assertRaises(RemoteNetworkPolicyUnavailable):
                        policy.prepare(projection(), deadline_ns=time.monotonic_ns() + 40_000_000)
                self.assertEqual(len(calls), 4)
        finally:
            release.set()
            for event in completed:
                self.assertTrue(event.wait(1))
        with patch("socket.getaddrinfo", public_dns):
            self.assertEqual(
                policy.prepare(
                    projection(), deadline_ns=time.monotonic_ns() + 1_000_000_000
                ).addresses,
                ("8.8.8.8",),
            )
