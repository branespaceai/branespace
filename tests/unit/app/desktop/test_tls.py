import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.desktop import tls
from branespace.app.runtime.web_shell.processes import _core_environment


class BundledTlsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "runtime"
        self.root.mkdir()
        self.enterContext(patch.object(tls.sys, "base_prefix", str(self.root)))
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "SSL_CERT_FILE": "/unwanted/ambient-ca",
                    "SSL_CERT_DIR": "/unwanted/ambient-dir",
                    "SSLKEYLOGFILE": str(self.root / "unwanted-keys"),
                },
            )
        )

    def prepared(self):
        (self.root / "desktop-runtime.json").write_text('{"release_qualified":false}\n')
        (self.root / tls.CA_BUNDLE).write_bytes(b"fixture public roots")
        (self.root / tls.CA_DIRECTORY).mkdir()

    def test_ordinary_interpreters_retain_their_defaults(self):
        before = dict(os.environ)
        self.assertEqual(tls.bundled_tls_environment(), {})
        tls.configure_bundled_tls()
        self.assertEqual(dict(os.environ), before)
        self.assertIsNone(tls.client_ca_file())

    def test_client_ca_selection_is_explicit_and_connection_override_keeps_precedence(self):
        self.prepared()
        self.assertEqual(tls.client_ca_file(), str(self.root / tls.CA_BUNDLE))
        self.assertEqual(tls.client_ca_file("connection-ca.pem"), "connection-ca.pem")
        (self.root / tls.CA_BUNDLE).unlink()
        with self.assertRaisesRegex(ValueError, "TLS trust is unavailable"):
            tls.client_ca_file()

    def test_prepared_process_and_children_select_only_runtime_relative_trust(self):
        self.prepared()
        expected = {
            "SSL_CERT_FILE": str(self.root / tls.CA_BUNDLE),
            "SSL_CERT_DIR": str(self.root / tls.CA_DIRECTORY),
        }
        self.assertEqual(tls.bundled_tls_environment(), expected)
        tls.configure_bundled_tls()
        self.assertNotIn("SSLKEYLOGFILE", os.environ)
        for name, value in expected.items():
            self.assertEqual(os.environ[name], value)
            self.assertEqual(_core_environment()[name], value)
        with patch.dict(os.environ, {"SSLKEYLOGFILE": "/unwanted/keys"}):
            self.assertNotIn("SSLKEYLOGFILE", _core_environment())

    def test_missing_bundle_never_selects_host_defaults_but_diagnostics_can_start(self):
        self.prepared()
        (self.root / tls.CA_BUNDLE).unlink()
        tls.configure_bundled_tls()
        self.assertEqual(os.environ["SSL_CERT_FILE"], str(self.root / tls.CA_BUNDLE))
        with self.assertRaisesRegex(ValueError, "TLS trust is unavailable"):
            _core_environment()

    def test_missing_inventory_does_not_turn_a_prepared_runtime_into_an_ordinary_one(self):
        self.prepared()
        (self.root / "desktop-runtime.json").unlink()
        with self.assertRaisesRegex(ValueError, "TLS trust is unavailable"):
            tls.bundled_tls_environment()

    def test_missing_app_trust_is_not_host_python_trust(self):
        (self.root.parent / "desktop.json").write_text("{}")
        self.addCleanup((self.root.parent / "desktop.json").unlink)
        with self.assertRaisesRegex(ValueError, "TLS trust is unavailable"):
            tls.bundled_tls_environment()

    def test_links_empty_roots_and_supplemental_directory_content_are_rejected(self):
        self.prepared()
        bundle = self.root / tls.CA_BUNDLE
        bundle.write_bytes(b"")
        with self.assertRaises(ValueError):
            tls.bundled_tls_environment()
        bundle.unlink()
        bundle.symlink_to(self.root / "desktop-runtime.json")
        with self.assertRaises(ValueError):
            tls.bundled_tls_environment()
        bundle.unlink()
        bundle.write_bytes(b"fixture roots")
        (self.root / tls.CA_DIRECTORY / "unexpected.pem").write_bytes(b"ambient roots")
        with self.assertRaises(ValueError):
            tls.bundled_tls_environment()
