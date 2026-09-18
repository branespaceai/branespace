from __future__ import annotations

import unittest
from dataclasses import replace

from branespace.kernel.domain.extensions.plugins import (
    PluginLifecycleRecord,
    PluginLifecycleState,
    PluginManifest,
)
from branespace.kernel.domain.extensions.relevance_declarations import (
    MAX_ACTIVATED_RELEVANCE_CATALOG_BYTES,
    MAX_ACTIVATED_RELEVANCE_SOURCES,
    MAX_ACTIVATION_LIFECYCLE_REVISION,
    activated_relevance_source_catalog_bytes,
    activated_relevance_source_catalog_entry_value,
)
from branespace.kernel.services.extensions.plugins.activation import (
    PluginActivationStatus,
    activation_declaration_catalog_capacity_exceeded,
    manifest_contract_digest,
)
from branespace.kernel.services.extensions.plugins.activation_preflight import (
    ActivationManifestCandidate,
)


class PluginActivationRelevanceCapacityTests(unittest.TestCase):
    def test_preflight_enforces_relevance_source_count_at_exact_boundary(self) -> None:
        base = relevance_manifest("fixture.relevance.source")
        manifests = tuple(
            replace(
                base,
                id=f"fixture.relevance.source_{index}",
                name=f"Relevance source {index}",
            )
            for index in range(MAX_ACTIVATED_RELEVANCE_SOURCES + 1)
        )

        self.assertFalse(capacity_exceeded(manifests[:MAX_ACTIVATED_RELEVANCE_SOURCES]))
        self.assertTrue(capacity_exceeded(manifests))

    def test_preflight_enforces_exact_relevance_catalog_byte_projection(self) -> None:
        base = relevance_manifest("fixture.relevance.padded", padded=True)
        manifests = tuple(
            replace(
                base,
                id=f"fixture.relevance.padded_{index}",
                name=f"Padded relevance source {index}",
            )
            for index in range(48)
        )
        first_over = next(
            count
            for count in range(1, len(manifests) + 1)
            if projected_catalog_size(manifests[:count]) > MAX_ACTIVATED_RELEVANCE_CATALOG_BYTES
        )
        admitted = manifests[: first_over - 1]
        rejected = manifests[:first_over]

        self.assertGreater(len(admitted), 0)
        self.assertFalse(capacity_exceeded(admitted))
        self.assertTrue(capacity_exceeded(rejected))

    def test_max_sequence_projection_cannot_admit_a_larger_real_catalog(self) -> None:
        base = relevance_manifest("fixture.relevance.sequence", padded=True)
        manifests = tuple(
            replace(
                base,
                id=f"fixture.relevance.sequence_{index}",
                name=f"Sequence relevance source {index}",
            )
            for index in range(48)
        )
        admitted_count = (
            next(
                count
                for count in range(1, len(manifests) + 1)
                if projected_catalog_size(manifests[:count]) > MAX_ACTIVATED_RELEVANCE_CATALOG_BYTES
            )
            - 1
        )
        admitted = manifests[:admitted_count]
        projected_entries = projected_entries_for(admitted)
        actual_entries = (
            *projected_entries[:-1],
            source_entry(admitted[-1], activation_lifecycle_revision=admitted_count),
        )

        self.assertFalse(capacity_exceeded(admitted))
        self.assertLessEqual(
            len(activated_relevance_source_catalog_bytes(actual_entries)),
            len(activated_relevance_source_catalog_bytes(projected_entries)),
        )
        self.assertLessEqual(
            len(activated_relevance_source_catalog_bytes(actual_entries)),
            MAX_ACTIVATED_RELEVANCE_CATALOG_BYTES,
        )


