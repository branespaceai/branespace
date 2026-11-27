from __future__ import annotations

import re
import unittest

from tests.support.architecture.adr_corpus import (
    ADR_DIRECTORY,
    PROJECT_ROOT,
    adr_declared_amendment_targets,
    adr_records,
    adr_status,
    markdown_section,
)

ADR_FILE = (
    ADR_DIRECTORY
    / "decisions/surfaces/ADR-153-installed-plugin-sandboxed-view-application-boundary.md"
)
AMENDMENT_TARGETS = {"006", "064", "117", "118", "126", "149", "151", "152", "154", "159"}


def _decision() -> str:
    return " ".join(markdown_section(ADR_FILE.read_text(encoding="utf-8"), "Decision").split())


class AcceptedSandboxedPluginViewAdrTests(unittest.TestCase):
    def test_file_previews_bind_local_presentation_to_conversation_custody(self) -> None:
        view = _decision()
        for phrase in (
            "`kind: file_version`",
            "reviewed Agent acquisition in the displayed private conversation",
            "before releasing bytes",
            "argument-free `context.read`",
            "Only one file frame may be live in the Shell",
        ):
            self.assertIn(phrase, view)
        records = {number: contents for number, _, contents in adr_records()}
        custody = " ".join(markdown_section(records["123"], "Decision").split())
        self.assertIn(
            "Selecting it for model input requires the separate recipient-bound disclosure review",
            custody,
        )

    def test_live_app_sdk_and_run_decisions_share_one_explicit_boundary(self) -> None:
        view = _decision()
        records = {number: contents for number, _, contents in adr_records()}
        agent = " ".join(markdown_section(records["159"], "Decision").split())
        self.assertIn("branespace.sandbox_view.bridge.v6", view)
        self.assertIn("same-manifest `describe` and `propose` contracts", view)
        self.assertIn("Replacing the open document retires its callbacks", view)
        self.assertIn("Core issues the conversation identity", view)
        self.assertIn("request presentation from its own menu during user activation", view)
        self.assertIn(
            "dedicated conversation that Core created for its presenter, window and document", agent
        )
        self.assertIn("approved recipients, Profile and exact app release", agent)
        self.assertIn("Only a human action can commit it to the document", agent)
        self.assertIn("Unattached Runs perform no app discovery or polling", agent)

    def test_adr_is_accepted_with_exact_reciprocal_amendments(self) -> None:
        adr = ADR_FILE.read_text(encoding="utf-8")
        records = {number: contents for number, _, contents in adr_records()}

        self.assertEqual(adr_status(adr), "Accepted")
        self.assertEqual(adr_declared_amendment_targets(adr), AMENDMENT_TARGETS)
        amendment_dates = {
            "117": "2026-09-19",
            "118": "2026-09-19",
            "151": "2026-09-25",
            "154": "2026-09-25",
            "159": "2026-09-28",
        }
        for target in AMENDMENT_TARGETS:
            with self.subTest(target=target):
                self.assertIn(
                    "Amended by ADR-153 on " + amendment_dates.get(target, "2026-08-29"),
                    markdown_section(records[target], "Status"),
                )

    def test_register_links_sandboxed_views_to_adr_152(self) -> None:
        register = (ADR_DIRECTORY / "README.md").read_text(encoding="utf-8")
        spine = markdown_section(register, "Current Decision Spine")

        self.assertRegex(spine, r"ADR-152\s*->\s*ADR-153")

    def test_manifest_bridge_and_disposable_instance_are_exact(self) -> None:
        decision = _decision()

        self.assertIn("manifest family named `view_types`", decision)
        for member in (
            "`view_type_id`",
            "`script_path`",
            "`style_path`",
            "`record_access[]`",
            "`record_type_id`",
            "`operations[]`",
        ):
            self.assertIn(member, decision)
        for method in (
            "`domain_records.query`",
            "`domain_records.read`",
            "`domain_records.present_create`",
            "`domain_records.present_update`",
            "`domain_records.present_delete`",
        ):
            self.assertIn(method, decision)

        self.assertIn("`branespace.sandbox_view.bridge.v1`", decision)
        for clause in (
            "`branespace.sandbox_view.bridge.v2`",
            "`operation_access[]`",
            "`plugin.operation`",
            "runtime sidecar",
            "preserve `outcome_unknown`",
            "provider-private idempotency",
        ):
            self.assertIn(clause, decision)
        self.assertIn("Each opened iframe, tab id, view instance, consent, port", decision)
        self.assertIn("adds no Core view brane, event stream", decision)

    def test_contextual_v3_preserves_subject_disclosure_and_mutation_authority(self) -> None:
        decision = _decision()

        for clause in (
            "`bridge_version: 3`",
            "`placement: contextual`",
            "`subject_access[]`",
            "at most eight distinct same-manifest bindings",
            "`branespace.sandbox_view.bridge.v3`",
            "`context.read`",
            "generic record query, read and `present_*` methods are denied on v3",
            "authorizes only this bound read, never type-wide browsing",
            "accepts no caller-selected context, subject or field selector",
            "Full authority, connection, settings, secret and permission handles remain host-private",
            "`expected_authority`",
            "No conversation text, vector, feedback, model/Agent context",
            "`subject_access[]` alone grants no write",
            "`domain_records.propose_update`",
            "document is at most 64 KiB",
            "No ADR-152 presentation declaration is required",
            "Only trusted host approval constructs the action identity",
            "A stale revision performs no mutation",
            "uncertain effects are never retried automatically",
        ):
            with self.subTest(clause=clause):
                self.assertIn(clause, decision)

    def test_contextual_v3_separates_renderer_rank_and_operation_lifetimes(self) -> None:
        decision = _decision()

        for clause in (
            "one exact renderer coordinate for one exact conversation",
            "This memory-only consent covers eligible subject instances",
            "Consent is not read authority or effect approval",
            "an initial revision mismatch refuses the binding",
            "renderer-coordinate drift invalidates the scope and its frames",
            "Relevance rank churn is separate from an already opened subject's lifecycle",
            "it never swaps a port's subject to another hit",
            "does not prove a dispatched effect was cancelled",
            "no view brane, new transaction system or background worker",
            "does not admit fresh generated executable assets, remote view URLs",
            "the per-instance rule below remains exact for v1/v2",
        ):
            with self.subTest(clause=clause):
                self.assertIn(clause.lower(), decision.lower())

    def test_v4_retains_only_declared_successful_local_results_without_effect_authority(self):
        decision = _decision()
        for clause in (
            "`tool_result_access`",
            "maximum 32 KiB",
            "Raw tool results and transcripts remain ephemeral",
            "Capture failure never changes tool settlement or permits replay",
            "local-only services",
            "content-free offers",
            "original saved binding and successful invocation/conversation provenance",
            "Live services are validated at capture, not prepared again",
            "the capture's original activation and a recorded in-place update",
            "An uninstall, downgrade, same-version replacement,",
            "stale mount coordinates prevent disclosure on every read",
            "Existing v1/v2/v3 and CRUD remain unchanged",
        ):
            self.assertIn(clause, decision)

    def test_v4_automatic_presentation_preserves_exact_read_and_revocation(self):
        decision = _decision()
        self.assertIn("original local tool must have had read access", decision)
        self.assertIn("frame cannot supply a record, revision or field", decision)
        for clause in (
            "Eligible v4 result particles open automatically",
            "automatic presentation grants no live read or effect authority",
            "**Revoke automatic view**",
            "per-result, per-conversation opt-out in this browser",
            "**Enable automatic view**",
            "Only this negative presentation preference persists, "
            "never executable bytes, data, ports or a wildcard grant",
            "Unreadable preferences require manual opening",
            "never retries a failed or explicitly closed frame on polling",
        ):
            with self.subTest(clause=clause):
                self.assertIn(clause, decision)

    def test_frame_and_mutation_authority_remain_host_bounded(self) -> None:
        decision = _decision()

        for clause in (
            "sandbox token set is exactly `allow-scripts`",
            "it never includes `allow-same-origin`",
            "does not add `blob:`, `data:`, a nonce, a hash, or `unsafe-eval` to parent script authority",
            "`branespace.sandbox_view.host.v1`",
            "non-fallback, `no-store` response",
            "cannot authorize an external script request or mutable remote bytes",
            "Query and read have a thirty-second host deadline",
            "`present_*` interaction has a thirty-minute deadline",
            "The three `present_*` methods do not mutate",
            "Tombstone confirmation is always host-owned",
            "The bridge carries no HTTP bearer, generic transport, route, fetch proxy",
            "not a confidentiality, process isolation, or availability guarantee",
        ):
            self.assertIn(clause, decision)

        forbidden_bridge = re.compile(
            r"application methods are[^.]+(?:capability\.invoke|command\.execute|brane\.query)"
        )
        self.assertIsNone(forbidden_bridge.search(decision))

    def test_security_policy_states_the_same_trust_limit(self) -> None:
        security = " ".join(
            (PROJECT_ROOT / ".github" / "SECURITY.md").read_text(encoding="utf-8").split()
        )

        self.assertIn("An ADR-153 frame is an authority reduction", security)
        self.assertIn("The parent adds only `frame-src 'self'`", security)
        self.assertIn("before receiving browser-verified plugin bytes", security)
        self.assertIn("Do not claim network-proof confidentiality", security)

    def test_appearance_is_optional_presentation_only(self) -> None:
        decision = _decision()
        for phrase in (
            "`host.appearance.subscribe`",
            "`host_appearance_changed`",
            "sent only after the view subscribes",
            "Teardown ends observation and delivery",
            "keeps old views' initialization and traffic unchanged",
            "grants no record, model, connection, settings or effect authority",
            "without replacing its subject or discarding drafts",
            "no shared Shell runtime",
        ):
            self.assertIn(phrase, decision)
        self.assertIn("2026-09-27 appearance amendment", (ADR_DIRECTORY / "README.md").read_text())


if __name__ == "__main__":
    unittest.main()


class ToolResultStorageBoundaryTests(unittest.TestCase):
    def test_result_and_feedback_services_consume_interfaces(self):
        from inspect import Parameter, signature
        from pathlib import Path

        from branespace.app.services.extensions.views import tool_results
        from branespace.app.services.feedback import commands
        from tests.support.architecture.import_references import imported_module_names

        for module, operation in (
            (tool_results, tool_results.ToolViewResultService),
            (commands, commands.LocalFeedbackCommands),
        ):
            self.assertIs(
                signature(operation).parameters["storage_provider"].default, Parameter.empty
            )
            for imported in imported_module_names(Path(module.__file__)):
                self.assertFalse(imported.startswith("branespace.data_layer"), imported)
                self.assertFalse(imported.startswith("branespace.app.runtime.storage"), imported)
                self.assertFalse(
                    imported.startswith("branespace.bootstrap.adapters.object_store"), imported
                )
