from __future__ import annotations

import tempfile
import unittest
from json import dumps
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.extensions.plugins.store import read_plugin_lifecycle_records
from tests.support.substrate.home import initialized_home

CAPABILITY_NAME = "fixture.execute"
SCHEMA_LANGUAGE = "branespace.closed_json_schema.v1"
SEMANTIC_MEDIA_TYPE = "text/markdown;charset=utf-8"
ZERO_DIGEST = "sha256:" + ("0" * 64)


class HttpPluginContractSurfaceTests(unittest.TestCase):
    maxDiff = None

    def test_combined_projection_record_limit_counts_every_record_category(self) -> None:
        from branespace.app.services.extensions.management.contract_inspection.queries import (
            PluginContractProjectionLimitExceeded,
            enforce_projection_record_limit,
        )

        enforce_projection_record_limit(
            source_error_count=1,
            source_conflict_count=1,
            declaration_count=4_091,
            capability_contract_package_count=1,
            capability_contract_reference_count=1,
            capability_contract_diagnostic_count=1,
        )

        with self.assertRaisesRegex(
            PluginContractProjectionLimitExceeded,
            r"^plugin contract source inspection exceeds its 4096-record projection limit\.$",
        ):
            enforce_projection_record_limit(
                source_error_count=1,
                source_conflict_count=1,
                declaration_count=4_092,
                capability_contract_package_count=1,
                capability_contract_reference_count=1,
                capability_contract_diagnostic_count=1,
            )

    def test_projection_limit_rejects_before_catalog_construction_or_sorting(self) -> None:
        from branespace.app.services.extensions.management.contract_inspection.queries import (
            PluginContractProjectionLimitExceeded,
            list_plugin_contracts,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            plugin_source_root = Path(tmpdir) / "plugin-sources"
            write_manifest(
                plugin_source_root / "fixture.large" / "plugin.json",
                plugin_id="ai.branespace.fixture.large",
                event_types=tuple(f"fixture.event_{index:04d}" for index in range(4_097)),
            )
            with (
                patch(
                    "branespace.app.services.extensions.management.contract_inspection.queries."
                    "DeclaredPluginContractCatalog.from_manifests"
                ) as named_catalog,
                patch(
                    "branespace.app.services.extensions.management.contract_inspection.queries."
                    "DeclaredCapabilityContractCatalog.from_source_records"
                ) as capability_catalog,
                self.assertRaises(PluginContractProjectionLimitExceeded),
            ):
                list_plugin_contracts(plugin_source_roots=(plugin_source_root,))

        named_catalog.assert_not_called()
        capability_catalog.assert_not_called()

    def test_plugin_contracts_endpoint_projects_declared_catalog_without_activation(
        self,
    ) -> None:
        from branespace.app.server.application.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir).resolve()
            app_home = initialized_home(root)
            plugin_source_root = root / "plugin-sources"
            write_manifest(
                plugin_source_root / "fixture.first" / "plugin.json",
                plugin_id="ai.branespace.fixture.first",
                brane_types=("fixture.conversation",),
                relation_types=("fixture.references",),
                event_types=("fixture.message.created",),
                projections=("fixture.conversation.list",),
                streams=("fixture.tokens",),
            )
            write_manifest(
                plugin_source_root / "fixture.second" / "plugin.json",
                plugin_id="ai.branespace.fixture.second",
                event_types=("fixture.message.created",),
            )

            with TestClient(
                create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(plugin_source_root,),
                )
            ) as client:
                response = client.get("/api/v1/plugin-contracts")

            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                response.json(),
                {
                    "source_roots": [str(plugin_source_root), str(app_home / "plugins")],
                    "source_discovered_count": 2,
                    "source_error_count": 0,
                    "source_conflict_count": 0,
                    "source_errors": [],
                    "source_conflicts": [],
                    "declared_count": 6,
                    "brane_type_count": 1,
                    "relation_type_count": 1,
                    "event_type_count": 2,
                    "projection_count": 1,
                    "stream_count": 1,
                    "declarations": [
                        {
                            "kind": "brane_type",
                            "contract_name": "fixture.conversation",
                            "plugin_id": "ai.branespace.fixture.first",
                        },
                        {
                            "kind": "event_type",
                            "contract_name": "fixture.message.created",
                            "plugin_id": "ai.branespace.fixture.first",
                        },
                        {
                            "kind": "event_type",
                            "contract_name": "fixture.message.created",
                            "plugin_id": "ai.branespace.fixture.second",
                        },
                        {
                            "kind": "projection",
                            "contract_name": "fixture.conversation.list",
                            "plugin_id": "ai.branespace.fixture.first",
                        },
                        {
                            "kind": "relation_type",
                            "contract_name": "fixture.references",
                            "plugin_id": "ai.branespace.fixture.first",
                        },
                        {
                            "kind": "stream",
                            "contract_name": "fixture.tokens",
                            "plugin_id": "ai.branespace.fixture.first",
                        },
                    ],
                    "capability_contract_package_count": 0,
                    "capability_contract_packages": [],
                    "capability_contract_reference_count": 0,
                    "capability_contract_references": [],
                    "capability_contract_diagnostic_count": 0,
                    "capability_contract_diagnostics": [],
                    "capability_contract_catalog_structurally_valid": True,
                    "capability_contract_all_references_resolved": True,
                },
            )
            self.assertEqual(read_plugin_lifecycle_records(database_path(app_home)), ())

    def test_plugin_contracts_endpoint_projects_packages_and_references_without_bodies(
        self,
    ) -> None:
        from branespace.app.server.application.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir).resolve()
            app_home = initialized_home(root)
            plugin_source_root = root / "plugin-sources"
            steward_path = plugin_source_root / "fixture.steward" / "plugin.json"
            provider_path = plugin_source_root / "fixture.provider" / "plugin.json"
            consumer_path = plugin_source_root / "fixture.consumer" / "plugin.json"
            package = contract_package("stable")
            write_manifest(
                steward_path,
                plugin_id="ai.branespace.fixture.steward",
                contracts=(package,),
            )

            with TestClient(
                create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(plugin_source_root,),
                )
            ) as client:
                initial_response = client.get("/api/v1/plugin-contracts")
                self.assertEqual(initial_response.status_code, 200)
                contract_digest = initial_response.json()["capability_contract_packages"][0][
                    "contract_digest"
                ]

                resolved_reference = contract_reference(
                    contract_id="fixture.execute.stable.v1",
                    contract_digest=contract_digest,
                )
                missing_reference = contract_reference(
                    contract_id="fixture.execute.missing.v1",
                    contract_digest=ZERO_DIGEST,
                )
                write_manifest(
                    provider_path,
                    plugin_id="ai.branespace.fixture.provider",
                    provides=(
                        {
                            "name": CAPABILITY_NAME,
                            "risk_class": "high",
                            "contract_references": [resolved_reference],
                        },
                    ),
                )
                write_manifest(
                    consumer_path,
                    plugin_id="ai.branespace.fixture.consumer",
                    requires=(CAPABILITY_NAME,),
                    contract_requirements=(
                        {
                            "name": CAPABILITY_NAME,
                            "accepts": [missing_reference],
                        },
                    ),
                )

                response = client.get("/api/v1/plugin-contracts")
                repeated_response = client.get("/api/v1/plugin-contracts")

            self.assertEqual(response.status_code, 200)
            self.assertEqual(repeated_response.status_code, 200)
            self.assertEqual(response.json(), repeated_response.json())
            body = response.json()
            self.assertEqual(body["capability_contract_package_count"], 1)
            self.assertEqual(body["capability_contract_reference_count"], 2)
            self.assertEqual(body["capability_contract_diagnostic_count"], 0)
            self.assertTrue(body["capability_contract_catalog_structurally_valid"])
            self.assertFalse(body["capability_contract_all_references_resolved"])

            projected_package = body["capability_contract_packages"][0]
            self.assertEqual(
                projected_package,
                {
                    "source_root": str(plugin_source_root),
                    "manifest_path": str(steward_path),
                    "declared_steward_plugin_id": "ai.branespace.fixture.steward",
                    "contract_id": "fixture.execute.stable.v1",
                    "capability_name": CAPABILITY_NAME,
                    "contract_digest": contract_digest,
                    "profile_id": "fixture.execute.semantics.stable.v1",
                    "media_type": SEMANTIC_MEDIA_TYPE,
                    "semantic_profile_digest": projected_package["semantic_profile_digest"],
                    "request_schema_id": "fixture.execute.request.stable.v1",
                    "request_schema_language": SCHEMA_LANGUAGE,
                    "request_schema_digest": projected_package["request_schema_digest"],
                    "response_schema_id": "fixture.execute.response.stable.v1",
                    "response_schema_language": SCHEMA_LANGUAGE,
                    "response_schema_digest": projected_package["response_schema_digest"],
                },
            )
            for digest_field in (
                "contract_digest",
                "semantic_profile_digest",
                "request_schema_digest",
                "response_schema_digest",
            ):
                self.assertRegex(projected_package[digest_field], r"^sha256:[0-9a-f]{64}$")
            self.assertNotIn("semantic_profile_document", projected_package)
            self.assertNotIn("request_schema", projected_package)
            self.assertNotIn("response_schema", projected_package)
            self.assertNotIn("Deterministic fixture semantics.", response.text)
            self.assertNotIn("additionalProperties", response.text)

            self.assertEqual(
                body["capability_contract_references"],
                [
                    {
                        "source_root": str(plugin_source_root),
                        "manifest_path": str(consumer_path),
                        "declaring_plugin_id": "ai.branespace.fixture.consumer",
                        "direction": "requires",
                        "capability_name": CAPABILITY_NAME,
                        "declared_steward_plugin_id": "ai.branespace.fixture.steward",
                        "contract_id": "fixture.execute.missing.v1",
                        "declared_contract_digest": ZERO_DIGEST,
                        "available_contract_digest": None,
                        "reference_resolved": False,
                        "failure_codes": ["missing_contract"],
                    },
                    {
                        "source_root": str(plugin_source_root),
                        "manifest_path": str(provider_path),
                        "declaring_plugin_id": "ai.branespace.fixture.provider",
                        "direction": "provides",
                        "capability_name": CAPABILITY_NAME,
                        "declared_steward_plugin_id": "ai.branespace.fixture.steward",
                        "contract_id": "fixture.execute.stable.v1",
                        "declared_contract_digest": contract_digest,
                        "available_contract_digest": contract_digest,
                        "reference_resolved": True,
                        "failure_codes": [],
                    },
                ],
            )
            self.assertEqual(read_plugin_lifecycle_records(database_path(app_home)), ())

    def test_plugin_contracts_endpoint_projects_structural_diagnostics_deterministically(
        self,
    ) -> None:
        from branespace.app.server.application.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            plugin_source_root = root / "plugin-sources"
            steward_path = plugin_source_root / "fixture.steward" / "plugin.json"
            shared_request_schema_id = "fixture.execute.request.shared.v1"
            write_manifest(
                steward_path,
                plugin_id="ai.branespace.fixture.steward",
                contracts=(
                    contract_package(
                        "beta",
                        request_schema_id=shared_request_schema_id,
                        request_property="beta",
                    ),
                    contract_package(
                        "alpha",
                        request_schema_id=shared_request_schema_id,
                        request_property="alpha",
                    ),
                ),
            )

            app_home = initialized_home(root)
            with TestClient(
                create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(plugin_source_root,),
                )
            ) as client:
                response = client.get("/api/v1/plugin-contracts")

            self.assertEqual(response.status_code, 200)
            body = response.json()
            self.assertEqual(body["capability_contract_package_count"], 2)
            self.assertEqual(
                [package["contract_id"] for package in body["capability_contract_packages"]],
                ["fixture.execute.alpha.v1", "fixture.execute.beta.v1"],
            )
            self.assertEqual(body["capability_contract_reference_count"], 0)
            self.assertEqual(body["capability_contract_diagnostic_count"], 1)
            self.assertFalse(body["capability_contract_catalog_structurally_valid"])
            self.assertTrue(body["capability_contract_all_references_resolved"])
            self.assertEqual(
                body["capability_contract_diagnostics"],
                [
                    {
                        "code": "capability_schema_identity_conflict",
                        "declared_steward_plugin_id": "ai.branespace.fixture.steward",
                        "component_role": "request_schema",
                        "component_id": shared_request_schema_id,
                        "affected_contract_ids": [
                            "fixture.execute.alpha.v1",
                            "fixture.execute.beta.v1",
                        ],
                        "detail": (
                            "request_schema identity has conflicting declarations: "
                            "ai.branespace.fixture.steward:"
                            f"{shared_request_schema_id}."
                        ),
                    }
                ],
            )

    def test_plugin_contracts_endpoint_enforces_combined_projection_record_limit(
        self,
    ) -> None:
        from branespace.app.server.application.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            plugin_source_root = root / "plugin-sources"
            package = contract_package("budget")
            steward_path = plugin_source_root / "fixture.steward" / "plugin.json"
            write_manifest(
                steward_path,
                plugin_id="ai.branespace.fixture.steward",
                contracts=(package,),
                event_types=tuple(f"fixture.event_{index:04d}" for index in range(4_095)),
            )
            app_home = initialized_home(root)
            with TestClient(
                create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(plugin_source_root,),
                )
            ) as client:
                exact_limit_response = client.get("/api/v1/plugin-contracts")

                self.assertEqual(exact_limit_response.status_code, 200)
                self.assertEqual(exact_limit_response.json()["declared_count"], 4_095)
                self.assertEqual(
                    exact_limit_response.json()["capability_contract_package_count"], 1
                )

                contract_digest = exact_limit_response.json()["capability_contract_packages"][0][
                    "contract_digest"
                ]
                write_manifest(
                    plugin_source_root / "fixture.provider" / "plugin.json",
                    plugin_id="ai.branespace.fixture.provider",
                    provides=(
                        {
                            "name": CAPABILITY_NAME,
                            "risk_class": "high",
                            "contract_references": [
                                contract_reference(
                                    contract_id="fixture.execute.budget.v1",
                                    contract_digest=contract_digest,
                                )
                            ],
                        },
                    ),
                )

                overflow_response = client.get("/api/v1/plugin-contracts")

            self.assertEqual(overflow_response.status_code, 422)
            self.assertEqual(
                overflow_response.json(),
                {
                    "detail": (
                        "plugin contract source inspection exceeds its "
                        "4096-record projection limit."
                    )
                },
            )


