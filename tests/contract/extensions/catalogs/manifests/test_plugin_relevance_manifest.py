from __future__ import annotations

import json
import unittest
from copy import deepcopy
from pathlib import Path

from branespace.kernel.domain.domain_records.plugin_local_authority import (
    DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CONTRACT_DIGEST,
)
from branespace.kernel.domain.extensions.plugins import (
    PluginManifest,
    PluginManifestValidationError,
)
from branespace.kernel.domain.extensions.relevance_declarations import (
    RelevanceDeclarationValidationError,
    RelevanceQueryMode,
    RelevanceRouteDeclaration,
    RelevanceRouteKind,
    SemanticMaterialKind,
    relevance_route_declaration_digest,
    relevance_route_declaration_set_digest,
    semantic_facet_declaration_digest,
    semantic_facet_declaration_set_digest,
)
from branespace.kernel.domain.relevance.query_v1 import (
    RELEVANCE_QUERY_CONTRACT_DIGEST,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.services.extensions.plugins.activation import (
    manifest_contract_digest,
    manifest_contract_payload,
)
from branespace.kernel.services.extensions.plugins.declaration_identity_history import (
    RELEVANCE_ROUTE_DECLARATION_SET_DIGEST_FIELD,
    SEMANTIC_FACET_DECLARATION_SET_DIGEST_FIELD,
    DeclarationIdentityHistoryError,
    activation_declaration_identity_drifted,
    activation_declaration_identity_payload,
)
from tests.support.capabilities.capability_contract_fixture import (
    valid_package_value,
    valid_reference,
)

from .test_plugin_domain_record_authority_manifest import _manifest_data


class PluginRelevanceManifestTests(unittest.TestCase):
    def test_closed_facet_and_authority_affine_routes_parse_into_activation_payload(self) -> None:
        manifest = PluginManifest.from_source_mapping(_relevance_manifest_data())

        self.assertEqual(len(manifest.semantic_facets), 3)
        self.assertEqual(
            tuple(facet.material_kind for facet in manifest.semantic_facets),
            tuple(SemanticMaterialKind),
        )
        self.assertEqual(
            manifest.relevance_routes[0].kind,
            RelevanceRouteKind.HOST_LOCAL_PROJECTION,
        )
        self.assertEqual(
            manifest.relevance_routes[1].query_mode,
            RelevanceQueryMode.AUTHORITY_QUERY,
        )
        payload = manifest_contract_payload(manifest)
        self.assertEqual(payload["semantic_facets"], _semantic_facets())
        self.assertEqual(payload["relevance_routes"], _relevance_routes())

    def test_omitted_and_explicit_empty_families_preserve_existing_manifest(self) -> None:
        omitted_data = _manifest_data()
        explicit_data = _manifest_data()
        explicit_data["semantic_facets"] = []
        explicit_data["relevance_routes"] = []

        omitted = PluginManifest.from_source_mapping(omitted_data)
        explicit = PluginManifest.from_source_mapping(explicit_data)

        self.assertEqual(omitted.semantic_facets, ())
        self.assertEqual(omitted.relevance_routes, ())
        self.assertNotIn("semantic_facets", manifest_contract_payload(omitted))
        self.assertNotIn("relevance_routes", manifest_contract_payload(omitted))
        self.assertEqual(manifest_contract_digest(omitted), manifest_contract_digest(explicit))

    def test_facet_and_route_sets_are_release_bound_with_standalone_digests(self) -> None:
        base = PluginManifest.from_source_mapping(_relevance_manifest_data())
        changed_data = _relevance_manifest_data()
        changed_data["semantic_facets"][0]["representation_recipe_id"] = (
            "fixture.record.plain_text.v2"
        )
        changed = PluginManifest.from_source_mapping(changed_data)

        assert base.domain_record_authority is not None
        assert changed.domain_record_authority is not None
        base_facet_digest = semantic_facet_declaration_set_digest(
            base.id,
            base.semantic_facets,
        )
        changed_facet_digest = semantic_facet_declaration_set_digest(
            changed.id,
            changed.semantic_facets,
        )
        base_route_digest = relevance_route_declaration_set_digest(
            base.id,
            base.relevance_routes,
            semantic_facets=base.semantic_facets,
            domain_record_authority=base.domain_record_authority,
        )
        changed_route_digest = relevance_route_declaration_set_digest(
            changed.id,
            changed.relevance_routes,
            semantic_facets=changed.semantic_facets,
            domain_record_authority=changed.domain_record_authority,
        )

        self.assertRegex(base_facet_digest, r"^sha256:[0-9a-f]{64}$")
        self.assertRegex(base_route_digest, r"^sha256:[0-9a-f]{64}$")
        self.assertRegex(
            semantic_facet_declaration_digest(base.id, base.semantic_facets[0]),
            r"^sha256:[0-9a-f]{64}$",
        )
        self.assertRegex(
            relevance_route_declaration_digest(base.id, base.relevance_routes[0]),
            r"^sha256:[0-9a-f]{64}$",
        )
        self.assertNotEqual(base_facet_digest, changed_facet_digest)
        self.assertNotEqual(base_route_digest, changed_route_digest)
        self.assertNotEqual(manifest_contract_digest(base), manifest_contract_digest(changed))
        self.assertEqual(
            base_facet_digest,
            semantic_facet_declaration_set_digest(
                base.id,
                tuple(reversed(base.semantic_facets)),
            ),
        )
        self.assertEqual(
            base_route_digest,
            relevance_route_declaration_set_digest(
                base.id,
                tuple(reversed(base.relevance_routes)),
                semantic_facets=tuple(reversed(base.semantic_facets)),
                domain_record_authority=base.domain_record_authority,
            ),
        )

    def test_direct_declaration_set_digests_reject_invalid_sets(self) -> None:
        manifest = PluginManifest.from_source_mapping(_relevance_manifest_data())
        assert manifest.domain_record_authority is not None

        with self.assertRaisesRegex(RelevanceDeclarationValidationError, "facet_id"):
            semantic_facet_declaration_set_digest(
                manifest.id,
                (manifest.semantic_facets[0], manifest.semantic_facets[0]),
            )
        with self.assertRaisesRegex(RelevanceDeclarationValidationError, "authority_mode_id"):
            relevance_route_declaration_set_digest(
                manifest.id,
                (manifest.relevance_routes[0], manifest.relevance_routes[0]),
                semantic_facets=manifest.semantic_facets,
                domain_record_authority=manifest.domain_record_authority,
            )
        with self.assertRaisesRegex(RelevanceDeclarationValidationError, "every declared"):
            relevance_route_declaration_set_digest(
                manifest.id,
                (manifest.relevance_routes[0],),
                semantic_facets=manifest.semantic_facets,
                domain_record_authority=manifest.domain_record_authority,
            )

        invalid_local_route = RelevanceRouteDeclaration(
            authority_mode_id="local",
            kind=RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER,
            provider_id="fixture.relevance.local",
            connection_type_id="fixture.database",
            query_mode=RelevanceQueryMode.AUTHORITY_QUERY,
        )
        with self.assertRaisesRegex(RelevanceDeclarationValidationError, "core_local"):
            relevance_route_declaration_set_digest(
                manifest.id,
                (invalid_local_route, manifest.relevance_routes[1]),
                semantic_facets=manifest.semantic_facets,
                domain_record_authority=manifest.domain_record_authority,
            )

    def test_facets_are_closed_bounded_and_reference_same_manifest_graph_roles(self) -> None:
        cases = (
            (
                "unknown field",
                lambda data: data["semantic_facets"][0].update({"index": "hnsw"}),
            ),
            (
                "unknown brane",
                lambda data: data["semantic_facets"][0].update(
                    {"version_brane_type": "fixture.undeclared"}
                ),
            ),
            (
                "unknown relation",
                lambda data: data["semantic_facets"][0].update(
                    {"presentable_source_relation_type": "fixture.undeclared"}
                ),
            ),
            (
                "same stable and version type",
                lambda data: data["semantic_facets"][0].update(
                    {"version_brane_type": "fixture.record"}
                ),
            ),
            (
                "unversioned recipe",
                lambda data: data["semantic_facets"][0].update(
                    {"representation_recipe_id": "fixture.record.plain_text"}
                ),
            ),
            (
                "invalid selector",
                lambda data: data["semantic_facets"][0].update(
                    {"material_selector": "semantic_text"}
                ),
            ),
            (
                "unsupported material",
                lambda data: data["semantic_facets"][0].update({"material_kind": "audio"}),
            ),
        )
        for label, mutate in cases:
            with self.subTest(label=label):
                data = _relevance_manifest_data()
                mutate(data)
                with self.assertRaises(PluginManifestValidationError):
                    PluginManifest.from_source_mapping(data)

        duplicate = _relevance_manifest_data()
        duplicate["semantic_facets"].append(dict(duplicate["semantic_facets"][0]))
        with self.assertRaisesRegex(PluginManifestValidationError, "facet_id"):
            PluginManifest.from_source_mapping(duplicate)

        too_many = _relevance_manifest_data()
        too_many["semantic_facets"] = [
            {
                **_semantic_facets()[0],
                "facet_id": f"fixture.record.facet_{index}",
            }
            for index in range(65)
        ]
        with self.assertRaisesRegex(PluginManifestValidationError, "more than 64"):
            PluginManifest.from_source_mapping(too_many)

    def test_routes_must_exhaustively_and_uniquely_map_authority_modes(self) -> None:
        missing = _relevance_manifest_data()
        missing["relevance_routes"].pop()
        duplicate = _relevance_manifest_data()
        duplicate["relevance_routes"][1]["authority_mode_id"] = "local"
        extra = _relevance_manifest_data()
        extra["relevance_routes"].append(
            {"authority_mode_id": "other", "kind": "not_participating"}
        )

        for data in (missing, duplicate, extra):
            with self.assertRaises(PluginManifestValidationError):
                PluginManifest.from_source_mapping(data)

    def test_routes_do_not_imply_cross_authority_fallback(self) -> None:
        cases = (
            (
                "external to host-local",
                lambda routes: routes[1].update(
                    {
                        "kind": "host_local_projection",
                    }
                ),
                ("provider_id", "connection_type_id", "query_mode"),
            ),
            (
                "local to authority-local",
                lambda routes: routes[0].update(
                    {
                        "kind": "authority_local_provider",
                        "provider_id": "fixture.records.remote",
                        "connection_type_id": "fixture.database",
                        "query_mode": "authority_query",
                    }
                ),
                (),
            ),
            (
                "provider drift",
                lambda routes: routes[1].update({"provider_id": "fixture.records.remote"}),
                (),
            ),
            (
                "connection drift",
                lambda routes: routes[1].update({"connection_type_id": "fixture.other"}),
                (),
            ),
            (
                "query-mode drift",
                lambda routes: routes[1].update({"query_mode": "automatic"}),
                (),
            ),
        )
        for label, mutate, remove_fields in cases:
            with self.subTest(label=label):
                data = _relevance_manifest_data()
                routes = data["relevance_routes"]
                mutate(routes)
                for field in remove_fields:
                    routes[1].pop(field)
                with self.assertRaises(PluginManifestValidationError):
                    PluginManifest.from_source_mapping(data)

    def test_not_participating_is_explicit_and_has_no_provider_fields(self) -> None:
        data = _relevance_manifest_data()
        data["relevance_routes"][1] = {
            "authority_mode_id": "remote",
            "kind": "not_participating",
        }

        manifest = PluginManifest.from_source_mapping(data)

        self.assertEqual(
            manifest.relevance_routes[1].kind,
            RelevanceRouteKind.NOT_PARTICIPATING,
        )
        invalid = _relevance_manifest_data()
        invalid["relevance_routes"][1]["kind"] = "not_participating"
        with self.assertRaises(PluginManifestValidationError):
            PluginManifest.from_source_mapping(invalid)

    def test_authority_local_route_accepts_each_exact_disclosure_mode(self) -> None:
        for query_mode in RelevanceQueryMode:
            with self.subTest(query_mode=query_mode.value):
                data = _relevance_manifest_data()
                data["relevance_routes"][1]["query_mode"] = query_mode.value

                manifest = PluginManifest.from_source_mapping(data)

                self.assertEqual(manifest.relevance_routes[1].query_mode, query_mode)

    def test_authority_local_route_requires_exact_same_manifest_runtime_claim(self) -> None:
        cases = (
            lambda data: data.update({"provider_runtime_artifacts": []}),
            lambda data: _provided(data, "relevance.query").update({"risk_class": "medium"}),
            lambda data: _provided(data, "relevance.query")["contract_references"][0].update(
                {"contract_digest": "sha256:" + "f" * 64}
            ),
            lambda data: data["provider_runtime_artifacts"][0].update(
                {"provider_id": "fixture.relevance.other"}
            ),
        )
        for mutate in cases:
            with self.subTest(mutate=mutate):
                data = _relevance_manifest_data()
                mutate(data)
                with self.assertRaises(PluginManifestValidationError):
                    PluginManifest.from_source_mapping(data)

    def test_plugin_local_authority_local_route_is_connectionless_and_release_bound(self) -> None:
        data = _plugin_local_relevance_manifest_data()

        manifest = PluginManifest.from_source_mapping(data)

        assert manifest.domain_record_authority is not None
        mode = manifest.domain_record_authority.modes[0]
        route = manifest.relevance_routes[0]
        self.assertEqual(mode.kind.value, "plugin_local_provider")
        self.assertEqual(mode.provider_id, "fixture.records.local")
        self.assertIsNone(mode.connection_type_id)
        self.assertEqual(route.kind, RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER)
        self.assertEqual(route.provider_id, "fixture.relevance.local")
        self.assertIsNone(route.connection_type_id)
        self.assertNotEqual(route.provider_id, mode.provider_id)

        for mutation in ("connection", "same_provider"):
            invalid = _plugin_local_relevance_manifest_data()
            if mutation == "connection":
                invalid["relevance_routes"][0]["connection_type_id"] = "fixture.database"
            else:
                invalid["relevance_routes"][0]["provider_id"] = "fixture.records.local"
                invalid["provider_runtime_artifacts"][0]["provider_id"] = "fixture.records.local"
            with self.subTest(mutation=mutation), self.assertRaises(PluginManifestValidationError):
                PluginManifest.from_source_mapping(invalid)

    def test_families_require_each_other(self) -> None:
        facet_only = _relevance_manifest_data()
        facet_only.pop("relevance_routes")
        route_only = _relevance_manifest_data()
        route_only.pop("semantic_facets")

        for data in (facet_only, route_only):
            with self.assertRaises(PluginManifestValidationError):
                PluginManifest.from_source_mapping(data)

    def test_generic_brane_facets_use_one_explicit_implicit_core_local_route(self) -> None:
        data = _generic_relevance_manifest_data()

        manifest = PluginManifest.from_source_mapping(data)

        self.assertIsNone(manifest.domain_record_authority)
        self.assertEqual(len(manifest.semantic_facets), 3)
        self.assertEqual(
            manifest.relevance_routes[0].kind,
            RelevanceRouteKind.HOST_LOCAL_PROJECTION,
        )
        self.assertRegex(
            relevance_route_declaration_set_digest(
                manifest.id,
                manifest.relevance_routes,
                semantic_facets=manifest.semantic_facets,
                domain_record_authority=None,
            ),
            r"^sha256:[0-9a-f]{64}$",
        )

        data["relevance_routes"] = [{"authority_mode_id": "host", "kind": "host_local_projection"}]
        with self.assertRaisesRegex(PluginManifestValidationError, "every declared"):
            PluginManifest.from_source_mapping(data)

    def test_generic_semantic_contract_only_manifest_is_activatable_without_runtime(self) -> None:
        manifest = PluginManifest.from_mapping(_generic_relevance_manifest_data())

        self.assertEqual(manifest.entrypoints, {})
        self.assertEqual(
            manifest.relevance_routes[0].kind,
            RelevanceRouteKind.HOST_LOCAL_PROJECTION,
        )

        declarations = _generic_relevance_manifest_data()
        declarations["projections"] = ["fixture.relevance"]
        declarations["event_types"] = ["fixture.relevance.updated"]
        self.assertEqual(PluginManifest.from_mapping(declarations).entrypoints, {})

        not_inert = _generic_relevance_manifest_data()
        not_inert["streams"] = ["fixture.relevance"]
        with self.assertRaisesRegex(PluginManifestValidationError, "entrypoints must not be empty"):
            PluginManifest.from_mapping(not_inert)

    def test_semantic_source_can_steward_inert_capability_contract_packages(self) -> None:
        data = _generic_relevance_manifest_data()
        without_package = PluginManifest.from_mapping(data)
        data["capabilities"]["contracts"] = [valid_package_value()]

        manifest = PluginManifest.from_mapping(data)

        self.assertEqual(manifest.entrypoints, {})
        self.assertEqual(manifest.capabilities.provides, ())
        self.assertEqual(manifest.capabilities.requires, ())
        self.assertEqual(manifest.capabilities.contracts[0].contract_id, "fixture.run.v1")
        self.assertEqual(
            manifest_contract_payload(manifest)["capabilities"]["contracts"],
            [valid_package_value()],
        )
        self.assertNotEqual(
            manifest_contract_digest(without_package), manifest_contract_digest(manifest)
        )
        invalid = deepcopy(data)
        invalid["capabilities"]["contracts"][0]["unexpected"] = True
        with self.assertRaises(PluginManifestValidationError):
            PluginManifest.from_mapping(invalid)

    def test_semantic_contract_packages_do_not_admit_runtime_or_effect_contributions(self) -> None:
        data = _generic_relevance_manifest_data()
        data["capabilities"]["contracts"] = [valid_package_value()]
        for field, value in (
            ("provides", [{"name": "fixture.run", "risk_class": "high"}]),
            ("requires", ["fixture.run"]),
            ("contract_requirements", [{"name": "fixture.run", "accepts": [valid_reference()]}]),
        ):
            with self.subTest(capability_field=field):
                invalid = deepcopy(data)
                invalid["capabilities"][field] = value
                if field == "contract_requirements":
                    invalid["capabilities"]["requires"] = ["fixture.run"]
                with self.assertRaisesRegex(PluginManifestValidationError, "entrypoints"):
                    PluginManifest.from_mapping(invalid)
        for field, value in (
            ("streams", ["fixture.events"]),
            ("migrations", ["migrations/001_projection.sql"]),
            ("runtime_artifacts", ["fixture_runtime.py"]),
            (
                "provider_runtime_artifacts",
                [
                    {
                        "provider_id": "fixture.provider",
                        "capability_name": "relevance.query",
                        "artifact_paths": ["fixture_runtime.py"],
                    }
                ],
            ),
            ("settings_schema", {"type": "object"}),
            ("settings_actions", [{"action_id": "fixture.action"}]),
            ("metadata_facet_schemas", [{"facet_id": "fixture.metadata"}]),
            ("connection_types", [{"connection_type_id": "fixture.connection"}]),
            ("domain_record_types", [{"record_type_id": "fixture.record"}]),
            ("domain_record_presentations", [{"presentation_id": "fixture.presentation"}]),
            ("domain_record_authority", {"default_mode_id": "local"}),
            ("view_types", [{"view_type_id": "fixture.view"}]),
        ):
            with self.subTest(manifest_field=field):
                invalid = deepcopy(data)
                invalid[field] = value
                if field == "provider_runtime_artifacts":
                    invalid["runtime_artifacts"] = ["fixture_runtime.py"]
                    invalid["capabilities"]["provides"] = [
                        {"name": "relevance.query", "risk_class": "high"}
                    ]
                with self.assertRaisesRegex(PluginManifestValidationError, "entrypoints"):
                    PluginManifest.from_mapping(invalid)

    def test_core_conversations_contract_steward_remains_activatable_without_runtime(self) -> None:
        root = Path(__file__).resolve().parents[5]
        data = json.loads((root / "plugins/core.conversations/plugin.json").read_text())

        manifest = PluginManifest.from_mapping(data)

        self.assertEqual(manifest.id, "ai.branespace.core.conversations")
        self.assertEqual(manifest.entrypoints, {})
        self.assertEqual(manifest.capabilities.provides, ())
        self.assertEqual(manifest.capabilities.requires, ())
        self.assertTrue(manifest.semantic_facets)
        self.assertTrue(manifest.relevance_routes)
        self.assertEqual(
            {package.contract_id for package in manifest.capabilities.contracts},
            {
                "channel.inspect.v1",
                "channel.receive_text.v1",
                "channel.send_text.v1",
                "channel.setup.inspect.v1",
                "channel.setup.action.v1",
            },
        )

    def test_activation_identity_tracks_exact_relevance_sets_per_plugin_release(self) -> None:
        manifest = PluginManifest.from_mapping(_generic_relevance_manifest_data())
        identity_payload = activation_declaration_identity_payload(manifest)

        self.assertEqual(
            identity_payload[SEMANTIC_FACET_DECLARATION_SET_DIGEST_FIELD],
            semantic_facet_declaration_set_digest(manifest.id, manifest.semantic_facets),
        )
        self.assertEqual(
            identity_payload[RELEVANCE_ROUTE_DECLARATION_SET_DIGEST_FIELD],
            relevance_route_declaration_set_digest(
                manifest.id,
                manifest.relevance_routes,
                semantic_facets=manifest.semantic_facets,
                domain_record_authority=None,
            ),
        )
        activated = _activation_event(manifest, identity_payload=identity_payload)
        self.assertFalse(
            activation_declaration_identity_drifted(events=(activated,), manifest=manifest)
        )

        changed_data = _generic_relevance_manifest_data()
        changed_data["semantic_facets"][0]["representation_recipe_id"] = (
            "fixture.record.plain_text.v2"
        )
        changed_same_release = PluginManifest.from_mapping(changed_data)
        self.assertTrue(
            activation_declaration_identity_drifted(
                events=(activated,),
                manifest=changed_same_release,
            )
        )

        changed_data["version"] = "1.0.1"
        changed_new_release = PluginManifest.from_mapping(changed_data)
        self.assertFalse(
            activation_declaration_identity_drifted(
                events=(activated,),
                manifest=changed_new_release,
            )
        )

        incomplete = _activation_event(
            manifest,
            identity_payload={
                SEMANTIC_FACET_DECLARATION_SET_DIGEST_FIELD: identity_payload[
                    SEMANTIC_FACET_DECLARATION_SET_DIGEST_FIELD
                ]
            },
        )
        with self.assertRaisesRegex(DeclarationIdentityHistoryError, "incomplete"):
            activation_declaration_identity_drifted(events=(incomplete,), manifest=manifest)

    def test_generic_brane_facets_may_explicitly_decline_local_participation(self) -> None:
        data = _generic_relevance_manifest_data()
        data["relevance_routes"] = [{"authority_mode_id": "local", "kind": "not_participating"}]

        manifest = PluginManifest.from_source_mapping(data)

        self.assertEqual(
            manifest.relevance_routes[0].kind,
            RelevanceRouteKind.NOT_PARTICIPATING,
        )

    def test_source_parsing_does_not_import_declared_runtime(self) -> None:
        data = _relevance_manifest_data()
        data["entrypoints"] = {"python": "module.that.does.not.exist:register"}

        manifest = PluginManifest.from_source_mapping(data)

        self.assertEqual(manifest.id, "ai.branespace.fixture.records")
        self.assertEqual(len(manifest.semantic_facets), 3)


def _relevance_manifest_data() -> dict[str, object]:
    data = _manifest_data()
    data["capabilities"]["provides"].append(
        {
            "name": "relevance.query",
            "risk_class": "high",
            "contract_references": [
                {
                    "steward_plugin_id": "ai.branespace.core.relevance",
                    "contract_id": "relevance.query.v1",
                    "contract_digest": RELEVANCE_QUERY_CONTRACT_DIGEST,
                }
            ],
        }
    )
    data["provider_runtime_artifacts"] = [
        {
            "provider_id": "fixture.relevance.remote",
            "capability_name": "relevance.query",
            "artifact_paths": ["records_provider.py"],
        }
    ]
    data["semantic_facets"] = _semantic_facets()
    data["relevance_routes"] = _relevance_routes()
    return data


def _plugin_local_relevance_manifest_data() -> dict[str, object]:
    data = _relevance_manifest_data()
    data["capabilities"]["provides"] = [
        _provided(data, "relevance.query"),
        {
            "name": "domain.records.plugin_local_authority",
            "risk_class": "high",
            "contract_references": [
                {
                    "steward_plugin_id": "ai.branespace.core.domain_records",
                    "contract_id": "domain.records.plugin_local_authority.v1",
                    "contract_digest": (DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CONTRACT_DIGEST),
                }
            ],
        },
    ]
    data["connection_types"] = []
    data["settings_schema"]["properties"]["storage_mode"]["enum"] = ["local"]
    data["domain_record_authority"] = {
        "selector_setting": "/storage_mode",
        "default_mode": "local",
        "modes": [
            {
                "id": "local",
                "kind": "plugin_local_provider",
                "provider_id": "fixture.records.local",
            }
        ],
    }
    data["relevance_routes"] = [
        {
            "authority_mode_id": "local",
            "kind": "authority_local_provider",
            "provider_id": "fixture.relevance.local",
            "query_mode": "authority_query",
        }
    ]
    data["provider_runtime_artifacts"][0]["provider_id"] = "fixture.relevance.local"
    return data


def _provided(data: dict[str, object], capability_name: str) -> dict[str, object]:
    matches = tuple(
        item for item in data["capabilities"]["provides"] if item["name"] == capability_name
    )
    assert len(matches) == 1
    return matches[0]


def _semantic_facets() -> list[dict[str, object]]:
    base: dict[str, object] = {
        "stable_brane_type": "fixture.record",
        "version_brane_type": "fixture.record_version",
        "has_version_relation_type": "fixture.record.has_version",
        "material_selector": "/semantic_text",
        "representation_recipe_id": "fixture.record.plain_text.v1",
        "presentable_source_relation_type": "fixture.record.has_content",
    }
    return [
        {**base, "facet_id": "fixture.record.text", "material_kind": "text"},
        {
            **base,
            "facet_id": "fixture.record.image",
            "material_kind": "raster_image",
            "material_selector": "/image",
            "representation_recipe_id": "fixture.record.image.v1",
        },
        {
            **base,
            "facet_id": "fixture.record.image_region",
            "material_kind": "raster_region",
            "material_selector": "/image_region",
            "representation_recipe_id": "fixture.record.image_region.v1",
        },
    ]


def _generic_relevance_manifest_data() -> dict[str, object]:
    data = _relevance_manifest_data()
    data.pop("domain_record_authority")
    data.pop("domain_record_types")
    data["capabilities"] = {"provides": [], "requires": []}
    data["connection_types"] = []
    data["entrypoints"] = {}
    data["runtime_artifacts"] = []
    data["provider_runtime_artifacts"] = []
    data["event_types"] = []
    data["settings_schema"] = {}
    data["relevance_routes"] = [{"authority_mode_id": "local", "kind": "host_local_projection"}]
    return data


def _activation_event(
    manifest: PluginManifest,
    *,
    identity_payload: dict[str, object],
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
            **identity_payload,
        },
        created_at="2026-09-04T00:00:00.000Z",
    )


def _relevance_routes() -> list[dict[str, object]]:
    return [
        {
            "authority_mode_id": "local",
            "kind": "host_local_projection",
        },
        {
            "authority_mode_id": "remote",
            "kind": "authority_local_provider",
            "provider_id": "fixture.relevance.remote",
            "connection_type_id": "fixture.database",
            "query_mode": "authority_query",
        },
    ]


if __name__ == "__main__":
    unittest.main()
