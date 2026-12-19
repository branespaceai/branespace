from __future__ import annotations

import unittest

from tests.unit.release.web_shell_distribution.web_shell_fixtures import qualified_build_receipt
from tools.web_shell.artifact.web_shell_build_receipt import (
    QualifiedBuildReceiptError,
    canonical_json_bytes,
    validate_qualified_build_receipt_bytes,
)

_DIGEST = "sha256:" + "1" * 64


class QualifiedWebShellBuildReceiptTests(unittest.TestCase):
    def test_closed_canonical_receipt_accepts_the_frozen_profile(self) -> None:
        value = qualified_build_receipt()
        raw = canonical_json_bytes(value)

        self.assertEqual(validate_qualified_build_receipt_bytes(raw), value)
        self.assertTrue(raw.endswith(b"\n"))

    def test_command_cache_scope_and_canonical_bytes_are_fail_closed(self) -> None:
        cases: tuple[tuple[str, object], ...] = (
            (
                "command",
                lambda value: value["commands"][-1]["argv"].append("--ambient-option"),
            ),
            (
                "scope",
                lambda value: value["offline_cache"]["records"][0].__setitem__("scope", "ambient"),
            ),
            (
                "inventory",
                lambda value: value["offline_cache"].__setitem__("inventory_sha256", _DIGEST),
            ),
            ("unknown", lambda value: value.__setitem__("ambient", True)),
        )
        for label, mutate in cases:
            with self.subTest(label=label):
                value = qualified_build_receipt()
                mutate(value)
                with self.assertRaises(QualifiedBuildReceiptError):
                    validate_qualified_build_receipt_bytes(canonical_json_bytes(value))

        with self.assertRaisesRegex(QualifiedBuildReceiptError, "canonical JSON"):
            validate_qualified_build_receipt_bytes(
                canonical_json_bytes(qualified_build_receipt()).rstrip()
            )


if __name__ == "__main__":
    unittest.main()