def write_manifest(
    path: Path,
    *,
    plugin_id: str,
    contracts: tuple[dict[str, object], ...] = (),
    provides: tuple[dict[str, object], ...] = (),
    requires: tuple[str, ...] = (),
    contract_requirements: tuple[dict[str, object], ...] = (),
    brane_types: tuple[str, ...] = (),
    relation_types: tuple[str, ...] = (),
    event_types: tuple[str, ...] = (),
    projections: tuple[str, ...] = (),
    streams: tuple[str, ...] = (),
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    capabilities: dict[str, object] = {
        "provides": list(provides),
        "requires": list(requires),
    }
    if contracts:
        capabilities["contracts"] = list(contracts)
    if contract_requirements:
        capabilities["contract_requirements"] = list(contract_requirements)
    path.write_text(
        dumps(
            {
                "id": plugin_id,
                "name": plugin_id,
                "version": "0.1.0",
                "type": "feature",
                "entrypoints": {},
                "capabilities": capabilities,
                "brane_types": list(brane_types),
                "relation_types": list(relation_types),
                "event_types": list(event_types),
                "projections": list(projections),
                "streams": list(streams),
                "migrations": [],
                "settings_schema": {},
            }
        ),
        encoding="utf-8",
    )


def contract_package(
    variant: str,
    *,
    request_schema_id: str | None = None,
    request_property: str = "value",
) -> dict[str, object]:
    return {
        "contract_id": f"fixture.execute.{variant}.v1",
        "capability_name": CAPABILITY_NAME,
        "semantic_profile": {
            "profile_id": f"fixture.execute.semantics.{variant}.v1",
            "media_type": SEMANTIC_MEDIA_TYPE,
            "document": f"# {variant}\n\nDeterministic fixture semantics.",
        },
        "request_schema": {
            "schema_id": request_schema_id or f"fixture.execute.request.{variant}.v1",
            "schema_language": SCHEMA_LANGUAGE,
            "schema": {
                "type": "object",
                "properties": {request_property: {"type": "boolean"}},
                "required": [request_property],
                "additionalProperties": False,
            },
        },
        "response_schema": {
            "schema_id": f"fixture.execute.response.{variant}.v1",
            "schema_language": SCHEMA_LANGUAGE,
            "schema": {"type": "null"},
        },
    }


def contract_reference(*, contract_id: str, contract_digest: str) -> dict[str, str]:
    return {
        "steward_plugin_id": "ai.branespace.fixture.steward",
        "contract_id": contract_id,
        "contract_digest": contract_digest,
    }


if __name__ == "__main__":
    unittest.main()
