from __future__ import annotations

import hashlib
import json
import re
import unittest

from tests.support.architecture.adr_corpus import (
    ADR_DIRECTORY,
    ADR_LEGACY_MAP,
    adr_status,
    markdown_section,
)


class AcceptedDurableAgentSessionAdrTests(unittest.TestCase):
    def test_pending_inputs_amendment_preserves_turn_and_instruction_boundaries(self):
        from branespace.kernel.domain.agents.sessions.pending_inputs import TRANSITIONS

        adr = (
            ADR_DIRECTORY / "ADR-134-durable-agent-session-and-conversation-turn-boundary.md"
        ).read_text()
        tools = next(ADR_DIRECTORY.rglob("ADR-159-*.md")).read_text()
        companion = (
            ADR_DIRECTORY / "companions/2026-09-06-profile-bound-agent-tools-v1-contract.md"
        ).read_text()
        self.assertEqual(adr_status(adr), "Accepted")
        self.assertEqual(adr_status(tools), "Accepted")
        self.assertIn("2026-10-04", adr)
        self.assertIn("ADR-134/159 amendment", (ADR_DIRECTORY / "README.md").read_text())
        self.assertIn("Host-owned pending operator input overlay", companion)
        self.assertIn("ordinary turn acceptance", adr)
        self.assertEqual(TRANSITIONS["held"], {"removed"})
        self.assertNotIn("pending", TRANSITIONS["dispatching"])
        self.assertNotIn("pending", TRANSITIONS["applied"])

    def test_independent_sessions_have_bounded_consumers_and_unchanged_claim_authority(self):
        adr = (
            ADR_DIRECTORY / "ADR-134-durable-agent-session-and-conversation-turn-boundary.md"
        ).read_text()
        normalized = " ".join(adr.split())
        self.assertEqual(adr_status(adr), "Accepted")
        for rule in (
            "independent conversations use bounded concurrent Core-owned consumers",
            "Each consumer atomically claims at most one turn",
            "at most one turn per conversation may remain nonterminal",
            "excess accepted turns remain in the durable queue",
            "settles every already-admitted claim before unloading its runtime generation",
            "A failed consumer fences new claims",
        ):
            self.assertIn(rule, normalized)
        spine = " ".join(
            markdown_section(
                (ADR_DIRECTORY / "README.md").read_text(), "Current Decision Spine"
            ).split()
        )
        self.assertIn("bounded concurrent consumers across independent conversations", spine)

    def test_other_presenter_can_only_read_proven_approval_absence(self):
        adr = next(ADR_DIRECTORY.rglob("ADR-123-*.md")).read_text()
        companion = (
            ADR_DIRECTORY
            / "companions/2026-07-26-dynamic-sequential-agent-run-and-computer-delegation-contract.md"
        ).read_text()
        normalized = " ".join(companion.split())
        self.assertEqual(adr_status(adr), "Accepted")
        self.assertIn("2026-09-25", adr)
        self.assertIn("approval-absence amendment", (ADR_DIRECTORY / "README.md").read_text())
        for rule in (
            "A different selector permits only a content-free `none` response",
            "its Run-bound presenter remains live",
            "it proves no approval is pending",
            "same actor, authority scope, Shell Origin, and host generation",
            "When an approval is pending, a mismatched selector remains unavailable",
            "recorded uncertainty cannot become `none` through this exception",
            "grants no packet or decision authority",
        ):
            self.assertIn(rule, normalized)

    def test_terminal_request_context_amendment_preserves_historical_authority(self):
        from branespace.kernel.domain.agents.sessions import history_contracts as policy

        adr = (
            ADR_DIRECTORY / "ADR-138-plugin-owned-durable-session-context-composition-boundary.md"
        ).read_text()
        self.assertEqual(adr_status(adr), "Accepted")
        self.assertIn("2026-09-24", adr)
        self.assertIn(policy.AGENT_SESSION_CONTEXT_SELECTION_SCHEMA_ID, adr)
        self.assertIn(policy.CONVERSATION_HISTORY_DISCLOSURE_CLASS, adr)
        self.assertIn("fresh exact context grant", adr)
        self.assertEqual(
            policy.CONVERSATION_HISTORY_SELECTION_CONTRACT["submitted_text_states"],
            ["completed", "failed", "cancelled"],
        )
        self.assertEqual(
            policy.CONVERSATION_HISTORY_SELECTION_CONTRACT["generated_text_states"], ["completed"]
        )
        self.assertEqual(
            policy.CONVERSATION_HISTORY_SELECTION_CONTRACT["capacity"],
            "exact_native_request_effective_model_budget",
        )
        self.assertIn(
            "2026-09-24 text-selection amendment", (ADR_DIRECTORY / "README.md").read_text()
        )

    def test_captured_limits_preserve_legacy_acceptance_and_execution_boundaries(self):
        adr = (
            ADR_DIRECTORY
            / "decisions/agents/ADR-147-durable-conversation-agentic-tool-loop-boundary.md"
        ).read_text()
        companion = (
            ADR_DIRECTORY
            / "companions/2026-07-26-dynamic-sequential-agent-run-and-computer-delegation-contract.md"
        ).read_text()
        normalized = " ".join(companion.split())
        self.assertEqual(adr_status(adr), "Accepted")
        for rule in (
            "schema_version=2",
            "run_limits",
            "run_defaults",
            "Historical accepted-event version 1 remains byte-shape compatible",
            "legacy omission never inserts default-valued keys into the existing digest",
            "before input-content storage, idempotency reservation or acceptance",
            "No projection migration or historical backfill is required",
            "policy or selection never rewrites queued intent, prepared deadlines or an active Run",
            "New omission captures the current policy's numeric envelope",
            "Idempotency reservation and lookup precede policy resolution",
            "Current computer policy nevertheless gates every new authority admission",
            "Historical v1 readback alone supplies fixed 16/1800",
        ):
            self.assertIn(rule, normalized)
        self.assertIn("16-operation/1800-second behavior", adr)
        self.assertIn("captured-limit amendment", (ADR_DIRECTORY / "README.md").read_text())

    def test_ordinary_construction_requires_its_own_review_and_preserves_old_operations(self):
        adr = (
            ADR_DIRECTORY
            / "decisions/agents/ADR-147-durable-conversation-agentic-tool-loop-boundary.md"
        ).read_text()
        companion = (
            ADR_DIRECTORY
            / "companions/2026-07-26-dynamic-sequential-agent-run-and-computer-delegation-contract.md"
        ).read_text()
        construction = " ".join(
            companion.split("#### Ordinary conversation captured limits", 1)[1]
            .split("`agent.run.prepare_request.sequential_trusted_host.v1`", 1)[0]
            .split()
        )
        for rule in (
            "`schema_version=3`",
            "adds exactly top-level `response_operators`",
            "null construction retains version 2",
            "Order and repetition are preserved",
            "local CLI selection rejects before content storage, idempotency reservation or acceptance",
            "After ordinary Run preparation and before any source dispatch",
            "expiry is no later than the underlying Run plan's expiry",
            "explicit one-use presenter signature",
            "Send still authorizes ordinary execution and approves no operator reveal",
            "reconstructed after restart",
            "suppresses all provider activity forwarding and raw response previews",
            "terminal and Memory readback",
            "existing atomic canonical conversation-message/turn transaction",
            "uncertain publication remains `outcome_unknown` without replay",
            "Basic Inference and private inner `model.infer` calls receive no ambient construction hook",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, construction)
        self.assertIn("independent of function tools", " ".join(adr.split()))
        adr125 = next(ADR_DIRECTORY.rglob("ADR-125-*.md")).read_text()
        self.assertIn("Amended by ADR-147 on 2026-09-20", adr125)
        self.assertIn(
            "function-tool construction identities and revisions remain unchanged", adr125
        )
        self.assertIn("response-construction amendment", (ADR_DIRECTORY / "README.md").read_text())

    def test_ordinary_construction_roles_match_the_companion_without_reusing_tool_roles(self):
        from branespace.kernel.domain.agents.sessions import response_construction as ordinary
        from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
        from branespace.kernel.domain.tools.agent.authority import response_construction as tools

        companion = (
            ADR_DIRECTORY
            / "companions/2026-07-26-dynamic-sequential-agent-run-and-computer-delegation-contract.md"
        ).read_text()
        section = companion.split("#### Ordinary conversation construction review", 1)[1]
        preimage = json.loads(re.search(r"```json\n(.*?)\n```", section, re.DOTALL).group(1))
        display = ordinary.construction_display(
            selection={
                "schema_id": "agent.run.sequential.response_construction_selection.v1",
                "schema_version": 1,
                "operator_provider_ids": [],
            },
            stages=[],
        )
        self.assertEqual(
            display["host_role_revision"],
            "sha256:" + hashlib.sha256(canonical_json_bytes(preimage)).hexdigest(),
        )
        for field in (
            "source_adapter_id",
            "construction_port_id",
            "gate_id",
            "sink_adapter_id",
            "disclosure_schema_id",
        ):
            self.assertIn(display[field], preimage["roles"])
            with self.subTest(field=field), self.assertRaises(ValueError):
                ordinary.validate_construction_display({**display, field: "substituted.v1"})
        with self.assertRaises(ValueError):
            tools.validate_construction_display(display)
        self.assertIn(ordinary.CONSTRUCTION_REVIEW_SCHEMA, section)
        self.assertIn(ordinary.CONSTRUCTION_AUTHORITY, preimage["roles"])
        self.assertIn(ordinary.CONSTRUCTION_PROFILE, preimage["roles"])

    def test_archived_sessions_have_bounded_restore_delete_actions_and_no_context(self) -> None:
        path = ADR_DIRECTORY / "ADR-134-durable-agent-session-and-conversation-turn-boundary.md"
        adr = path.read_text(encoding="utf-8")
        normalized_adr = " ".join(adr.split())

        self.assertEqual(adr_status(adr), "Accepted")
        for required_rule in (
            (
                "The actions admitted from that inventory are Restore and ADR-143's "
                "separately confirmed Delete permanently for that exact identity"
            ),
            (
                "not an Agentic view, transcript, active session, conversation selector, "
                "history selector, or alternate model-context selector"
            ),
            "opening the inventory must not bind or disclose the archived conversation",
            "Only a successful exact Restore returns the session to the non-archived listing",
            "The inventory is therefore not a historical-session selector",
        ):
            self.assertIn(required_rule, normalized_adr)

        register = (ADR_DIRECTORY / "README.md").read_text(encoding="utf-8")
        spine = " ".join(markdown_section(register, "Current Decision Spine").split())
        self.assertIn("ADR-134", spine)
        self.assertIn(
            "explicitly confirmed permanent deletion",
            spine,
        )
        self.assertIn("alternate model-context source", spine)
        deletion_path = (
            ADR_DIRECTORY
            / "decisions/conversations/ADR-143-irreversible-archived-conversation-deletion-boundary.md"
        )
        deletion_adr = deletion_path.read_text(encoding="utf-8")
        normalized_deletion = " ".join(deletion_adr.split())
        self.assertEqual(adr_status(deletion_adr), "Accepted")
        for rule in (
            "not a claim of forensic erasure",
            "The archived inventory now admits exactly two mutations",
            "Shared content therefore survives deletion of one conversation",
            "reported as deleted with cleanup pending",
            "append-only lifecycle events",
            "backups and snapshots",
        ):
            self.assertIn(rule, normalized_deletion)

    def test_generated_output_is_a_bounded_core_published_durable_artifact(self) -> None:
        path = (
            ADR_DIRECTORY
            / "decisions/artifacts/ADR-144-agent-authored-durable-artifact-output-boundary.md"
        )
        adr = path.read_text(encoding="utf-8")
        normalized_adr = " ".join(adr.split())

        self.assertEqual(adr_status(adr), "Accepted")
        for rule in (
            "agent.run.single_move.conversation_artifacts.model_only.v1",
            "agent.run.single_move.conversation_artifacts.contextual.v1",
            "The exact bound Agent provider owns the private authoring protocol",
            "Core validates the complete result and decodes all drafts",
            "core.conversation.turn.generated_artifact_version",
            "An output artifact is not ambient authority or text history",
            "Browser refresh, navigation, or closure loses only disposable object URLs",
            "does not silently delete independently published artifact/version/content graphs",
            "This decision does not admit arbitrary host paths",
        ):
            self.assertIn(rule, normalized_adr)

        register = (ADR_DIRECTORY / "README.md").read_text(encoding="utf-8")
        spine = " ".join(markdown_section(register, "Current Decision Spine").split())
        self.assertIn("ADR-144", spine)

    def test_completed_artifacts_are_bounded_default_next_turn_context(self) -> None:
        path = (
            ADR_DIRECTORY
            / "decisions/artifacts/ADR-145-default-bounded-conversation-artifact-context-boundary.md"
        )
        adr = path.read_text(encoding="utf-8")
        normalized_adr = " ".join(adr.split())

        self.assertEqual(adr_status(adr), "Accepted")
        for rule in (
            "bounded conversation context by default",
            "pending newly selected files have priority",
            "Don’t use in next prompt",
            "Completed input-attachment and generated-output cards remain in the transcript",
            "The composer displays only newly selected unsent files",
            "deduplication = exact artifact-version identity",
            "incomplete bounded session projection admits no prior file",
            "Capacity-omitted versions cannot be manually promoted",
            "only an exact version explicitly excluded in this Shell state",
            "agent.run.conversation_context_egress_authority_scope.v2",
            "Core remains the authority for the accepted turn",
            (
                "An earlier conversation-history grant or the prior generated-output-only "
                "context grant cannot authorize it"
            ),
            "agent.run.single_move.conversation_history.model_only.v1",
            "agent.run.single_move.conversation_history.contextual.v1",
            "retired from live registration and binding",
            "existing turns and context-selection events retain their exact historical meaning",
            (
                "`agent.run.conversation_artifacts.v1` steward document and schema bytes remain "
                "unchanged as a historical validation package"
            ),
            "does not grant current runtime-registration or live-binding eligibility",
            "does not make artifacts Memory",
        ):
            self.assertIn(rule, normalized_adr)

        register = (ADR_DIRECTORY / "README.md").read_text(encoding="utf-8")
        spine = " ".join(markdown_section(register, "Current Decision Spine").split())
        self.assertIn("ADR-145", spine)
        legacy_map = ADR_LEGACY_MAP.read_text(encoding="utf-8")
        self.assertIn("## Retired Runtime And Preset Identities", legacy_map)
        for profile in (
            "agent.run.single_move.conversation_artifacts.model_only.v1",
            "agent.run.single_move.conversation_artifacts.contextual.v1",
        ):
            self.assertIn(f"| `{profile}` | Reserved historical profile | ADR-145 |", legacy_map)

    def test_standard_onboarding_mounts_memory_and_computer_without_authority(self) -> None:
        path = (
            ADR_DIRECTORY
            / "decisions/surfaces/ADR-146-standard-agentic-foundation-onboarding-boundary.md"
        )
        adr = path.read_text(encoding="utf-8")
        normalized_adr = " ".join(adr.split())

        self.assertEqual(adr_status(adr), "Accepted")
        for rule in (
            "ai.branespace.memory.local_vector",
            "ai.branespace.provider.computer.local_macos",
            "current mounted computer catalog contains no resource",
            "one generation-locked publication",
            "local Memory `default` scope",
            "Saved inference and embedding defaults or a stale settings row alone are not",
            "grant no model, Memory, computer, filesystem, network, physical-effect",
            "agent.run.composition_preset.sequential_trusted_host.v4",
            "current text-v4/contextual-v5 execution-profile mapping",
            "ordinary canonical preset-replaced and default-set events",
            "reports repair-required readiness",
            "Family v2 remains readable only as historical configuration",
        ):
            self.assertIn(rule, normalized_adr)

        register = (ADR_DIRECTORY / "README.md").read_text(encoding="utf-8")
        spine = " ".join(markdown_section(register, "Current Decision Spine").split())
        self.assertIn("ADR-146", spine)

    def test_durable_conversations_use_generic_agentic_tools_with_exact_approval(self) -> None:
        path = (
            ADR_DIRECTORY
            / "decisions/agents/ADR-147-durable-conversation-agentic-tool-loop-boundary.md"
        )
        adr = path.read_text(encoding="utf-8")
        normalized_adr = " ".join(adr.split())

        self.assertEqual(adr_status(adr), "Accepted")
        for rule in (
            "agent.run.sequential.trusted_host.v1",
            "Agentic Engine plugin remains the sole owner of goal interpretation",
            "grants only the ability to propose a later exact operation",
            "Every actual computer operation therefore pauses",
            "Browser refresh, navigation, or closure does not cancel the turn",
            "Core restart cannot reconstruct a pending exact operation packet",
            "inputs/ exact copies of accepted artifact inputs",
            "outputs/ proposed user-facing result files",
            "Core publishes the complete validated output set",
            "Add More Task-Specific Prompt Instructions",
            "current submitted user blocks are now the complete and sole operative goal",
            "branespace.operation_workspace.v1",
            "must be causally necessary to satisfy the current submitted turn",
            "agent.run.single_move.conversation_history.model_only.v1",
            "agent.run.single_move.conversation_history.contextual.v1",
            "no current provider may declare it",
            "no new turn or companion binding may select it",
            "agent.run.sequential.conversation_tools_trusted_host.v4",
            "agent.run.sequential.conversation_contextual_tools_trusted_host.v5",
            "agent.run.sequential.conversation_contextual_tools_trusted_host.v4",
            "agent.run.request.sequential_conversation.v2",
            "agent.run.request.sequential_conversation_contextual.v3",
            "agent.run.request.sequential_conversation_contextual.v2",
            "carries no `attachments` field or artifact bytes",
            "private challenge-affine custody",
            "non-empty and unpadded",
            "Both conversation-v1 packages are historical-only",
            "no live source registration, new preset, default",
            "remain available only to callers that explicitly select those generic contracts",
        ):
            self.assertIn(rule, normalized_adr)

        companion = (
            ADR_DIRECTORY.parent
            / "adr/companions/2026-07-26-dynamic-sequential-agent-run-and-computer-delegation-contract.md"
        ).read_text(encoding="utf-8")
        for exact_digest in (
            "sha256:a12a7ac5e66834efe0e859145f9531b5482f0efdf5161c32de31879489eec3ed",
            "sha256:6479ee761a341a620b78dcd82daec156e3e880ed4158d53ca204b2c71d1db743",
            "sha256:90b957e4e57683ab7a47983d34e295988913642f4e01d333a5acc19c6ad28d70",
            "sha256:6ebd32c39dbda0ae9943390be4f1a8eadb2e388d0b9b11bb79582ac0e735bf33",
            "sha256:4c9c0a21f6e78ef1bbb1d746fbc0d752a2d97df182175ab1c6f0ffff2de4c9b0",
            "sha256:fd8b27364bda0ec0d32d36fe6735b5a6fddc85ff2774d362843a2a78d0cc4226",
            "sha256:8a1f8ca6f222b8b10233c25408ea4e7c4bc21520392f46829a42cdcae9030e71",
        ):
            with self.subTest(exact_digest=exact_digest):
                self.assertIn(exact_digest, companion)
        self.assertIn("non-empty unpadded string", companion)
        self.assertIn("Historical recognition is read-only", companion)

        register = (ADR_DIRECTORY / "README.md").read_text(encoding="utf-8")
        spine = " ".join(markdown_section(register, "Current Decision Spine").split())
        self.assertIn("ADR-147", spine)


if __name__ == "__main__":
    unittest.main()
