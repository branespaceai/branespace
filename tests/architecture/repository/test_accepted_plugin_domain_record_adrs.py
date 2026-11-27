from __future__ import annotations

import re
import unittest
from inspect import Parameter, signature
from pathlib import Path

from branespace.app.services.agents.tools.preparation import services as tool_services
from branespace.app.services.extensions.domain_records import tool_service
from tests.support.architecture.adr_corpus import (
    ADR_DIRECTORY,
    adr_declared_amendment_targets,
    adr_records,
    adr_status,
    markdown_section,
)
from tests.support.architecture.import_references import imported_module_names
from tools.repository.repository_paths import REPOSITORY_ROOT

ADR_FILES = {
    "150": "decisions/domain_records/ADR-150-plugin-authored-canonical-domain-record-brane-crud-boundary.md",
    "151": "decisions/domain_records/ADR-151-bounded-plugin-domain-record-semantic-and-spatial-projection-boundary.md",
    "152": "decisions/domain_records/ADR-152-inert-plugin-domain-record-presentation-boundary.md",
    "154": "decisions/domain_records/ADR-154-provider-neutral-remote-authoritative-domain-record-boundary.md",
    "158": "decisions/domain_records/ADR-158-plugin-local-canonical-domain-record-authority-boundary.md",
}


def _read_adr(number: str) -> str:
    return (ADR_DIRECTORY / ADR_FILES[number]).read_text(encoding="utf-8")


def _normalized_decision(number: str) -> str:
    return " ".join(markdown_section(_read_adr(number), "Decision").split())


