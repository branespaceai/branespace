from __future__ import annotations

import tempfile
import unittest
from contextlib import closing, contextmanager
from json import dumps
from pathlib import Path

from fastapi.testclient import TestClient

from tests.support.substrate.home import initialized_home

CAPABILITY_NAME = "fixture.execute"
SCHEMA_LANGUAGE = "branespace.closed_json_schema.v1"
SEMANTIC_MEDIA_TYPE = "text/markdown;charset=utf-8"


class HttpPluginContractSurfaceTests(unittest.TestCase):
    maxDiff = None

    def test_combined_projection_record_limit_counts_every_record_category(self) -> None:
        from branespace.app.services.extensions.management.contract_inspection.queries import (
            PluginContractProjectionLimitExceeded,
            enforce_projection_record_limit,
        )

        counts = dict(
            source_error_count=1,
            source_conflict_count=1,
            declaration_count=4_091,
            capability_contract_package_count=1,
            capability_contract_reference_count=1,
            capability_contract_diagnostic_count=1,
        )

        enforce_projection_record_limit(**counts)
        with self.assertRaisesRegex(
            PluginContractProjectionLimitExceeded,
            r"^plugin contract source inspection exceeds its 4096-record projection limit\.$",
        ):
            enforce_projection_record_limit(**(counts | {"declaration_count": 4_092}))

    def test_plugin_contracts_endpoint_enforces_combined_projection_record_limit(
        self,
    ) -> None:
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
            with _contract_client(app_home, plugin_source_root) as client:
                exact_limit_response = client.get("/api/v1/plugin-contracts")

                self.assertEqual(exact_limit_response.status_code, 200)
                self.assertEqual(exact_limit_response.json()["declared_count"], 4_095)
                self.assertEqual(
                    exact_limit_response.json()["capability_contract_package_count"], 1
                )

                contract_digest = exact_limit_response.json()["capability_contract_packages"][0][
                    "contract_digest"
                ]
                _write_provider(
                    plugin_source_root / "fixture.provider" / "plugin.json",
                    contract_reference(
                        contract_id="fixture.execute.budget.v1",
                        contract_digest=contract_digest,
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


@contextmanager
def _contract_client(home: Path, source: Path):
    from branespace.app.server.application.main import create_server_app

    app = create_server_app(app_home=home, plugin_source_roots=(source,))
    with closing(TestClient(app)) as client, client:
        yield client


def _write_provider(path: Path, reference: dict[str, str]) -> None:
    write_manifest(
        path,
        plugin_id="ai.branespace.fixture.provider",
        provides=(
            {"name": CAPABILITY_NAME, "risk_class": "high", "contract_references": [reference]},
        ),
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
