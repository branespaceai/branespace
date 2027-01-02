"""Windows Desktop Experience is an explicit addition to an x64 client profile."""

import json
import sys
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from branespace.app.runtime.inspection import application_updates as updates
from branespace.app.runtime.web_shell import runtime_support as support
from tests.unit.release.web_shell_distribution.web_shell_fixtures import windows_edge_profile


class WindowsServerTests(unittest.TestCase):
    def setUp(self):
        self.profile = windows_edge_profile()
        self.system = self.profile["operating_system"]
        self.system.update(
            kind="client",
            versions={"minimum": "10.0.22631", "maximum_exclusive": "11.0"},
            server_desktop_builds=[20348, 26100],
        )
        self.server = support.RuntimeHost(
            "windows", "10.0.20348", "AMD64", "CPython", "3.14.8", windows_kind="server_desktop"
        )

    def test_release_separates_client_range_from_exact_server_builds(self):
        for kind, allowed, refused in (
            ("client", ("10.0.22631", "10.0.26100"), ("10.0.20348", "10.0.22630", "11.0")),
            (
                "server_desktop",
                ("10.0.20348.6019", "10.0.26100"),
                (
                    "10.0.17763",
                    "10.0.20349",
                    "10.0.22631",
                    "10.0.26101",
                    "10.1.26100",
                    "11.0",
                ),
            ),
        ):
            for value in allowed + refused:
                host = replace(self.server, windows_kind=kind, os_version=value)
                with self.subTest(host=host):
                    if value in allowed:
                        support.require_supported_host(self.profile, host)
                    else:
                        with self.assertRaises(support.SupportProfileError):
                            support.require_supported_host(self.profile, host)

    def test_no_implicit_expansion_of_old_client_or_other_host_facts(self):
        for change in (
            dict(windows_kind="server"),
            dict(windows_kind=""),
            dict(windows_kind=None),
            dict(architecture="ARM64"),
            dict(python_version="3.14.9"),
            dict(operating_system="linux"),
        ):
            with self.subTest(change=change), self.assertRaises(support.SupportProfileError):
                support.require_supported_host(self.profile, replace(self.server, **change))
        del self.system["server_desktop_builds"]
        with self.assertRaises(support.SupportProfileError):
            support.require_supported_host(
                self.profile, replace(self.server, os_version="10.0.26100")
            )
        # A development Server-only release retains its original interval.
        legacy = windows_edge_profile()
        support.require_supported_host(legacy, replace(self.server, os_version="10.0.26100"))
        with self.assertRaises(support.SupportProfileError):
            support.require_supported_host(legacy, self.server)

    def test_declared_builds_are_closed_and_x64_only(self):
        for bad in (
            None,
            [],
            [20348],
            [26100, 20348],
            [20348, 26101],
            [20348.0, 26100],
            [20348, 26100, 26100],
            "20348,26100",
        ):
            self.system["server_desktop_builds"] = bad
            with self.subTest(builds=bad), self.assertRaises(support.SupportProfileError):
                support.validate_profile(self.profile)
        self.system["server_desktop_builds"] = [20348, 26100]
        with self.assertRaises(support.SupportProfileError):
            support.validate_profile({**self.profile, "architecture": "arm64"})
        self.system["kind"] = "server"
        with self.assertRaises(support.SupportProfileError):
            support.validate_profile(self.profile)

    def test_update_check_and_selection_use_the_same_server_only_feed(self):
        installed = updates.Distribution(
            "https://releases.example.test",
            "production",
            "stable",
            "windows",
            "x86_64",
            "direct",
            "0.1.0",
            19,
            "sha256:" + "a" * 64,
            "b" * 64,
        )
        offer = {
            "version": "0.1.0",
            "revision": 20,
            "support_profile": self.profile,
            "installation_owner": "direct",
            "package_version": None,
            "compatibility_sha256": "sha256:" + "c" * 64,
            "delivery": {
                "path": "/downloads/windows/production/0.1.0/x86_64/20/payload.json",
                "sha256": "sha256:" + "d" * 64,
                "bytes": 512,
            },
        }
        index = {
            "schema": "branespace.application_updates.v1",
            "channel": "production",
            "track": "stable",
            "platform": "windows",
            "architecture": "x86_64",
            "releases": [offer],
        }
        expected = installed.origin + "/downloads/updates/v1/stable/windows/server/x86_64.json"

        def fetch(distribution, host):
            self.assertEqual(distribution.index_url_for(host), expected)
            return (json.dumps(index) + "\n").encode()

        with (
            patch.object(updates, "read_distribution", return_value=installed),
            patch.object(support, "current_host", return_value=self.server) as host,
            patch.object(updates, "fetch_index", side_effect=fetch) as network,
        ):
            shown = updates.check(None)
            self.assertEqual(shown["status"], "available")
            proposal = shown["proposal_sha256"]
            selection = updates.select_update(None, expected_proposal=proposal)
            self.assertEqual(selection["candidate"], offer)
            del self.system["server_desktop_builds"]
            self.assertEqual(
                updates.select_update(None, expected_proposal=proposal)["status"], "failed"
            )
            for change in (dict(windows_kind=""), dict(os_version="10.0.20349")):
                host.return_value = replace(self.server, **change)
                self.assertEqual(updates.check(None)["status"], "unsupported")
            self.assertEqual(network.call_count, 3)

    def test_only_native_server_product_and_exact_desktop_installation_type(self):
        registry = MagicMock(KEY_WOW64_64KEY=256, KEY_QUERY_VALUE=1, REG_SZ=1)
        with (
            patch.dict(sys.modules, winreg=registry),
            patch.object(sys, "getwindowsversion", create=True) as observe,
        ):
            for product, expected in ((1, "client"), (2, ""), (0, "")):
                observe.return_value = SimpleNamespace(product_type=product)
                self.assertEqual(support._windows_kind(), expected)
            registry.OpenKey.assert_not_called()
            observe.return_value = SimpleNamespace(product_type=3)
            for value in (
                ("Server", 1),
                ("Server Core", 1),
                ("Nano Server", 1),
                ("server", 1),
                ("Server", 2),
                ("", 1),
            ):
                registry.QueryValueEx.return_value = value
                with self.subTest(value=value):
                    expected = "server_desktop" if value == ("Server", 1) else ""
                    self.assertEqual(support._windows_kind(), expected)
            registry.OpenKey.assert_called_with(
                registry.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion", 0, 257
            )
            registry.QueryValueEx.side_effect = PermissionError
            self.assertEqual(support._windows_kind(), "")
            registry.OpenKey.side_effect = FileNotFoundError
            self.assertEqual(support._windows_kind(), "")
