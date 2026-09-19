from __future__ import annotations

import unittest

from tests.support.architecture.adr_corpus import (
    ADR_DIRECTORY,
    adr_declared_amendment_targets,
    adr_records,
    adr_status,
)


class AcceptedMemoryManagerAdrTests(unittest.TestCase):
    def test_adr_149_is_accepted_bounded_and_reciprocal(self) -> None:
        path = (
            ADR_DIRECTORY
            / "decisions/memory/ADR-149-provider-private-memory-inspection-and-logical-forget-boundary.md"
        )
        contents = path.read_text(encoding="utf-8")

        self.assertEqual(adr_status(contents), "Accepted")
        self.assertEqual(
            adr_declared_amendment_targets(contents),
            frozenset(("040", "121")),
        )
        normalized = " ".join(contents.split())
        for clause in (
            "memory.items.query.v1",
            "memory.item.forget.v1",
            "provider-private content-free tombstone",
            "not physical deletion or forensic erasure",
            "excluded from generic HTTP capability invocation",
            "Core neither queries private tables nor persists item text",
            "bundled-trusted",
            "does not admit executable frontend bytes from installed plugins",
            "Memory and Brave Search now provide the two concrete consumers",
            "`completed`, `not_applicable`, or `required` managed-profile reconciliation state",
            "no preset id or revision, provider selection, secret or ref",
            "compile-time registered `bundled-trusted` frontend modules",
            "Installing, activating, or loading a backend plugin cannot register a menu item",
            "does not admit a generic trusted-route client",
        ):
            self.assertIn(clause, normalized)

        records = {number: text for number, _, text in adr_records()}
        self.assertIn("Amended by ADR-149 on 2026-08-29", records["040"])
        self.assertIn("Amended by ADR-149 on 2026-08-29", records["121"])

    def test_register_reserves_the_next_identity(self) -> None:
        register = (ADR_DIRECTORY / "README.md").read_text(encoding="utf-8")
        legacy = (ADR_DIRECTORY / "LEGACY-MAP.md").read_text(encoding="utf-8")

        self.assertIn("ADR-040 -> ADR-149", register)
        self.assertIn("ADR-115 -> ADR-116 -> ADR-121", register)
        self.assertIn("                    -> ADR-149", register)
        self.assertIn(
            "Memory and Brave\nSearch as the two concrete consumers",
            register,
        )
        self.assertIn("The next eligible number is `168`", register)
        self.assertIn("The next eligible\nnumber is `168`", legacy)


if __name__ == "__main__":
    unittest.main()
