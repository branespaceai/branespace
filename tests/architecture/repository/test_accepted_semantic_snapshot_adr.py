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
    "161": {"013", "156", "158"},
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
            "metric: cosine_similarity", "`[-1, 1]`", "score_details",
            "original provider contribution, never the fused rank",
            "preserving provider and federation order",
            "any contribution is unqualified", "not cross-provider normalization",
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
                    self.assertIn(
                        f"Amended by ADR-{number} on 2026-09-04",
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


if __name__ == "__main__":
    unittest.main()
