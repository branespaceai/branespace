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
from branespace.kernel.domain.relevance.query_v1 import RELEVANCE_QUERY_CAPABILITY_NAME
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.services.extensions.plugins.activation import (
    PluginActivationStatus,
    activation_declaration_catalog_capacity_exceeded,
    manifest_contract_digest,
)
from branespace.kernel.services.extensions.plugins.activation_preflight import (
    ActivationManifestCandidate,
)
from branespace.kernel.services.extensions.plugins.declaration_identity_history import (
    RELEVANCE_ROUTE_DECLARATION_SET_DIGEST_FIELD,
    SEMANTIC_FACET_DECLARATION_SET_DIGEST_FIELD,
    DeclarationIdentityHistoryError,
    activation_declaration_identity_drifted,
    activation_declaration_identity_payload,
)


class PluginActivationRelevanceCapacityTests(unittest.TestCase):
    def test_preflight_enforces_relevance_source_count_at_exact_boundary(self) -> None:
        base = relevance_manifest("fixture.relevance.source")
        manifests = tuple(
            replace(base, id=f"fixture.relevance.source_{i}", name=f"Relevance source {i}")
            for i in range(MAX_ACTIVATED_RELEVANCE_SOURCES + 1)
        )
        self.assertFalse(capacity_exceeded(manifests[:MAX_ACTIVATED_RELEVANCE_SOURCES]))
        self.assertTrue(capacity_exceeded(manifests))

    def test_preflight_enforces_exact_relevance_catalog_byte_projection(self) -> None:
        base = relevance_manifest("fixture.relevance.padded", padded=True)
        manifests = tuple(
            replace(base, id=f"fixture.relevance.padded_{i}", name=f"Padded relevance source {i}")
            for i in range(48)
        )
        first_over = next(
            count
            for count in range(1, len(manifests) + 1)
            if projected_catalog_size(manifests[:count]) > MAX_ACTIVATED_RELEVANCE_CATALOG_BYTES
        )
        admitted = manifests[: first_over - 1]
        self.assertGreater(len(admitted), 0)
        self.assertFalse(capacity_exceeded(admitted))
        self.assertTrue(capacity_exceeded(manifests[:first_over]))

    def test_max_sequence_projection_cannot_admit_a_larger_real_catalog(self) -> None:
        base = relevance_manifest("fixture.relevance.sequence", padded=True)
        manifests = tuple(
            replace(
                base, id=f"fixture.relevance.sequence_{i}", name=f"Sequence relevance source {i}"
            )
            for i in range(48)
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


class PluginActivationRelevanceIdentityHistoryTests(unittest.TestCase):
    def test_same_release_cannot_add_change_or_remove_relevance_declarations(self) -> None:
        absent = relevance_manifest("fixture.relevance.history", include_relevance=False)
        declared = relevance_manifest("fixture.relevance.history")
        changed_facet = relevance_manifest(
            "fixture.relevance.history", recipe_id="fixture.record.recipe.v2"
        )
        changed_route = relevance_manifest(
            "fixture.relevance.history", route_kind="not_participating"
        )
        for historical, proposed, label in (
            (activation_event(absent), declared, "add"),
            (activation_event(declared), absent, "remove"),
            (activation_event(declared), changed_facet, "change facet"),
            (activation_event(declared), changed_route, "change route"),
        ):
            with self.subTest(change=label):
                self.assertTrue(
                    activation_declaration_identity_drifted(events=(historical,), manifest=proposed)
                )

    def test_new_release_may_change_relevance_declarations(self) -> None:
        historical = activation_event(relevance_manifest("fixture.relevance.history"))
        proposed = replace(
            relevance_manifest("fixture.relevance.history", route_kind="not_participating"),
            version="0.2.0",
        )
        self.assertFalse(
            activation_declaration_identity_drifted(events=(historical,), manifest=proposed)
        )

    def test_historical_relevance_identity_must_contain_both_set_digests(self) -> None:
        manifest = relevance_manifest("fixture.relevance.history")
        payload = activation_declaration_identity_payload(manifest)
        for missing in (
            SEMANTIC_FACET_DECLARATION_SET_DIGEST_FIELD,
            RELEVANCE_ROUTE_DECLARATION_SET_DIGEST_FIELD,
        ):
            incomplete = activation_event(
                manifest,
                identity_payload={key: value for key, value in payload.items() if key != missing},
            )
            with (
                self.subTest(missing=missing),
                self.assertRaisesRegex(DeclarationIdentityHistoryError, "incomplete"),
            ):
                activation_declaration_identity_drifted(events=(incomplete,), manifest=manifest)


class RelevanceRuntimeArtifactManifestTests(unittest.TestCase):
    def test_relevance_query_provider_runtime_artifact_subset_is_supported(self) -> None:
        manifest = PluginManifest.from_mapping(
            {
                "id": "ai.branespace.fixture.runtime_artifacts",
                "name": "Relevance runtime artifact fixture",
                "version": "0.1.0",
                "type": "provider",
                "entrypoints": {"python": "runtime:register"},
                "capabilities": {
                    "provides": [{"name": RELEVANCE_QUERY_CAPABILITY_NAME, "risk_class": "high"}],
                    "requires": [],
                },
                "brane_types": [],
                "relation_types": [],
                "event_types": [],
                "projections": [],
                "streams": [],
                "migrations": [],
                "settings_schema": {},
                "runtime_artifacts": ["runtime.py"],
                "provider_runtime_artifacts": [
                    {
                        "provider_id": "ai.branespace.fixture.relevance",
                        "capability_name": RELEVANCE_QUERY_CAPABILITY_NAME,
                        "artifact_paths": ["runtime.py"],
                    }
                ],
            }
        )
        self.assertEqual(
            manifest.provider_runtime_artifacts[0].capability_name,
            RELEVANCE_QUERY_CAPABILITY_NAME,
        )


def capacity_exceeded(manifests: tuple[PluginManifest, ...]) -> bool:
    incumbents, candidate = manifests[:-1], manifests[-1]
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


def projected_entries_for(manifests: tuple[PluginManifest, ...]) -> tuple[dict[str, object], ...]:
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
    manifest: PluginManifest, *, activation_lifecycle_revision: int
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


def activation_event(
    manifest: PluginManifest, *, identity_payload: dict[str, object] | None = None
) -> Event:
    return Event(
        sequence=1,
        id="event-1",
        event_type="kernel.plugin.activation.succeeded",
        actor_id="user",
        source="kernel.plugins",
        payload={
            "plugin_id": manifest.id,
            "version": manifest.version,
            **(
                activation_declaration_identity_payload(manifest)
                if identity_payload is None
                else identity_payload
            ),
        },
        created_at="2026-09-04T00:00:00.000Z",
    )


def relevance_manifest(
    plugin_id: str,
    *,
    padded: bool = False,
    include_relevance: bool = True,
    recipe_id: str | None = None,
    route_kind: str = "host_local_projection",
) -> PluginManifest:
    identifier_stem = "fixture." + ("x" * 220 if padded else "record")
    stable_brane_type = f"{identifier_stem}.stable"
    version_brane_type = f"{identifier_stem}.version"
    has_version_relation_type = f"{identifier_stem}.has_version"
    presentable_source_relation_type = f"{identifier_stem}.presented_by"
    resolved_recipe_id = recipe_id or f"{identifier_stem}.recipe.v1"
    facet_count = 64 if padded else 1
    selector = "/" + ("s" * 511 if padded else "semantic_text")
    data: dict[str, object] = {
        "id": plugin_id,
        "name": plugin_id,
        "version": "0.1.0",
        "type": "feature",
        "entrypoints": {} if include_relevance else {"python": "runtime:register"},
        "capabilities": {"provides": [], "requires": []},
        "brane_types": [stable_brane_type, version_brane_type],
        "relation_types": [has_version_relation_type, presentable_source_relation_type],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
    }
    if include_relevance:
        data.update(
            {
                "semantic_facets": [
                    {
                        "facet_id": f"{identifier_stem}.facet_{index}",
                        "stable_brane_type": stable_brane_type,
                        "version_brane_type": version_brane_type,
                        "has_version_relation_type": has_version_relation_type,
                        "material_kind": "text",
                        "material_selector": selector,
                        "representation_recipe_id": resolved_recipe_id,
                        "presentable_source_relation_type": presentable_source_relation_type,
                    }
                    for index in range(facet_count)
                ],
                "relevance_routes": [{"authority_mode_id": "local", "kind": route_kind}],
            }
        )
    return PluginManifest.from_mapping(data)


if __name__ == "__main__":
    unittest.main()
