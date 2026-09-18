from __future__ import annotations

import unittest
from dataclasses import replace

from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.services.extensions.plugins.declaration_identity_history import (
    RELEVANCE_ROUTE_DECLARATION_SET_DIGEST_FIELD,
    SEMANTIC_FACET_DECLARATION_SET_DIGEST_FIELD,
    DeclarationIdentityHistoryError,
    activation_declaration_identity_drifted,
    activation_declaration_identity_payload,
)


class PluginActivationRelevanceIdentityHistoryTests(unittest.TestCase):
    def test_same_release_cannot_add_change_or_remove_relevance_declarations(self) -> None:
        absent = relevance_manifest(include_relevance=False)
        declared = relevance_manifest()
        changed_facet = relevance_manifest(recipe_id="fixture.record.recipe.v2")
        changed_route = relevance_manifest(route_kind="not_participating")

        cases = (
            (activation_event(absent), declared, "add"),
            (activation_event(declared), absent, "remove"),
            (activation_event(declared), changed_facet, "change facet"),
            (activation_event(declared), changed_route, "change route"),
        )
        for historical, proposed, label in cases:
            with self.subTest(change=label):
                self.assertTrue(
                    activation_declaration_identity_drifted(
                        events=(historical,),
                        manifest=proposed,
                    )
                )

    def test_new_release_may_change_relevance_declarations(self) -> None:
        historical = activation_event(relevance_manifest())
        proposed = replace(
            relevance_manifest(route_kind="not_participating"),
            version="0.2.0",
        )

        self.assertFalse(
            activation_declaration_identity_drifted(
                events=(historical,),
                manifest=proposed,
            )
        )

    def test_historical_relevance_identity_must_contain_both_set_digests(self) -> None:
        manifest = relevance_manifest()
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
                activation_declaration_identity_drifted(
                    events=(incomplete,),
                    manifest=manifest,
                )


def activation_event(
    manifest: PluginManifest,
    *,
    identity_payload: dict[str, object] | None = None,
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
    *,
    include_relevance: bool = True,
    recipe_id: str = "fixture.record.recipe.v1",
    route_kind: str = "host_local_projection",
) -> PluginManifest:
    data: dict[str, object] = {
        "id": "fixture.relevance.history",
        "name": "Relevance history fixture",
        "version": "0.1.0",
        "type": "feature",
        "entrypoints": {"python": "runtime:register"},
        "capabilities": {"provides": [], "requires": []},
        "brane_types": ["fixture.record", "fixture.record.version"],
        "relation_types": ["fixture.record.has_version", "fixture.record.presented_by"],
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
                        "facet_id": "fixture.record.text",
                        "stable_brane_type": "fixture.record",
                        "version_brane_type": "fixture.record.version",
                        "has_version_relation_type": "fixture.record.has_version",
                        "material_kind": "text",
                        "material_selector": "/semantic_text",
                        "representation_recipe_id": recipe_id,
                        "presentable_source_relation_type": "fixture.record.presented_by",
                    }
                ],
                "relevance_routes": [
                    {
                        "authority_mode_id": "local",
                        "kind": route_kind,
                    }
                ],
            }
        )
    return PluginManifest.from_mapping(data)


if __name__ == "__main__":
    unittest.main()
