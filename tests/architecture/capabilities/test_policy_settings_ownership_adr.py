from __future__ import annotations

import unittest

from tests.support.architecture.adr_corpus import ADR_DIRECTORY, adr_status


class PolicySettingsOwnershipAdrTests(unittest.TestCase):
    def test_request_defaults_are_split_into_policy_and_explicit_construction(self):
        spine = (ADR_DIRECTORY / "README.md").read_text()
        self.assertIn("2026-09-21 ownership amendment", spine)
        for number in (123, 147, 149, 153, 159):
            text = next(ADR_DIRECTORY.rglob(f"ADR-{number}-*.md")).read_text()
            self.assertEqual(adr_status(text), "Accepted")
            self.assertIn("2026-09-21", text)
        text = " ".join(
            (ADR_DIRECTORY / "companions" / "2026-09-06-profile-bound-agent-tools-v1-contract.md")
            .read_text()
            .split()
        )
        for phrase in (
            "`scope_id=response_construction`, `key=selection.v1`",
            "canonical value and current projection must agree",
            "Missing or corrupt evidence is unavailable, never absence",
            "The Shell never retries a write automatically",
            "Order, repetitions, null, and an empty selected array remain distinct",
            "GET is read-only and performs no conversion",
            "compiled Engine manager are removed",
            "An omitted direct caller request never inherits this saved selection",
            "the generic Setting mutation API rejects it",
            "revision changes invalidate the Shell's unsubmitted draft review",
            "does not bind an explicit caller request or retained preparation",
            "later saved-selection change cannot replace or invalidate",
        ):
            self.assertIn(phrase, text)
        policy = " ".join(
            (
                ADR_DIRECTORY
                / "companions"
                / "2026-07-26-dynamic-sequential-agent-run-and-computer-delegation-contract.md"
            )
            .read_text()
            .split("#### Computer-delegation policy ceilings", 1)[1]
            .split("#### Ordinary conversation", 1)[0]
            .split()
        )
        for phrase in (
            "`computer.execute.policy.run_delegated.v1`",
            "`scope_type=capability_policy`",
            "`maximum_computer_allowance` and `maximum_delegation_lifetime_seconds`",
            "both positive exact integers",
            "removes their artificial 16/3600 upper bounds",
            "There is no artificial `maximum`",
            "this is an exact-encoding bound, not a substitute operational policy",
            "Overflow or insufficient presenter runway rejects before lifecycle creation",
            "No published ADR-117 plugin package bytes, schema identities, digests or fixed vectors",
            "Historical v1 accepted-event readback remains exactly 16/1800",
            "not Agent execution duration or strategy",
            "`policy_schema` read-only projection from the policy owner's field definition",
            "exact numeric representation is validated at every boundary",
            "The replacement body remains exactly `expected_revision` and `policy`",
            "Schema projection adds no stored fact, mutation authority or admission mechanism",
            "values are never silently clamped or rewritten",
            "same transaction as approval consumption and permanent allowance reservation",
            "Raising a ceiling does not enlarge a sealed request",
            "Cancellation, revocation, settlement and uncertain-outcome inspection remain available",
            "Existing valid destination settings win",
            "without a partial destination update or read-time repair",
            "the generic Setting mutation API rejects it",
            "not with the policy revision seen when it was prepared",
            "change-back is not itself revocation",
            "cannot revive a revoked, expired or terminalized request",
        ):
            self.assertIn(phrase, policy)

    def test_model_round_policy_preserves_plugin_strategy_and_package_capacities(self):
        spine = (ADR_DIRECTORY / "README.md").read_text()
        self.assertIn("2026-09-22 model-round policy amendment", spine)
        for number in (123, 147, 159):
            decision = next(ADR_DIRECTORY.rglob(f"ADR-{number}-*.md")).read_text()
            self.assertEqual(adr_status(decision), "Accepted")
            self.assertIn("model-round policy amendment", decision)
        companion = " ".join(
            (ADR_DIRECTORY / "companions" / "2026-09-06-profile-bound-agent-tools-v1-contract.md")
            .read_text()
            .split()
        )
        for phrase in (
            "`scope_type=capability_policy`, `scope_id=agent.run`, `key=execution.v1`",
            "`agent.run.policy.execution.v1`",
            "revision null and initial value 33",
            "This is an exact-encoding bound, not an operational ceiling",
            "minimum 1, no artificial maximum",
            "The generic Setting mutation API rejects this reserved coordinate",
            "included in the existing signed plan commitment",
            "canonical `Job.created` metadata field `agent_run_policy`",
            "No separate budget event, durable object or accepted-conversation event variant",
            "new live execution requires its captured field",
            "never repaired from mutable policy",
            "`min(captured maximum_model_rounds, current maximum_model_rounds)`",
            "Policy mutation and admission are serialized there",
            "Raising never expands the immutable captured budget",
            "already admitted results can settle even when current policy is reduced",
            "Plugin settings such as stopping preferences remain opaque to Core",
            "No concrete Engine key enters a Core policy or schema",
            "32 selected definitions and 32 tool proposals/invocations remain execution limits",
            "Complete settled exchange history is model-budgeted",
            "No host transcript truncation or new model package",
            "| Tool proposals / tool invocations per Run | 32 / 32 |",
            "| Result-release ordinals per Run | Captured model-round budget |",
        ):
            self.assertIn(phrase, companion)
        self.assertNotIn("| Tool proposals / tool invocations / model rounds per Run |", companion)