class AcceptedPluginDomainRecordAdrTests(unittest.TestCase):
    def test_multiline_projection_preserves_canonical_text_and_strict_labels(self):
        text = _read_adr("150")
        self.assertEqual(adr_status(text), "Accepted")
        self.assertIn("Clarified in place on 2026-10-25", markdown_section(text, "Status"))
        self.assertNotIn("Normative companion:", markdown_section(text, "Status"))
        decision = _normalized_decision("150")
        for clause in (
            "Canonical document strings remain unchanged, including their original whitespace",
            "replace each CRLF pair with one ASCII space",
            "replace each remaining CR, LF or HT with one ASCII space",
            "Do not trim or collapse whitespace",
            "Required labels receive no whitespace normalization",
            "NFC validation remains required",
            "every other non-printable character is still rejected",
            "apply the existing aggregate byte bounds to the resulting projection",
            "Previously accepted values retain identical projection bytes",
            "independent relevance-facet representation recipe",
        ):
            self.assertIn(clause, decision)
        register = " ".join((ADR_DIRECTORY / "README.md").read_text().split())
        self.assertIn("2026-10-25 multiline projection clarification", register)

    def test_native_record_preparation_has_accepted_owners_and_exclusive_custody(self):
        records = {number: text for number, _, text in adr_records()}
        storage = " ".join(markdown_section(records["175"], "Decision").split())
        for number in ("013", "150"):
            self.assertEqual(adr_status(records[number]), "Accepted")
            self.assertIn("175", markdown_section(records[number], "Status"))
            self.assertIn(
                "Amended by ADR-175 on 2026-10-17", markdown_section(records[number], "Status")
            )
            self.assertIn(number, adr_declared_amendment_targets(records["175"]))
        for clause in (
            "ordinary record sessions use DML only",
            "Separate operator authority and exclusive maintenance apply",
            "active work postpones preparation",
            "Partial DDL requires exact catalog reconciliation before retry",
            "prefixes are not admission proof",
            "Historical declarations/tables survive uninstall",
        ):
            self.assertIn(clause, storage)
        local = _normalized_decision("150")
        for clause in (
            "executes no plugin-supplied DDL",
            "one typed record-fields port on the coherent storage session",
            "schema conversion alone is not proof of 3NF",
            "Missing native fields fail even when the retained encoding exists",
            "JSON is not an ordinary read fallback",
            "It never substitutes the target's current revision",
            "no cross-authority foreign key or implicit join",
        ):
            self.assertIn(clause, local)
        register = " ".join((ADR_DIRECTORY / "README.md").read_text().split())
        self.assertIn("owner-approved 2026-10-17 record-storage amendment", register)
        self.assertIn(
            "No feature SQL, runtime DDL, JSON/EAV fallback or new online exception", register
        )
        for number in ("013", "150", "154", "175"):
            self.assertNotIn("Normative companion:", markdown_section(records[number], "Status"))

    def test_web_native_record_preparation_preserves_authority_and_exclusive_custody(self):
        records = {number: text for number, _, text in adr_records()}
        for number in ("013", "164", "175"):
            with self.subTest(number=number):
                self.assertEqual(adr_status(records[number]), "Accepted")
                status = markdown_section(records[number], "Status")
                if number == "175":
                    self.assertIn("Consolidated 2026-11-04", status)
                else:
                    self.assertIn("2026-10-25", status)
                self.assertNotIn("Normative companion:", status)
        for target in ("013", "164"):
            self.assertIn(target, adr_declared_amendment_targets(records["175"]))
            self.assertIn(
                "Amended by ADR-175 on 2026-10-25",
                markdown_section(records[target], "Status"),
            )
        storage = " ".join(markdown_section(records["175"], "Decision").split())
        rollover = " ".join(markdown_section(records["164"], "Decision").split())
        for clause in (
            "pending native preparation handoff, not activation success",
            "only the initiating response is exempt from settlement",
            "After response handling and proven shutdown, the exclusive native owner revalidates",
            "preserved HTTP actor/Origin authority",
            "never substitute CLI authority",
            "ambiguity grants no retry",
            "no total-duration cutoff",
            "honor a stop at a consistent boundary",
            "explicit resume requires the original authority, exclusive ownership",
            "Contradictory evidence blocks further effects",
        ):
            self.assertIn(clause, storage)
        for clause in (
            "all other finite HTTP work, workers and agents must settle",
            "unsupported or unsupervised hosts refuse actionably before effects",
            "Lost or cancelled responses and ambiguous settlement never authorize automatic replay",
            "Only durable activation outcome and verified new-runtime correspondence prove success",
            "marks the request only after durable lifecycle success",
            "one-use recovery handoff for the retained operation and original Shell origin",
            "Neither opening a page nor restarting a host resumes database work",
        ):
            self.assertIn(clause, rollover)
        spine = markdown_section(
            (ADR_DIRECTORY / "README.md").read_text(), "Current Decision Spine"
        )
        register = " ".join(spine.split())
        self.assertIn("owner-approved 2026-10-25 record-preparation handoff amendment", register)
        self.assertIn("Post-response proven shutdown releases shared runtime custody", register)
        self.assertIn("consumer-specific custody orchestration", register)
        self.assertIn("On 2026-11-27 the owner amended ADR-175", register)
        for number in ("013", "164", "175"):
            with self.subTest(number=number):
                self.assertIn("2026-11-27", markdown_section(records[number], "Status"))

    def test_selected_database_does_not_forbid_optional_external_plugin_databases(self):
        records = {number: text for number, _, text in adr_records()}
        storage = " ".join(markdown_section(records["175"], "Decision").split())
        external = _normalized_decision("154")
        for clause in (
            "External plugin DBs need explicit owner/connection/location",
            "One selected database, including SQLite, holds all instance-owned relational data",
            "Core selection grants no external engine, access",
            "Calling managed state external evades no custody",
        ):
            self.assertIn(clause, storage)
        self.assertIn("using it remains optional and explicitly selected", external)
        self.assertIn("It does not persist a remote record document", external)
        self.assertIn("credentials remain secret references", external)
        self.assertIn("2026-10-17", markdown_section(records["154"], "Status"))

    def test_tool_host_services_require_composed_storage_without_adapter_imports(self):
        for operation in (
            tool_services.prepare_tool_services,
            tool_service.prepare_domain_record_service,
        ):
            self.assertIs(
                signature(operation).parameters["storage_provider"].default, Parameter.empty
            )
        for module in (tool_services, tool_service):
            for imported in imported_module_names(Path(module.__file__)):
                self.assertFalse(imported.startswith("branespace.data_layer"), imported)
                self.assertFalse(imported.startswith("branespace.app.runtime.storage"), imported)

    def test_local_identity_is_distinct_from_settings_history(self) -> None:
        local = _normalized_decision("150")
        self.assertIn("core-local v1 coordinate retains its revision slot as null", local)
        self.assertIn("ordinary settings save therefore preserves that identity", local)
        self.assertIn(
            "For external authorities the host compares all fields", _normalized_decision("154")
        )
        for number in ("150", "154"):
            self.assertIn("2026-10-04", markdown_section(_read_adr(number), "Status"))

    def test_generic_core_and_shell_implementation_has_no_domain_vocabulary(self) -> None:
        roots = (
            REPOSITORY_ROOT / "branespace/kernel",
            REPOSITORY_ROOT
            / "branespace/plugin_api/contracts/spatial/semantic_record_neighborhood_rank_v1.py",
            REPOSITORY_ROOT / "branespace/app/services/extensions/domain_records",
            REPOSITORY_ROOT / "branespace/app/server/features/extensions/domain_records",
            REPOSITORY_ROOT / "branespace/data_layer/sqlite/extensions/domain_records",
            REPOSITORY_ROOT / "branespace/surfaces/http/features/extensions/domain_records",
            REPOSITORY_ROOT / "branespace/app/services/relevance/record_neighborhoods",
            REPOSITORY_ROOT
            / "branespace/app/server/features/spatial_semantic_record_neighborhoods",
            REPOSITORY_ROOT
            / "branespace/surfaces/http/features/relevance/spatial_semantic_record_neighborhoods",
            REPOSITORY_ROOT / "branespace/kernel/domain/extensions/plugin_views.py",
            REPOSITORY_ROOT / "branespace/app/services/extensions/views",
            REPOSITORY_ROOT / "branespace/app/server/features/extensions/plugin_views",
            REPOSITORY_ROOT / "branespace/surfaces/http/features/extensions/plugin_views",
            REPOSITORY_ROOT / "shell/web/src/bridge/records/domainRecordClient.ts",
            REPOSITORY_ROOT / "shell/web/src/bridge/records/domainRecordContractValidation.ts",
            REPOSITORY_ROOT / "shell/web/src/bridge/relevance/spatialSemanticRecordClient.ts",
            REPOSITORY_ROOT / "shell/web/src/bridge/plugins/pluginViewClient.ts",
            REPOSITORY_ROOT / "shell/web/src/contracts/records/domainRecords.ts",
            REPOSITORY_ROOT / "shell/web/src/contracts/plugins/pluginViews.ts",
            REPOSITORY_ROOT / "shell/web/src/host/pluginViews",
            REPOSITORY_ROOT / "shell/web/src/modules/spatial/records",
            REPOSITORY_ROOT / "shell/web/src/modules/spatial/presentation",
            REPOSITORY_ROOT / "shell/web/src/modules/spatial/workspace",
            REPOSITORY_ROOT / "shell/web/src/modules/spatial/scene/semantics",
            REPOSITORY_ROOT / "shell/web/src/modules/spatial/scene/conversation",
        )
        for root in roots:
            self.assertTrue(root.exists(), f"Missing guarded implementation path: {root}")
        implementation_files = tuple(
            sorted(
                path
                for root in roots
                for path in (root.rglob("*") if root.is_dir() else (root,))
                if path.is_file()
                and path.suffix in {".py", ".ts", ".tsx"}
                and ".test." not in path.name
            )
        )
        self.assertTrue(implementation_files)
        domain_vocabulary = re.compile(
            r"\b(?:crm|contacts?|supabase|postgrest|salesforce|hubspot)\b"
            r"|service[_ -]?role|primary_account_id|primary_contact_id"
            r"|amount_cents|probability_percent",
            re.IGNORECASE,
        )
        for path in implementation_files:
            with self.subTest(path=path.relative_to(REPOSITORY_ROOT)):
                self.assertIsNone(domain_vocabulary.search(path.read_text(encoding="utf-8")))

    def test_boundaries_are_accepted_with_exact_reciprocal_amendments(self) -> None:
        expected_targets = {
            "150": {"004", "064"},
            "151": {"140"},
            "152": {"064", "149"},
            "154": {"004", "013", "064", "074", "150", "151", "153"},
            "158": {"004", "013", "064", "150", "154", "156"},
        }
        expected_dates = {
            "150": "2026-08-29",
            "151": "2026-08-29",
            "152": "2026-08-29",
            "154": "2026-08-31",
            "158": "2026-09-04",
        }
        records = {number: contents for number, _, contents in adr_records()}

        for number, targets in expected_targets.items():
            with self.subTest(number=number):
                adr = _read_adr(number)
                self.assertEqual(adr_status(adr), "Accepted")
                self.assertEqual(adr_declared_amendment_targets(adr), targets)

            for target in targets:
                with self.subTest(number=number, reciprocal_target=target):
                    target_status = markdown_section(records[target], "Status")
                    self.assertIn(
                        f"Amended by ADR-{number} on {expected_dates[number]}",
                        target_status,
                    )

    def test_register_names_each_domain_record_boundary(self) -> None:
        register = (ADR_DIRECTORY / "README.md").read_text(encoding="utf-8")
        spine_numbers = set(
            re.findall(r"\bADR-(\d{3})\b", markdown_section(register, "Current Decision Spine"))
        )

        self.assertTrue({"150", "151", "152", "154", "158"} <= spine_numbers)

    def test_manifest_families_are_exact_inert_and_domain_neutral(self) -> None:
        decisions = {number: _normalized_decision(number) for number in ADR_FILES}

        self.assertIn(
            "`plugin.json` gains one optional top-level family: ```text domain_record_types ```",
            decisions["150"],
        )
        self.assertIn(
            "generic only across exact activated `domain_record_types` declarations",
            decisions["151"],
        )
        self.assertIn(
            "one optional inert manifest family named `domain_record_presentations`",
            decisions["152"],
        )
        self.assertIn(
            "one optional, provider-neutral **domain-record authority** declaration",
            decisions["154"],
        )
        self.assertIn(
            "The selected mode governs every `domain_record_types` declaration",
            decisions["154"],
        )
        self.assertIn(
            "Schema validation is host execution of inert activated data, "
            "not execution of plugin code.",
            decisions["150"],
        )
        self.assertIn(
            "An absent optional summary or semantic leaf contributes no text",
            decisions["150"],
        )
        self.assertIn(
            "It is source data, not executable UI, authority, a route, or a provider handler.",
            decisions["152"],
        )
        self.assertIn(
            "`email`, `tel`, `multiline_text`, `select`, `tags`, `integer`, or `record_reference`",
            decisions["152"],
        )
        self.assertIn(
            "it neither infers a target from the field name nor performs an implicit join",
            decisions["152"],
        )
        self.assertIn("It contains no domain-specific column", decisions["150"])
        self.assertIn(
            "it contains no plugin, record-type, or field-name branch",
            decisions["151"],
        )
        self.assertIn("Core does not guess a form from field names", decisions["152"])

        domain_vocabulary = re.compile(
            r"\b(?:crm|contacts?)\b|\b(?:company|deal|pipeline)_(?:id|name|stage)\b",
            re.IGNORECASE,
        )
        for number, decision in decisions.items():
            with self.subTest(number=number):
                self.assertIsNone(domain_vocabulary.search(decision))

    def test_writer_frontend_and_model_context_authority_remain_excluded(self) -> None:
        required_exclusions = {
            "150": (
                "No plugin runtime handler directly performs or owns a canonical record mutation.",
                "only prepared same-plugin operations",
                "The SDK exposes neither storage nor a general capability invoker",
                "transaction writer in plugin runtime context",
                "model or Agent context",
                "plugin-supplied frontend code",
            ),
            "151": (
                "The projection never supplies model or Agent context.",
                "no plugin-supplied DOM, frontend bytes, same-realm code",
            ),
            "152": (
                "no plugin-authored JavaScript, TypeScript, WebAssembly",
                "no model or Agent context",
                "the declaration never receives a bearer, generic HTTP client, route string, "
                "capability invoker, plugin runtime object, database handle",
            ),
            "154": (
                "version-only contract update",
                "retain the identical settings document",
                "verified runtime artifact inventory",
                "an old external grant never authorizes the new release.",
                "It does not persist a remote record document",
                "no local/remote sync",
                "it receives no provider, connection, secret, grant, cursor interior",
            ),
        }

        for number, clauses in required_exclusions.items():
            decision = _normalized_decision(number)
            for clause in clauses:
                with self.subTest(number=number, clause=clause):
                    self.assertIn(clause, decision)

    def test_plugin_local_authority_is_connectionless_bounded_and_honestly_deferred(
        self,
    ) -> None:
        adr = _read_adr("158")
        decision = _normalized_decision("158")

        self.assertLessEqual(len(adr.splitlines()), 300)
        self.assertNotIn("Normative companion:", markdown_section(adr, "Status"))
        for clause in (
            "kind = core_local | plugin_local_provider | external_provider",
            "Exactly one mode is local",
            "Provider ids are unique across provider-backed modes",
            "domain.records.plugin_local_authority.v1",
            "domain.records.plugin_local_authority_scope.v1",
            "domain.records.plugin_local_authority.provider_context.v1",
            "domain.records.plugin_local_authority.database_transaction.v1",
            "branespace.plugin_api.runtime.domain_records.plugin_local_authority_v1",
            "branespace.plugin_api.runtime.relevance.plugin_local_query_v1",
            "data egress class local_process",
            "default_without_record",
            "requires `connection_type_id` exactly when its authority is external",
            "Every record identity is qualified by its authority coordinate",
            "nonmutating `inspect_action`, serialized against writers",
            "plugin-local record dispatch and ready plugin-local authority-local relevance "
            "are unavailable",
            "provider needing a persistent authority-local index remains unavailable",
            "admitted eligibility identities, not exposed or implemented leaves",
            "no generic plugin database",
            "no Core-local or remote fallback",
        ):
            with self.subTest(clause=clause):
                self.assertIn(clause, decision)

    def test_expected_authority_guards_source_identity_without_selecting_a_dataset(self) -> None:
        for number in ("150", "154"):
            decision = _normalized_decision(number)
            for clause in (
                "`expected_authority`",
                "`mode_id`",
                "`settings_revision`",
                "`scope_digest`",
            ):
                with self.subTest(number=number, clause=clause):
                    self.assertIn(clause, decision)
        decision = _normalized_decision("154")
        for clause in (
            "all fields with the actual sealed dispatch route before provider entry",
            "never a way to choose a mode, connection or old dataset",
            "scope digest detects connection replacement",
            "guard remains host-private for installed views",
            "public provider-contract bytes remain unchanged",
        ):
            with self.subTest(clause=clause):
                self.assertIn(clause, decision)


if __name__ == "__main__":
    unittest.main()
