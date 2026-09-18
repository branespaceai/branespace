from __future__ import annotations

import unittest
from unittest.mock import Mock, patch

from branespace.app.runtime.inspection.environment import tls_trust_store_status


class RuntimeEnvironmentTests(unittest.TestCase):
    @patch("branespace.app.runtime.inspection.environment.ssl.create_default_context")
    def test_tls_trust_store_status_is_available_with_ca_certificates(
        self, create_default_context: Mock
    ) -> None:
        create_default_context.return_value.cert_store_stats.return_value = {"x509_ca": 1}

        self.assertEqual(tls_trust_store_status(), "available")

    @patch("branespace.app.runtime.inspection.environment.ssl.create_default_context")
    def test_tls_trust_store_status_is_unavailable_without_ca_certificates(
        self, create_default_context: Mock
    ) -> None:
        create_default_context.return_value.cert_store_stats.return_value = {"x509_ca": 0}

        self.assertEqual(tls_trust_store_status(), "unavailable")

    @patch("branespace.app.runtime.inspection.environment.ssl.create_default_context")
    def test_tls_trust_store_status_is_unavailable_when_loading_fails(
        self, create_default_context: Mock
    ) -> None:
        create_default_context.side_effect = OSError("certificate store unavailable")

        self.assertEqual(tls_trust_store_status(), "unavailable")


if __name__ == "__main__":
    unittest.main()
