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
AMENDMENT_TARGETS = {"006", "064", "117", "118", "126", "149", "152"}


def _decision() -> str:
    return " ".join(markdown_section(ADR_FILE.read_text(encoding="utf-8"), "Decision").split())


class AcceptedSandboxedPluginViewAdrTests(unittest.TestCase):
    def test_adr_is_accepted_with_exact_reciprocal_amendments(self) -> None:
        adr = ADR_FILE.read_text(encoding="utf-8")
        records = {number: contents for number, _, contents in adr_records()}

        self.assertEqual(adr_status(adr), "Accepted")
        self.assertEqual(adr_declared_amendment_targets(adr), AMENDMENT_TARGETS)
        for target in AMENDMENT_TARGETS:
            with self.subTest(target=target):
                self.assertIn(
                    "Amended by ADR-153 on "
                    + ("2026-09-19" if target in {"117", "118"} else "2026-08-29"),
                    markdown_section(records[target], "Status"),
                )

    def test_register_and_numbering_are_current(self) -> None:
        register = (ADR_DIRECTORY / "README.md").read_text(encoding="utf-8")
        legacy_map = (ADR_DIRECTORY / "LEGACY-MAP.md").read_text(encoding="utf-8")
        spine = markdown_section(register, "Current Decision Spine")

        self.assertRegex(spine, r"ADR-152\s*->\s*ADR-153")
        self.assertIn("The next eligible number is `168`", " ".join(register.split()))
        self.assertIn("The next eligible number is `168`", " ".join(legacy_map.split()))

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


if __name__ == "__main__":
    unittest.main()