def capacity_exceeded(manifests: tuple[PluginManifest, ...]) -> bool:
    if not manifests:
        raise AssertionError("capacity fixture requires a candidate")
    incumbents = manifests[:-1]
    candidate = manifests[-1]
    lifecycle_records = tuple(lifecycle_record(manifest) for manifest in manifests)
    activation_candidates = tuple(
        ActivationManifestCandidate(
            plugin_id=manifest.id,
            manifest_path=lifecycle_record(manifest).manifest_path,
            manifest=manifest,
        )
        for manifest in manifests
    )
    statuses = {
        manifest.id: PluginActivationStatus(
            plugin_id=manifest.id,
            activated=True,
            version=manifest.version,
            manifest_path=lifecycle_record(manifest).manifest_path,
            manifest_digest=manifest_contract_digest(manifest),
            event_id=f"event-{index + 1}",
            event_sequence=index + 1,
        )
        for index, manifest in enumerate(incumbents)
    }
    return activation_declaration_catalog_capacity_exceeded(
        lifecycle_records=lifecycle_records,
        activation_candidates=activation_candidates,
        activation_statuses=statuses,
        candidate_plugin_id=candidate.id,
        candidate_manifest=candidate,
    )


def projected_catalog_size(manifests: tuple[PluginManifest, ...]) -> int:
    return len(activated_relevance_source_catalog_bytes(projected_entries_for(manifests)))


def projected_entries_for(
    manifests: tuple[PluginManifest, ...],
) -> tuple[dict[str, object], ...]:
    return tuple(
        source_entry(
            manifest,
            activation_lifecycle_revision=(
                MAX_ACTIVATION_LIFECYCLE_REVISION if index == len(manifests) - 1 else index + 1
            ),
        )
        for index, manifest in enumerate(manifests)
    )


def source_entry(
    manifest: PluginManifest,
    *,
    activation_lifecycle_revision: int,
) -> dict[str, object]:
    return activated_relevance_source_catalog_entry_value(
        source_plugin_id=manifest.id,
        source_plugin_version=manifest.version,
        source_manifest_digest=manifest_contract_digest(manifest),
        source_runtime_artifact_revision=None,
        activation_lifecycle_revision=activation_lifecycle_revision,
        semantic_facets=manifest.semantic_facets,
        relevance_routes=manifest.relevance_routes,
        authority=manifest.domain_record_authority,
    )


def lifecycle_record(manifest: PluginManifest) -> PluginLifecycleRecord:
    return PluginLifecycleRecord(
        plugin_id=manifest.id,
        name=manifest.name,
        version=manifest.version,
        state=PluginLifecycleState.ENABLED,
        source_root="/fixture/plugins",
        manifest_path=f"/fixture/plugins/{manifest.id}/plugin.json",
        installed_at="2026-09-04T00:00:00.000Z",
        updated_at="2026-09-04T00:00:00.000Z",
    )


def relevance_manifest(plugin_id: str, *, padded: bool = False) -> PluginManifest:
    identifier_stem = "fixture." + ("x" * 220 if padded else "record")
    stable_brane_type = f"{identifier_stem}.stable"
    version_brane_type = f"{identifier_stem}.version"
    has_version_relation_type = f"{identifier_stem}.has_version"
    presentable_source_relation_type = f"{identifier_stem}.presented_by"
    recipe_id = f"{identifier_stem}.recipe.v1"
    facet_count = 64 if padded else 1
    selector = "/" + ("s" * 511 if padded else "semantic_text")
    return PluginManifest.from_mapping(
        {
            "id": plugin_id,
            "name": plugin_id,
            "version": "0.1.0",
            "type": "feature",
            "entrypoints": {},
            "capabilities": {"provides": [], "requires": []},
            "brane_types": [stable_brane_type, version_brane_type],
            "relation_types": [
                has_version_relation_type,
                presentable_source_relation_type,
            ],
            "event_types": [],
            "projections": [],
            "streams": [],
            "migrations": [],
            "settings_schema": {},
            "semantic_facets": [
                {
                    "facet_id": f"{identifier_stem}.facet_{index}",
                    "stable_brane_type": stable_brane_type,
                    "version_brane_type": version_brane_type,
                    "has_version_relation_type": has_version_relation_type,
                    "material_kind": "text",
                    "material_selector": selector,
                    "representation_recipe_id": recipe_id,
                    "presentable_source_relation_type": presentable_source_relation_type,
                }
                for index in range(facet_count)
            ],
            "relevance_routes": [
                {
                    "authority_mode_id": "local",
                    "kind": "host_local_projection",
                }
            ],
        }
    )


if __name__ == "__main__":
    unittest.main()
