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

    def test_client_ca_selection_is_explicit_and_connection_override_keeps_precedence(self):
        self.prepared()
        self.assertEqual(tls.client_ca_file(), str(self.root / tls.CA_BUNDLE))
        self.assertEqual(tls.client_ca_file("connection-ca.pem"), "connection-ca.pem")
        (self.root / tls.CA_BUNDLE).unlink()
        with self.assertRaisesRegex(ValueError, "TLS trust is unavailable"):
            tls.client_ca_file()

    def test_missing_bundle_never_selects_host_defaults_but_diagnostics_can_start(self):
        self.prepared()
        (self.root / tls.CA_BUNDLE).unlink()
        tls.configure_bundled_tls()
        self.assertEqual(os.environ["SSL_CERT_FILE"], str(self.root / tls.CA_BUNDLE))
        with self.assertRaisesRegex(ValueError, "TLS trust is unavailable"):
            _core_environment()
