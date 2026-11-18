from __future__ import annotations

import re
import unittest

from tests.support.architecture.adr_corpus import (
    ADR_DIRECTORY,
    adr_declared_amendment_targets,
    adr_records,
    adr_status,
    markdown_section,
)

ADR_FILE = (
    ADR_DIRECTORY
    / "decisions/relevance/ADR-155-query-scoped-whole-conversation-semantic-snapshot-and-cursor-pagination-boundary.md"
)
AMENDMENT_TARGETS = {"004", "140", "151", "154"}
RELEVANCE_ADR_FILES = {
    "156": ADR_DIRECTORY
    / "decisions/relevance/ADR-156-authority-affine-relevance-providers-and-federated-retrieval-boundary.md",
    "157": ADR_DIRECTORY
    / "decisions/relevance/ADR-157-multimodal-semantic-material-and-embedding-authority-boundary.md",
    "161": ADR_DIRECTORY
    / "decisions/relevance/ADR-161-durable-relevance-projection-maintenance-authority-boundary.md",
}
RELEVANCE_AMENDMENT_TARGETS = {
    "156": {"004", "064", "140", "151", "154", "155"},
    "157": {"004", "079", "121", "140", "155"},
    "161": {"013", "118", "121", "156", "157", "158"},
}


def _normalized_relevance_decision(number: str) -> str:
    return " ".join(
        markdown_section(
            RELEVANCE_ADR_FILES[number].read_text(encoding="utf-8"),
            "Decision",
        ).split()
    )


class AcceptedSemanticSnapshotAdrTests(unittest.TestCase):
    def test_cosine_presentation_amendment_retains_owner_and_ranking_boundaries(self) -> None:
        decision = _normalized_relevance_decision("156")
        for clause in (
            "metric: cosine_similarity",
            "`[-1, 1]`",
            "score_details",
            "original provider contribution, never the fused rank",
            "preserving provider and federation order",
            "any contribution is unqualified",
            "not cross-provider normalization",
            "does not imply latest-prompt-only relevance",
        ):
            self.assertIn(clause, decision)
        self.assertIn("2026-09-27", markdown_section(ADR_FILE.read_text(), "Status"))

    def test_adr_is_accepted_bounded_and_reciprocal(self) -> None:
        adr = ADR_FILE.read_text(encoding="utf-8")
        records = {number: contents for number, _, contents in adr_records()}

        self.assertEqual(adr_status(adr), "Accepted")
        self.assertEqual(adr_declared_amendment_targets(adr), AMENDMENT_TARGETS)
        self.assertNotIn("Normative companion:", markdown_section(adr, "Status"))
        self.assertLessEqual(len(adr.splitlines()), 300)

        for target in AMENDMENT_TARGETS:
            with self.subTest(target=target):
                self.assertIn(
                    "Amended by ADR-155 on 2026-08-31",
                    markdown_section(records[target], "Status"),
                )
        self.assertNotIn(
            "Amended by ADR-155",
            markdown_section(records["143"], "Status"),
        )

    def test_contracts_streaming_state_and_pagination_are_exact(self) -> None:
        decision = " ".join(
            markdown_section(ADR_FILE.read_text(encoding="utf-8"), "Decision").split()
        )
        required_clauses = (
            "spatial.semantic_neighborhood.rank.v2",
            "spatial.semantic_neighborhood.rank.request.v2",
            "spatial.semantic_neighborhood.rank.response.v2",
            "spatial.semantic_neighborhood.v2",
            "spatial.semantic_record_neighborhood.rank.v2",
            "spatial.semantic_record_neighborhood.rank.request.v2",
            "spatial.semantic_record_neighborhood.rank.response.v2",
            "spatial.semantic_record_neighborhood.v2",
            "remain immutable and live for their existing callers",
            "enumerates every eligible object-backed text message",
            "at most sixteen messages and 64 KiB",
            "newest-turn, message-count, or whole-focus byte cutoff",
            "Every eligible message must be acknowledged exactly once",
            "Each lane owns a distinct provider snapshot",
            "open -> accumulating -> ready -> closed",
            "Provider snapshot state is memory-only, bounded, and disposable",
            "no durable table, file, object, event, brane, relation, Job, checkpoint",
            "at-most-256-message candidate universe",
            "at-most-256-record current universe",
            "provider-authored diversified order",
            "must preserve v2 rank",
            "contains at most the admitted 256 targets",
            "`page_size` from one through twenty-four",
            "authority-verified `no-store` POST body",
            "provider and plugin release, runtime artifact, v2 contract and digest",
            "focus session and watermark, candidate or composite authority watermark",
            "fails closed without provider invocation, fallback, offset scan",
            "there is no private deletion or rebuild queue",
            "bounded **Load more** interaction",
        )
        for clause in required_clauses:
            with self.subTest(clause=clause):
                self.assertIn(clause, decision)

        self.assertNotIn("duplicate source", decision)
        self.assertNotIn("infinite scrolling", decision)
        self.assertNotIn("durable semantic index is admitted", decision)

    def test_register_spine_and_numbering_are_current(self) -> None:
        register = (ADR_DIRECTORY / "README.md").read_text(encoding="utf-8")
        legacy_map = (ADR_DIRECTORY / "LEGACY-MAP.md").read_text(encoding="utf-8")
        spine = markdown_section(register, "Current Decision Spine")

        self.assertRegex(spine, re.compile(r"ADR-151\s*->\s*ADR-155"))
        self.assertRegex(spine, re.compile(r"ADR-143\s*->\s*ADR-155"))
        self.assertRegex(spine, re.compile(r"ADR-154\s*->\s*ADR-155"))
        self.assertRegex(spine, re.compile(r"ADR-148\s*->\s*ADR-155"))
        next_number = max(int(number) for number, _, _ in adr_records()) + 1
        self.assertIn(f"The next eligible number is `{next_number}`", " ".join(register.split()))
        self.assertIn(f"The next eligible number is `{next_number}`", " ".join(legacy_map.split()))


