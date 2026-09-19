from __future__ import annotations

import unittest

from tests.support.architecture.adr_corpus import (
    ADR_DIRECTORY,
    adr_declared_amendment_targets,
    adr_status,
    markdown_section,
)


class AcceptedProviderFailureAdrTests(unittest.TestCase):
    def test_accepted_provider_failure_boundary_is_closed_and_reciprocal(self) -> None:
        path = (
            ADR_DIRECTORY
            / "decisions/extensions/ADR-139-closed-provider-failure-signal-and-diagnostic-projection-boundary.md"
        )
        adr = path.read_text(encoding="utf-8")
        normalized_adr = " ".join(adr.split())

        self.assertEqual(adr_status(adr), "Accepted")
        self.assertEqual(
            adr_declared_amendment_targets(adr),
            {"004", "034", "079", "081", "134"},
        )
        self.assertNotIn("Normative companion:", markdown_section(adr, "Status"))

        required_identities = (
            "capability.provider_failure.v1",
            "branespace.plugin_api.runtime.provider_failure_v1",
            "CapabilityProviderFailure",
            "CapabilityProviderFailureCode",
            "authentication_failed",
            "access_denied",
            "request_rejected",
            "resource_unavailable",
            "rate_or_quota_limited",
            "provider_unavailable",
            "timeout",
            "transport_failed",
            "provider_failed",
            "provider_failure_code",
        )
        for identity in required_identities:
            self.assertIn(identity, adr)

        for required_rule in (
            "alternate provider handler outcome",
            "not a success response, exception",
            "exceptions remain governed by ADR-118",
            "No code grants permission, changes routing, disables a provider",
            "performs no automatic retry or provider substitution",
            "Use a privileged typed exception.",
            "Rejected because an exact immutable failure value preserves ADR-118",
        ):
            self.assertIn(required_rule, normalized_adr)

        reciprocal_checks = {
            "decisions/substrate/ADR-004-plugin-communication-is-kernel-mediated.md": (
                "branespace.plugin_api.runtime.provider_failure_v1",
            ),
            "decisions/governance/ADR-034-first-local-capability-provider-invocation.md": (
                "capability.provider_failure.v1",
            ),
            "decisions/governance/ADR-079-provider-model-scoped-invocation-authority-boundary.md": (
                "provider_failure_code",
            ),
            "decisions/models/ADR-081-official-model-provider-runtime-boundary.md": (
                "CapabilityProviderFailure",
            ),
            "ADR-134-durable-agent-session-and-conversation-turn-boundary.md": (
                "provider_failure_code",
            ),
        }
        for filename, clauses in reciprocal_checks.items():
            reciprocal = (ADR_DIRECTORY / filename).read_text(encoding="utf-8")
            self.assertIn("Amended by ADR-139 on 2026-08-24", reciprocal)
            for clause in clauses:
                self.assertIn(clause, reciprocal, filename)


if __name__ == "__main__":
    unittest.main()
