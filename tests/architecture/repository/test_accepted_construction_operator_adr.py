from __future__ import annotations

import unittest

from tests.support.architecture.adr_corpus import (
    ADR_DIRECTORY,
    adr_declared_amendment_targets,
    adr_status,
    markdown_section,
)
from tests.support.architecture.paths import PACKAGE_ROOT, PROJECT_ROOT

ADR_141_FILENAME = "ADR-141-plugin-authorable-construction-contract-and-local-envelope-boundary.md"


class AcceptedConstructionOperatorAdrTests(unittest.TestCase):
    def test_accepted_boundary_is_exact_typed_and_host_controlled(self) -> None:
        path = ADR_DIRECTORY / ADR_141_FILENAME
        adr = path.read_text(encoding="utf-8")
        status = markdown_section(adr, "Status")
        normalized = " ".join(adr.split())

        self.assertEqual(adr_status(adr), "Accepted")
        self.assertEqual(
            adr_declared_amendment_targets(adr),
            {"034", "040", "124"},
        )
        self.assertNotIn("Normative companion:", status)
        self.assertLessEqual(len(adr.splitlines()), 300)

        for identity in (
            "construction.transform",
            "construction.subject_envelope.v1",
            "construction.exact_subject_request.v1",
            "construction.exact_subject_result.v1",
            "kernel.construction_flows.construct_exact_subject",
            "construction.exact_subject.explicit.v1",
            "construction.exact_subject.canonical_envelope_source.v1",
            "construction.exact_subject.before_local_disclosure.v1",
            "construction.exact_subject.host_authority.v1",
            "construction.exact_subject.local_disclosure_gate.v1",
            "construction.exact_subject.local_disclosure.v1",
            "construction.exact_subject.local_return_sink.v1",
        ):
            self.assertIn(identity, adr, path)

        for required in (
            "It is an ordinary ADR-064 provided capability at fixed `high` risk, "
            "but it is construction-only",
            "RuntimeRegistrationContext.provide_construction_operator(provider_id=...",
            "steward_plugin_id=..., contract_id=..., contract_digest=..., handler=...)",
            'Generic `provide_capability(..., capability_name="construction.transform", '
            "...)` is rejected",
            "The typed registration method is the runtime role marker",
            "atomically creates the existing provider descriptor, handler reference, "
            "and provider-contract claim",
            "A separate later `declare_provider_contract()` call is neither required nor accepted",
            "it creates no second provider registry, grant, or selection source",
            "their normalized schema documents are exactly equal",
            "The exact package identity serves as both the construction subject "
            "contract and transform protocol",
            "one explicit ordered tuple of zero through thirty-two exact provider ids",
            "The tuple preserves repeated provider ids as distinct ordinals",
            "Before X0, the host freshly verifies the source package and staged artifact bytes",
            "Immediate reveal and release revalidation rejoins the retained mounted generation, "
            "route, sidecar, handler, authority, and plan",
            "Post-admission filesystem drift cannot alter pinned execution and is rejected "
            "by the next operation or remount",
            "There is no reusable prepared-plan handle",
            "Only the host-supplied exact provider tuple participates",
            "every selected stage is required",
            "Only `allow` creates a destination-bound release",
            "The local sink atomically claims that release once",
            "Only its `released` disposition contains the final `construction.subject_envelope.v1`",
            "An ordinary ADR-010 grant for `construction.transform` is never reveal authority",
            "`kernel/domain` owns only the reserved capability identity, fixed risk, "
            "and the existing payload-blind ADR-124 grammar",
            "application services own package/provider resolution, canonical payload "
            "custody, exact plan assembly, runtime fencing, gate, and one-use local sink",
            "Amended in place on 2026-08-25 to admit one dedicated trusted local CLI",
            "fixed `local.cli` origin and `local.node.operator` actor",
            "The existing one-use local-return sink remains the construction sink",
            "canonical stdout is only a post-operation projection of its closed result",
            "The old rule deferred every trusted surface",
            "The new bounded rule admits one CLI command only",
            "before any command-caused source discovery, runtime loading, lifecycle "
            "callback, or provider work",
            "neither value is accepted from the request envelope",
            "A failed or short standard-output write changes only the CLI process outcome",
            "admits no persistent operator allowlist or ambient membership",
        ):
            self.assertIn(required, normalized, path)

    def test_generic_invocation_is_excluded_and_amendments_are_reciprocal(self) -> None:
        adr = (ADR_DIRECTORY / ADR_141_FILENAME).read_text(encoding="utf-8")
        normalized = " ".join(adr.split())

        for required in (
            "`construction.transform` is rejected before routing, permission lookup, "
            "provider work, or trace construction by every generic CLI and HTTP "
            "capability invocation path",
            "It is callable only through ADR-124's dedicated exact-provider construction path",
            "Generic `provide_capability",
            "is rejected",
        ):
            self.assertIn(required, normalized)

        reciprocal_checks = {
            "decisions/governance/ADR-034-first-local-capability-provider-invocation.md": (
                "Amended by ADR-141 on 2026-08-25",
                "construction.transform",
                "dedicated host-sealed construction path",
                "Generic invocation rejects it",
            ),
            "decisions/surfaces/ADR-040-local-http-command-authority-and-bounded-idempotency-registry.md": (
                "Amended by ADR-141 on 2026-08-25",
                "construction.transform",
                "generic HTTP invocation",
                "No generic construction HTTP command",
            ),
            "decisions/construction/ADR-124-authorized-information-construction-flow-boundary.md": (
                "Amended by ADR-141 on 2026-08-25",
                "typed-only",
                "construction.transform",
                "canonical-envelope-to-local-return operation",
                "durable event fan-out remain unadmitted",
            ),
        }
        for filename, required_clauses in reciprocal_checks.items():
            reciprocal = " ".join((ADR_DIRECTORY / filename).read_text(encoding="utf-8").split())
            for clause in required_clauses:
                self.assertIn(clause, reciprocal, filename)

    def test_legacy_specialized_flow_and_durable_truth_remain_separate(self) -> None:
        path = ADR_DIRECTORY / ADR_141_FILENAME
        adr = path.read_text(encoding="utf-8")
        normalized = " ".join(adr.split())
        adr_125 = (
            ADR_DIRECTORY
            / "decisions/construction/ADR-125-sequential-agent-response-construction-and-public-disclosure-boundary.md"
        ).read_text(encoding="utf-8")

        for required in (
            "Core reserves no CRM, text, geometry, document, media, event, or "
            "application vocabulary",
            "The local return is not an external effect, publication, durable fact, "
            "event, brane, or replay record",
            "V1 does not intercept a generic capability response or a durable event",
            "Durable post-commit event fan-out remains observation of canonical truth",
            "ADR-125 remains byte- and identity-exact",
            "neither migrated nor aliased to `construction.transform`",
            "does not admit backend-plugin initiation, HTTP or Shell exposure, remote "
            "operators, arbitrary sinks, event interception, post-commit fan-out",
            "`uses_los` flag.** Rejected because mixed plugins may expose unrelated "
            "apps and multiple providers",
        ):
            self.assertIn(required, normalized, path)

        for forbidden_identity in (
            "lead.created",
            "crm.lead",
            "geometry.mesh",
            "document.published",
            "media.transcoded",
            "construction.flow.persisted",
            "construction.generation.created",
            "construction.history.brane",
        ):
            self.assertNotIn(forbidden_identity, adr, path)

        self.assertEqual(adr_status(adr_125), "Accepted")
        self.assertIn("agent.run.sequential.response.transform", adr_125)
        self.assertNotIn("construction.transform", adr_125)
        self.assertNotIn("ADR-141", adr_125)

    def test_dedicated_cli_is_the_only_production_surface(self) -> None:
        cli_path = PACKAGE_ROOT / "app/cli/commands/agentic/construction.py"
        operation_path = PACKAGE_ROOT / "app/services/construction_flows/exact_subject_operation.py"
        evidence_path = PACKAGE_ROOT / "app/services/construction_flows/exact_subject_evidence.py"
        cli = cli_path.read_text(encoding="utf-8")
        operation = operation_path.read_text(encoding="utf-8")

        self.assertIn('EXACT_CONSTRUCTION_SUBJECT_CLI_ACTOR_ID = "local.node.operator"', operation)
        self.assertIn("allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,)", operation)
        self.assertIn("type(initiator_id) is not str", operation)
        self.assertIn("require_exact_construction_subject_command_allowed", cli)
        self.assertLess(
            cli.index("require_exact_construction_subject_command_allowed("),
            cli.index("discover_source_plugins("),
        )
        self.assertIn("_CommandOutputQuarantine", cli)
        self.assertIn("os.dup2(null_descriptor, 1", cli)
        self.assertIn("os.dup2(null_descriptor, 2", cli)
        self.assertIn("written = os.write(1, payload)", cli)

        excluded_roots = (
            PACKAGE_ROOT / "app",
            PACKAGE_ROOT / "surfaces",
            PROJECT_ROOT / "plugins",
            PROJECT_ROOT / "shell",
        )
        allowed_operation_sources = {cli_path, operation_path, evidence_path}
        for root in excluded_roots:
            for path in root.rglob("*"):
                if (
                    path not in allowed_operation_sources
                    and path.is_file()
                    and path.suffix in {".py", ".ts", ".tsx", ".js"}
                ):
                    source = path.read_text(encoding="utf-8")
                    self.assertNotIn("construct_exact_subject_command", source, path)
                    self.assertNotIn(
                        "kernel.construction_flows.construct_exact_subject", source, path
                    )
                    self.assertNotIn(
                        "app.services.construction_flows.exact_subject_operation",
                        source,
                        path,
                    )
                    self.assertNotIn("construct_exact_subject", source, path)

        bundled_provider_manifests = tuple((PROJECT_ROOT / "plugins").glob("*/plugin.json"))
        self.assertTrue(bundled_provider_manifests)
        for manifest in bundled_provider_manifests:
            self.assertNotIn(
                "construction.transform", manifest.read_text(encoding="utf-8"), manifest
            )


if __name__ == "__main__":
    unittest.main()
