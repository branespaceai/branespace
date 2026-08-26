from __future__ import annotations

import importlib
import unittest
from dataclasses import FrozenInstanceError

from branespace.plugin_api.runtime.provider_failure_v1 import (
    CapabilityProviderFailure,
    CapabilityProviderFailureCode,
)


class CapabilityProviderFailureTests(unittest.TestCase):
    def test_public_facade_exports_only_canonical_types(self) -> None:
        facade = importlib.import_module("branespace.plugin_api.runtime.provider_failure_v1")
        owner = importlib.import_module("branespace.kernel.domain.capabilities.provider_failures")

        self.assertEqual(
            facade.__all__,
            ("CapabilityProviderFailure", "CapabilityProviderFailureCode"),
        )
        self.assertIs(facade.CapabilityProviderFailure, owner.CapabilityProviderFailure)
        self.assertIs(
            facade.CapabilityProviderFailureCode,
            owner.CapabilityProviderFailureCode,
        )

    def test_public_code_set_is_exact_and_closed(self) -> None:
        self.assertEqual(
            tuple(code.value for code in CapabilityProviderFailureCode),
            (
                "authentication_failed",
                "access_denied",
                "request_rejected",
                "resource_unavailable",
                "rate_or_quota_limited",
                "provider_unavailable",
                "timeout",
                "transport_failed",
                "provider_failed",
            ),
        )

    def test_failure_is_frozen_exactly_typed_and_opaque(self) -> None:
        failure = CapabilityProviderFailure(CapabilityProviderFailureCode.TIMEOUT)

        self.assertIs(failure.code, CapabilityProviderFailureCode.TIMEOUT)
        self.assertEqual(repr(failure), "<CapabilityProviderFailure>")
        self.assertNotIn("timeout", repr(failure))
        with self.assertRaises(FrozenInstanceError):
            failure.code = CapabilityProviderFailureCode.PROVIDER_FAILED
        with self.assertRaises(TypeError):
            CapabilityProviderFailure("timeout")


if __name__ == "__main__":
    unittest.main()