class AcceptedRelevanceAdrTests(unittest.TestCase):
    def test_automatic_local_retirement_is_bounded_and_preserves_authority(self) -> None:
        decision = _normalized_relevance_decision("161")
        for clause in (
            "automatically retire once per source since its last successful promotion",
            "same currently authorized embedding target",
            "fresh source, maintenance and model authority",
            "across restart and competing workers; target drift cannot reset it",
            "Repeated failure or external egress requires operator action",
            "Abandonment never resolves the prior effect's uncertainty",
            "Lost replies recover that receipt without materialization or embedding",
        ):
            self.assertIn(clause, decision)
        owner = " ".join(next(ADR_DIRECTORY.rglob("ADR-167-*.md")).read_text().split())
        self.assertIn("bounded automatic local recovery", owner)
        self.assertIn("does not settle or rewrite the historical model-effect outcome", owner)
        self.assertIn("ADR-161/167's owner-approved 2026-11-16 amendment",
                      (ADR_DIRECTORY / "README.md").read_text())

    def test_archival_fences_new_embedding_and_preserves_effect_history(self) -> None:
        adr = RELEVANCE_ADR_FILES["161"].read_text(encoding="utf-8")
        self.assertEqual(adr_status(adr), "Accepted")
        self.assertIn("2026-11-07 with owner approval", markdown_section(adr, "Status"))
        decision = _normalized_relevance_decision("161")
        for clause in (
            "new embedding dispatch of immutable message source material",
            "exact current semantic eligibility of every live message item",
            "alongside its live scoped access",
            "follows metadata, bookkeeping and other callbacks",
            "acknowledged read cleanup before provider entry",
            "Archival stops new calls; restoration permits fresh admission",
            "Tombstone-only cleanup retains its existing authority",
            "Already-sent effects keep their truthful outcomes and uncertainty without replay",
        ):
            self.assertIn(clause, decision)
        spine = markdown_section((ADR_DIRECTORY / "README.md").read_text(), "Current Decision Spine")
        self.assertIn("ADR-161's owner-approved 2026-11-07 amendment", spine)

    def test_live_no_entry_clarification_preserves_unknown_and_provider_tombstone(self) -> None:
        adr = RELEVANCE_ADR_FILES["161"].read_text(encoding="utf-8")
        self.assertEqual(adr_status(adr), "Accepted")
        self.assertIn("Clarified 2026-11-08", markdown_section(adr, "Status"))
        decision = _normalized_relevance_decision("161")
        for clause in (
            "confirmed read cleanup, settlement and worker retirement",
            "bookkeeping never reached provider entry",
            "recovery writer must bind that proof to the same operation",
            "exclude competing or late entry",
            "preserve the historical bookkeeping marker",
            "cannot be inferred from a failure code, reconstructed after restart",
            "used to rewrite an existing `effect_unresolved` terminal",
            "Lost commit, cleanup or retirement acknowledgement retains uncertainty",
        ):
            self.assertIn(clause, decision)
        spine = markdown_section((ADR_DIRECTORY / "README.md").read_text(), "Current Decision Spine")
        self.assertIn("ADR-161's 2026-11-08 clarification", spine)
        self.assertNotIn("Normative companion:", markdown_section(adr, "Status"))

    def test_adrs_are_accepted_bounded_and_reciprocal(self) -> None:
        records = {number: contents for number, _, contents in adr_records()}

        for number, targets in RELEVANCE_AMENDMENT_TARGETS.items():
            with self.subTest(number=number):
                adr = RELEVANCE_ADR_FILES[number].read_text(encoding="utf-8")
                self.assertEqual(adr_status(adr), "Accepted")
                self.assertEqual(adr_declared_amendment_targets(adr), targets)
                self.assertNotIn("Normative companion:", markdown_section(adr, "Status"))
                self.assertLessEqual(len(adr.splitlines()), 300)

            for target in targets:
                with self.subTest(number=number, reciprocal_target=target):
                    date = (
                        "2026-09-30"
                        if number == "161" and target in {"118", "121", "157"}
                        else "2026-09-04"
                    )
                    self.assertIn(
                        f"Amended by ADR-{number} on {date}",
                        markdown_section(records[target], "Status"),
                    )

    def test_relevance_contract_authority_and_federation_are_exact(self) -> None:
        adr = RELEVANCE_ADR_FILES["156"].read_text(encoding="utf-8")
        decision = _normalized_relevance_decision("156")
        status = markdown_section(adr, "Status")

        for dependency in ("010", "028", "034", "040", "074"):
            self.assertRegex(status, rf"\bADR-{dependency}\b")
        for clause in (
            "relevance.query.v1",
            "relevance.query.request.v1",
            "relevance.query.response.v1",
            "relevance.query.authority_scope.v1",
            "relevance.federation.v1",
            "semantic_facets, relevance_routes",
            "not_participating host_local_projection authority_local_provider",
            "host_vector",
            "authority_query",
            "recipient- and operation-scoped and non-bearer",
            "Raw scores may be merged only when every contributing result proves "
            "the exact same ranking-space",
            "`indexing`, `ready`, `degraded`, and `unavailable`",
            "`complete`, `partial`, or `lagging`",
            "never itself supplies Agent context",
        ):
            with self.subTest(clause=clause):
                self.assertIn(clause, decision)

    def test_multimodal_contract_is_additive_and_custody_bounded(self) -> None:
        decision = _normalized_relevance_decision("157")

        for clause in (
            "model.embed.multimodal.v1",
            "model.embed.semantics.multimodal.v1",
            "model.embed.request.multimodal.v1",
            "model.embed.response.multimodal.v1",
            "model.embed.multimodal.vector_space.v1",
            "model.embed.multimodal.binding.v1",
            "model.embed.multimodal.authority_scope.v1",
            "`model.embed.v1`",
            "`text` or `raster_image` input blocks",
            "raster_region",
            "Source plugins declare domain meaning and selectors; they do not submit "
            "arbitrary material instances or vectors",
            "host_local_projection",
            "authority_local_provider",
            "not_participating",
            "grants no content read",
        ):
            with self.subTest(clause=clause):
                self.assertIn(clause, decision)

    def test_projection_maintenance_ownership_is_exact(self) -> None:
        decision = _normalized_relevance_decision("161")

        for clause in (
            "Core owns durable maintenance Job, target generation, source checkpoint",
            "separately confirmed local-owner reindex command may create one exact durable maintenance Job",
            "saving settings, inspecting status, or choosing Later does not supply consent",
            "Confirmation is fenced to the inspected target and latest generation",
            "without interpreting plugin-specific fields",
            "The selected canonical authority/provider owns durable work",
            "Core owns none of those records",
            "relevance.projection.host_local.v1",
            "relevance.projection.host_local.planner.v1",
            "relevance.projection.host_local.worker.v1",
            "relevance.projection.host_local.provider_context.v1",
            "relevance.projection.host_local.database_maintenance.v1",
            "complete exact ordered semantic facet declaration set",
            "stable maintenance route is reusable across authorized consumers",
            "target generations are never reused and increase monotonically per "
            "`(source_authority_id, source_corpus_id, source_plugin_id, "
            "provider_plugin_id, provider_id)`",
            "across route, runtime, settings, privacy, tenant, and facet drift",
            "distinct source plugins sharing a corpus have independent sequences",
            "generic or exact `model.embed` grant do not authorize source-corpus traversal",
            "active exact maintenance grant",
            "unreadable grant registry fails closed",
            "exactly one `seed`, `apply`, or `finalize` operation",
            "terminal `not_committed`/`aborted` proof",
            "never redispatches that operation",
            "`outcome_unknown`/`effect_unresolved`",
            "source authority, corpus, and plugin across route or provider drift",
            "recovery context exposes no usable source accessor",
            "A validated completed receipt may advance the exact checkpoint",
            "then stops without opening another operation",
            "optional exact currently Core-promoted base generation",
            "same exact relevance provider release and runtime as the route",
            "neither the `relevance.query.v1` handler nor a generic capability contract",
            "one synchronous pure `(request, context)` callable",
            "it is host-private, not a capability",
            "`select_embedding_target` receives the exact route, Core-chosen generation",
            "selects exactly one supplied identity",
            "`describe_ranking` receives the same fences plus the selection digest",
            "separate exact `model.embed` grant",
            "sealed `source_item_upper_bound`",
            "construction-only evidence is never persisted",
            "`revalidate_ranking` proves that fresh settings continue to admit the exact promoted descriptor recipe",
            "not a same-space substitute",
            "neither receives the size bound, reruns the size-dependent construction choice",
            "Fresh maintenance plan resolution recounts and redescribes",
            "query corpus-revision fences staleness and never starts maintenance",
            "selected embedding-target and resolved embedding-binding digests",
            "vector-space equality alone cannot prove an unchanged target or binding",
            "grant denial",
            "Branespace clients never independently scan, mirror, queue, or rebuild",
            "relevance.projection.plugin_local.worker.v1",
            "relevance.projection.plugin_local.provider_context.v1",
            "relevance.projection.plugin_local.database_maintenance.v1",
            "Core creates no Job, lease, checkpoint, generation, or success fact",
            "A query cannot claim work, advance a checkpoint, repair an index",
            "Ordinary source mutation never waits for embedding",
        ):
            with self.subTest(clause=clause):
                self.assertIn(clause, decision)

        self.assertNotIn("Core selects HNSW", decision)
        self.assertNotIn("remote corpus mirror", decision)

    def test_completed_projection_reuse_preserves_authority_and_history(self) -> None:
        decision = _normalized_relevance_decision("161")
        for clause in (
            "Release or business-logic byte changes alone do not require re-embedding",
            "exact promoted, ready, complete base with no in-flight operation",
            "same source authority, corpus, provider identities, privacy and tenant semantics",
            "ordered facets, materialization recipe, vector semantics and ranking recipe",
            "Canonical Job authorization and the promoted record prove historical source "
            "and relevance-owner coordinates",
            "Current runtime integrity remains verified",
            "verify successful embedding activation provenance and current/historical stages",
            "unchanged non-release authority facts",
            "dropping privacy or tenant commitments is forbidden",
            "Model identity or dimensions alone is insufficient",
            "all other semantic leaves must agree",
            "Current pure recipe revalidation must accept the exact retained ranking descriptor",
            "without corpus scans or model calls",
            "typed incompatibility only after response, target, space and generation validation",
            "exceptions or malformed responses prove no recipe change",
            "For a Core-local source, settings revision alone is not a semantic change",
            "Canonical Job creation and settings events prove its historical revision or absence",
            "agree with the current settings projection",
            "historical authority, privacy and tenant digests exactly for the same current "
            "Core-local mode, source and corpus",
            "Facets, materialization, embedding and ranking semantics still need the proof above",
            "never remote/local fallback, copying or synchronization",
            "Current settings still fence authority and require the fresh Job and grants below",
            "Same-route queries may use that exact promoted generation",
            "fresh current-route Job and generation, seeded model-free",
            "provider must validate the sealed handoff and its stored format",
            "only unchanged exact material vectors are reused",
            "Later source revisions are applied before normal coverage and promotion checks",
            "Historical Jobs, authorizations, receipts, descriptors and generation coordinates remain immutable",
            "no vector or old runtime is relabeled or revived",
            "Compatibility supplies no authority",
            "current source, query, maintenance and model grants",
            "New Jobs snapshot current authority; revoked grants never revive",
            "Inspection and queries start no maintenance",
            "Unfinished or uncertain work retains exact recovery custody",
            "cannot become a reuse base or escape quarantine through a release change",
            "Proved semantic, facet, materialization, dataset or ranking changes require the existing rebuild path",
            "unavailable proof means unavailable, not proof that rebuilding is necessary",
            "Authority-local owners retain their own maintenance",
        ):
            with self.subTest(clause=clause):
                self.assertIn(clause, decision)

    def test_reuse_amendment_keeps_contracts_and_precedence_distinct(self) -> None:
        records = {number: contents for number, _, contents in adr_records()}
        for number in ("118", "121", "156", "157"):
            with self.subTest(number=number):
                self.assertIn(
                    "Amended by ADR-161 on 2026-09-30",
                    markdown_section(records[number], "Status"),
                )
        self.assertIn(
            "In-place amended on 2026-09-30 with owner approval",
            markdown_section(records["161"], "Status"),
        )
        self.assertIn(
            "In-place amended on 2026-10-01 with owner approval",
            markdown_section(records["161"], "Status"),
        )
        self.assertIn(
            "Amended by ADR-161 on 2026-10-01",
            markdown_section(records["156"], "Status"),
        )
        multimodal = _normalized_relevance_decision("157")
        for clause in (
            "substituting only its verified artifact leaf",
            "Every other leaf, including modalities, alignment and purpose-specific preprocessing, must agree",
            "Text proof never authorizes multimodal use",
            "Current bindings and grants remain separate",
            "Vectors are never relabeled",
        ):
            self.assertIn(clause, multimodal)
        register = (ADR_DIRECTORY / "README.md").read_text(encoding="utf-8")
        spine = " ".join(markdown_section(register, "Current Decision Spine").split())
        self.assertIn("ADR-161's owner-approved 2026-09-30 amendment", spine)
        self.assertIn("coordinated with ADR-118/121/156/157", spine)
        self.assertIn("unavailable proof is not evidence of required reindexing", spine)
        self.assertIn("No new ADR, companion, vector relabeling", spine)
        self.assertIn(
            "owner-approved 2026-10-01 amendment admits proved semantically neutral source-settings",
            spine,
        )
        self.assertIn("current grants and a fresh route Job remain mandatory", spine)

    def test_facade_register_and_numbering_are_current(self) -> None:
        facade = (
            ADR_DIRECTORY / "decisions/substrate/ADR-004-plugin-communication-is-kernel-mediated.md"
        ).read_text(encoding="utf-8")
        register = (ADR_DIRECTORY / "README.md").read_text(encoding="utf-8")
        legacy = (ADR_DIRECTORY / "LEGACY-MAP.md").read_text(encoding="utf-8")
        spine = markdown_section(register, "Current Decision Spine")

        for leaf in (
            "branespace.plugin_api.contracts.relevance.query_v1",
            "branespace.plugin_api.contracts.models.embed_multimodal_v1",
        ):
            self.assertIn(leaf, facade)
        self.assertIn("sixteen leaves above", facade)
        self.assertRegex(spine, re.compile(r"ADR-156\s*->\s*ADR-157"))
        self.assertRegex(spine, re.compile(r"ADR-158\s*->\s*ADR-161"))
        self.assertIn(
            "relevance.projection.host_local.planner.v1",
            RELEVANCE_ADR_FILES["161"].read_text(encoding="utf-8"),
        )
        self.assertIn("host-private pure planner", " ".join(register.split()))
        next_number = max(int(number) for number, _, _ in adr_records()) + 1
        self.assertIn(f"The next eligible number is `{next_number}`", " ".join(register.split()))
        self.assertIn(f"The next eligible number is `{next_number}`", " ".join(legacy.split()))

    def test_unstarted_operation_closure_requires_complete_history_and_late_entry_fence(
        self,
    ) -> None:
        adr = RELEVANCE_ADR_FILES["161"].read_text(encoding="utf-8")
        decision = _normalized_relevance_decision("161")
        self.assertIn("2026-09-27 with owner approval", markdown_section(adr, "Status"))
        for clause in (
            "exact current operation never crossed model dispatch",
            "every earlier dispatch in the building generation has an exact completed receipt",
            "no unresolved operation or effect remains",
            "atomically persists a terminal tombstone",
            "excludes late execution or model entry for that exact operation",
            "absence of an operation row alone is not proof",
            "preserves earlier completed receipts, history, and checkpoint",
            "never advances the checkpoint for the unstarted operation",
            "never redispatches that operation",
            "Successors require fresh identities and current maintenance and model grants",
            "a fresh authorized generation may recompute previously confirmed embedding work",
            "permits no replay of the closed operation or an uncertain effect",
            "revives no revoked grant",
            "missing or inconsistent dispatch or receipt evidence fails closed",
        ):
            with self.subTest(clause=clause):
                self.assertIn(clause, decision)
        self.assertNotIn("entire building generation never crossed model dispatch", decision)
        register = (ADR_DIRECTORY / "README.md").read_text(encoding="utf-8")
        spine = " ".join(markdown_section(register, "Current Decision Spine").split())
        self.assertIn("ADR-161's owner-approved 2026-09-27 amendment", spine)
        self.assertIn(
            "An atomic terminal tombstone excludes late entry before proof is returned", spine
        )
        security = " ".join((ADR_DIRECTORY.parents[1] / ".github/SECURITY.md").read_text().split())
        self.assertIn("Missing durable evidence is not proof of absence", security)
        self.assertIn("never replay the closed operation or revive a revoked grant", security)


if __name__ == "__main__":
    unittest.main()
