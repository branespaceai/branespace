"""Pre-execution routing preserves existing engine and authority ownership."""

from __future__ import annotations

import unittest

from tests.support.architecture.adr_corpus import (
    ADR_DIRECTORY,
    adr_declared_amendment_targets,
    adr_records,
    adr_status,
    markdown_section,
)


class AcceptedProfileRoutingAdrTests(unittest.TestCase):
    def setUp(self):
        self.records = {number: contents for number, _, contents in adr_records()}
        self.owner = self.records["171"]
        self.text = " ".join(self.owner.split())

    def test_one_new_decision_is_accepted_reciprocal_and_in_the_spine(self):
        self.assertEqual(adr_status(self.owner), "Accepted")
        self.assertEqual(
            adr_declared_amendment_targets(self.owner),
            {"034", "064", "095", "097", "127", "134", "135", "137"},
        )
        for number in ("034", "064", "095", "097", "127", "134", "135", "137"):
            self.assertIn("Amended by ADR-171", markdown_section(self.records[number], "Status"))
        self.assertLess(len(self.owner.splitlines()), 350)
        self.assertNotIn("Normative companion:", self.owner)
        for gate in (
            "Concrete pressure",
            "Durability",
            "Alternatives",
            "Novelty",
            "Stability",
            "Ownership",
        ):
            self.assertIn(f"**{gate}:**", markdown_section(self.owner, "Admission Gate"))
        spine = markdown_section(
            (ADR_DIRECTORY / "README.md").read_text(), "Current Decision Spine"
        )
        self.assertIn("ADR-097 -> ADR-127 -> ADR-134 -> ADR-135 -> ADR-171", spine)

    def test_router_proposes_a_closed_saved_profile_without_becoming_an_engine(self):
        for rule in (
            "high-risk capability `profile.route`, package `profile.route.v1`",
            "`ai.branespace.core.tools`",
            "event-first `profile.routing.preset.v1` family",
            "exact executable Profile family, id and revision",
            "Earlier sequential families and routing Profiles are not candidates",
            "returns neither an inference answer nor an Agent result",
            "Core never identifies a router by a concrete plugin id",
            "Conversations remain available with no routing plugin installed",
            "Generic CLI, HTTP and plugin invocation and generic payload tracing reject `profile.route`",
            "its inert stewardship manifest is not a runtime participant",
            "synthesize an activation or an unscoped grant",
            "retains the selected routing Profile after a decision",
            "ADR-115 and all existing execution contracts stay unchanged",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, self.text)

    def test_workspace_agent_destinations_reuse_ordinary_execution_custody(self):
        for rule in (
            "current workspace-v5 Agent Profiles",
            "`agent.run.composition_preset.sequential_trusted_host.v5`",
            "ordinary sequential conversation submission",
            "original trusted presenter and captured Run limits",
            "Eligibility does not migrate Profiles, insert candidates or grant permissions",
            "Function-tool destinations alone use their existing selected-tool catalog preflight",
            "all three admitted families",
        ):
            self.assertIn(rule, self.text)
        for number in ("134", "135"):
            self.assertIn("2026-10-15", markdown_section(self.records[number], "Status"))
        spine = markdown_section(
            (ADR_DIRECTORY / "README.md").read_text(), "Current Decision Spine"
        )
        self.assertIn("destination amendment admits current workspace-v5 Agents", spine)

    def test_initial_settings_are_bounded_and_never_runtime_substitution(self):
        for rule in (
            "Owner-approved in-place amendment on 2026-10-15",
            "exactly one required `model.infer` selector and no stored settings",
            "Saved user settings take precedence over plugin-authored schema defaults",
            "take precedence over the exact active Basic Inference global default",
            "invalid, incomplete or unavailable requires explicit configuration",
            "expected absent revision",
            "current at the serialized write boundary",
            "Unknown writes are read back, never blindly retried",
            "Setup invokes no inference and grants no permissions",
            "Profile inspection and message dispatch do not initialize settings",
            "There is no runtime substitution",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, self.text)
        for number in ("064", "097", "127"):
            self.assertIn("2026-10-15", markdown_section(self.records[number], "Status"))

    def test_classifier_is_optional_bounded_and_cannot_hide_failed_effects(self):
        for rule in (
            '`plugin_settings={"settings": captured_snapshot}`',
            "an immutable settings view, `classifier_available`",
            "`invoke_bound_classifier(instructions, /, *, "
            "layout=(history_handle, task_handle), max_output_tokens=None)`",
            "measures the complete native request",
            "ordinary text input to the exact `model.infer.structured.v1` contract",
            "At most one classifier attempt is admitted",
            "Zero attempts permits a deterministic routing implementation",
            "poisons the operation even if plugin code catches it",
            "No grant is inferred, copied or widened from a selected destination Profile",
            "Only a valid `uncertain` result may resolve to the explicit configured fallback",
            "unknown outcome never trigger fallback or rerouting",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, self.text)

    def test_classifier_generation_budget_is_optional_without_widening_the_callback(self):
        for rule in (
            "Owner-approved in-place amendment on 2026-10-01",
            "An omitted `max_output_tokens` or explicit `None` uses the compactor's exposed output reserve",
            "positive non-Boolean integer",
            "remains covered by the complete native budget",
            "Core introduces no replacement token default or retry on truncation",
            "`max_result_bytes=2,048` bound remain independent of the generation limit",
            "An invalid limit poisons the single callback attempt before model egress",
            "The callback accepts no model/provider override, result schema",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, self.text)
        spine = markdown_section(
            (ADR_DIRECTORY / "README.md").read_text(), "Current Decision Spine"
        )
        self.assertIn("model-aware router context", " ".join(spine.split()))

    def test_route_receipt_precedes_handoff_and_reuses_identity_without_reclassification(self):
        for rule in (
            "before any router or classifier dispatch",
            "reservation shares the conversation's nonterminal admission fence",
            "Reusing a key with changed input or configuration rejects",
            "selected decision is committed before target submission",
            "deterministic target-submission idempotency identity",
            "never classifies again",
            "its exact receipt wins",
            "It cannot choose a newer revision or another target",
            "restart never blindly replays classification or target execution",
            "destination alone creates its ordinary Job/Run/Move identities",
            "canonical current history bounds active routing reservations",
            "owner recovery, mutation and target handoff",
            "Historical receipts remain inspectable in their recorded state",
            "An old request key reads its historical receipt and cannot resume it",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, self.text)

    def test_selected_agent_reuses_local_catalog_authority_before_submission(self):
        for rule in (
            "Clarified on 2026-10-02 with ADR-159",
            "existing catalog authority, not routing authority",
            "only the selected Profile's saved tools",
            "original presenter and local command origin",
            "already active exact catalog grants",
            "at most one discovery per distinct selected source/connection",
            "original routing deadline before and after refresh",
            "Known preflight refusal before ordinary submission is distinct",
            "Neither uncertainty permits automatic replay or another destination",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, self.text)
        self.assertIn(
            "Clarified on 2026-10-02 with ADR-171",
            markdown_section(self.records["159"], "Status"),
        )
        spine = markdown_section(
            (ADR_DIRECTORY / "README.md").read_text(), "Current Decision Spine"
        )
        self.assertIn("ADR-159/171 2026-10-02 clarification", spine)

    def test_disclosure_and_overflow_do_not_reinterpret_context_custody(self):
        for rule in (
            "`task_text`",
            "`history_handle`",
            "`task_handle`",
            "`candidates`",
            "`attachments`",
            "`previous_alias`",
            "at most 262,144 UTF-8 bytes",
            "remaining model capacity",
            "records the omitted prefix explicitly",
            "No attachment name, path, content, credential, Memory recall, raw tool transcript",
            "classifier prompts, raw responses and reasoning are not copied into routing audit",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, self.text)

    def test_queue_parent_and_late_acknowledgement_keep_exact_custody(self):
        for rule in (
            "same queued input as its parent",
            "exact request-key digest and complete captured routing request",
            "a key prefix grants no authority",
            "observe that exact owner's receipt within the original deadline",
            "It never submits again, changes target",
        ):
            self.assertIn(rule, self.text)
