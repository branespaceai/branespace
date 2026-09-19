from __future__ import annotations

import unittest

from tests.support.architecture.adr_corpus import ADR_DIRECTORY, adr_status


class AcceptedDefaultCredentialManagerAdrTests(unittest.TestCase):
    def test_adr_074_ref_free_default_credential_ceremony_is_closed(self) -> None:
        path = (
            ADR_DIRECTORY
            / "decisions/governance/ADR-074-connection-settings-and-secret-vault-boundary.md"
        )
        contents = path.read_text(encoding="utf-8")
        normalized = " ".join(contents.split())

        self.assertEqual(adr_status(contents), "Accepted")
        for clause in (
            "exact, ref-free default-credential",
            "returns only those two public contract identities plus a `configured` boolean",
            "the connection type's sole required secret",
            "empty settings object satisfies the exact activated settings schema",
            "Read-only `env` and `dotenv` refs fail closed",
            "does not repeat the effect and is reported as an uncertain outcome",
            "managed_profile_reconciliation=completed",
            "`required` leaves the credential command completed and `configured=true`",
            "does not authorize automatic credential retry",
            "not a generic connection editor",
            "separately approved operation-scoped runtime boundary",
        ):
            self.assertIn(clause, normalized)

    def test_register_and_security_policy_record_the_same_closed_boundary(self) -> None:
        register = (ADR_DIRECTORY / "README.md").read_text(encoding="utf-8")
        security = (ADR_DIRECTORY.parent.parent / ".github" / "SECURITY.md").read_text(
            encoding="utf-8"
        )
        normalized_register = " ".join(register.split())
        normalized_security = " ".join(security.split())

        for clause in (
            "ADR-074's 2026-08-29 in-place amendment",
            "exact ref-free default-credential manager ceremony",
            "It creates no secret-value read, ref enumeration, generic connection editor",
            "sanitized `completed`, `not_applicable`, or `required` state",
            "never changes the proven credential outcome",
        ):
            self.assertIn(clause, normalized_register)
        for clause in (
            "inspect only whether one exact declared required credential is configured",
            "receives no connection id, secret ref, vault, stored value, generic transport",
            "Follow-up failure leaves the credential proven configured",
            "does not authorize an automatic credential retry or caller/plugin profile mutation",
            "installing a plugin does not add frontend bytes to that same-realm trust class or grant Shell authority",
        ):
            self.assertIn(clause, normalized_security)


if __name__ == "__main__":
    unittest.main()
