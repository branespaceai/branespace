from __future__ import annotations

import unittest

from tests.support.architecture.adr_corpus import (
    ADR_DIRECTORY,
    adr_declared_amendment_targets,
    adr_records,
    adr_status,
    legacy_records,
)
from tools.repository.repository_paths import REPOSITORY_ROOT


class AcceptedStableComputerSelectionAdrTests(unittest.TestCase):
    def test_onboarding_host_selection_preserves_exact_computer_authority(self) -> None:
        records = {number: text for number, _, text in adr_records()}
        foundation = records["146"]
        normalized = " ".join(foundation.split())
        self.assertEqual(adr_status(foundation), "Accepted")
        self.assertEqual(adr_declared_amendment_targets(foundation), {"133", "135"})
        self.assertLessEqual(len(foundation.splitlines()), 400)
        for platform, plugin in (
            ("darwin", "local_macos"),
            ("win32", "local_windows"),
            ("linux", "local_linux"),
        ):
            self.assertIn(
                f"| `{platform}` | `ai.branespace.provider.computer.{plugin}` |",
                foundation,
            )
        for clause in (
            "provider id is its plugin identity plus `.current_user`",
            "only from its own host OS",
            "there is no macOS or other-provider fallback",
            "readiness, Apply, runtime pre-import include sets, and managed reconciliation",
            "cannot be newly imported, activated, or mounted by this onboarding path",
            "does not substitute another provider into a saved stable selection or custom Profile",
            "Historical family-v4 macOS lineage retains its original exact provider tuple",
            "Selection alone does not prove a source exists",
            "Installation, activation, mounting, settings, and preset selection grant no",
        ):
            self.assertIn(clause, normalized)
        self.assertIn("Amended by ADR-146 on 2026-09-30", records["133"])
        register = (ADR_DIRECTORY / "README.md").read_text(encoding="utf-8")
        self.assertIn("ADR-146's 2026-09-30 amendment", register)
        self.assertIn("Historical macOS lineage and saved exact selections", register)
        self.assertIn("Gemini and Anthropic", records["133"])
        self.assertIn("registration-only", records["133"])
        for clause in (
            "Ordinary text-contract Agent profiles",
            "neither adds function-tool compatibility nor bypasses native protocol state",
            "No finite model-name list is introduced",
        ):
            self.assertIn(clause, normalized)

    def test_adr_163_is_accepted_bounded_and_reciprocal(self) -> None:
        path = (
            ADR_DIRECTORY
            / "decisions/computer/ADR-163-restart-stable-computer-selection-for-durable-agent-profiles-boundary.md"
        )
        contents = path.read_text(encoding="utf-8")
        normalized = " ".join(contents.split())

        self.assertEqual(adr_status(contents), "Accepted")
        self.assertEqual(
            adr_declared_amendment_targets(contents),
            frozenset(("122", "123", "135", "146", "148")),
        )
        self.assertLessEqual(len(contents.splitlines()), 300)
        for clause in (
            "computer.resource.selection_id.v1",
            "sha256:823fde4df081e008e64793cea982cf7541103a7c529bf7f0d49a6fef5f02cd5d",
            "provider_plugin_id provider_id provider_resource_id",
            "agent.run.sequential.composition_options.v2",
            "Options v1 remains an exact historical identity outside current registration",
            "agent.run.composition_preset.sequential_trusted_host.v5",
            "Every mount still creates a fresh `resource_reference`",
            "require exactly one eligible, ready match",
            "cannot be created, chosen for a new submission",
            "including the standalone CLI, cannot create or complete-replace",
            "not referenced by a nonterminal durable conversation turn",
            "canonical host-authored ADR-146 managed-default resource lineage",
            "fully revalidated canonical `kernel.job.created` sequential Job binding(s)",
            "neither requires nor confers managed ownership on another profile",
            "record its creation state as `queued`",
            "mirrored Job row must match immutable id, type, and canonical payload",
            "current state may differ only when its full durable lifecycle and current state validate",
            "Neither alone suffices",
            "no singleton can supply a missing historical resource identity",
            "Direct computer-resource listing, preparation, approval, and execution APIs never accept",
            "The family migration itself preserves the display name",
            "`Standard agent — {same model}` to `Agent — {same model}`",
            "an exact no-op returns without mutation",
            "Every mutating v5 complete replacement",
            "managed name/tool reconciliation or a trusted user edit",
            "same transaction prove no nonterminal durable turn retains its exact current revision",
            "any such turn blocks mutation",
            "one additional event during first upgrade",
            "All v5 profiles have the same persistence",
            "do not present “standard profile” and “custom profile” as different lifecycle classes",
            "The saved selection grants no computer effect",
        ):
            self.assertIn(clause, normalized)

        records = {number: text for number, _, text in adr_records()}
        for target in ("122", "123", "135", "146", "148"):
            self.assertIn("Amended by ADR-163 on 2026-09-05", records[target])
        self.assertIn(
            "`Standard agent — {same model}` to\n`Agent — {same model}`",
            records["146"],
        )

    def test_register_legacy_map_and_security_are_current(self) -> None:
        register = (ADR_DIRECTORY / "README.md").read_text(encoding="utf-8")
        legacy = (ADR_DIRECTORY / "LEGACY-MAP.md").read_text(encoding="utf-8")
        security = (REPOSITORY_ROOT / ".github" / "SECURITY.md").read_text(encoding="utf-8")
        security_normalized = " ".join(security.split())

        self.assertIn("ADR-147 -> ADR-163", register)
        self.assertIn("ADR-148 -> ADR-163", register)
        reserved = {int(number) for number, _, _ in adr_records()}
        reserved.update(int(number) for number, _, _, _ in legacy_records())
        next_clause = f"The next eligible number is `{max(reserved) + 1}`"
        self.assertIn(next_clause, " ".join(register.split()))
        self.assertIn(next_clause, " ".join(legacy.split()))
        self.assertIn(
            "`agent.run.composition_preset.sequential_trusted_host.v4` | "
            "Reserved legacy preset family",
            legacy,
        )
        self.assertIn("`computer_selection_id`", security)
        self.assertIn("Direct computer APIs never accept", security)
        self.assertIn("Ordinary v5 restart resolution", security)
        self.assertIn("every mutating family-v5 replacement", security_normalized)
        self.assertIn("This fence applies equally to every Profile", security_normalized)


if __name__ == "__main__":
    unittest.main()
