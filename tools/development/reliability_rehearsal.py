"""Disposable R&D rehearsal using explicit real plugin sources; no network models.

Run with ``python -m tools.development.reliability_rehearsal --plugin-root PATH``.
The only substituted provider is the deterministic embedding test plugin. All
lifecycle, settings, authority, HTTP, maintenance and storage owners are real.
"""

from __future__ import annotations

import argparse
import json
import shutil
import tempfile
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.application.main import create_server_app
from branespace.app.services.extensions.management.settings import replace_plugin_settings
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.support.models import embedding_provider as embedding_fixture
from tests.support.models.embedding_provider import (
    FIXTURE_MODEL_ID,
    FIXTURE_PROVIDER_ID,
    FIXTURE_PROVIDER_PLUGIN_ID,
    build_model_embedding_fixture,
)
from tests.support.plugins.lifecycle import install_enable_activate_plugin

ROOT = Path(__file__).resolve().parents[2]
VECTOR = "ai.branespace.relevance.local_vector"
CRM = "ai.branespace.crm.simple"
MESSAGES = "ai.branespace.core.conversations"
API = "/api/v1/relevance-federations"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plugin-root", required=True, type=Path)
    parser.add_argument(
        "--work-dir", type=Path, help="Retain a new disposable directory for browser checks"
    )
    args = parser.parse_args()
    if args.work_dir:
        args.work_dir.mkdir(parents=True, exist_ok=False)
        rehearse(args.work_dir.resolve(), args.plugin_root.resolve(strict=True))
        return
    with tempfile.TemporaryDirectory(prefix="branespace-reliability-") as directory:
        rehearse(Path(directory), args.plugin_root.resolve(strict=True))


def rehearse(root: Path, plugin_root: Path) -> None:
    source = embedding_fixture._provider_runtime_source

    def unit_provider(**kwargs):
        return source(**kwargs).replace(
            'values = (float(index + 1), float(len(block["text"])), purpose_value, 1.0)',
            "values = (1.0, 0.0, 0.0, 0.0)",
        )

    # Match the actual vector plugin's declared unit-L2 space before activation.
    with (
        patch.object(embedding_fixture, "FIXTURE_NORMALIZATION", "unit_l2"),
        patch.object(embedding_fixture, "_provider_runtime_source", unit_provider),
    ):
        fixture = build_model_embedding_fixture(root)
    home, catalog = fixture.app_home, fixture.plugin_source_root
    for source in (ROOT / "plugins").iterdir():
        if source.is_dir() and not (catalog / source.name).exists():
            shutil.copytree(source, catalog / source.name)
    for name in ("relevance.local_vector", "crm.simple"):
        shutil.copytree(
            plugin_root / name,
            catalog / name,
            ignore=shutil.ignore_patterns(".git", ".venv", "__pycache__", "node_modules"),
        )
    for plugin_id in (VECTOR, CRM, MESSAGES):
        install_enable_activate_plugin(home, plugin_id, catalog)
    snapshots = {}
    for plugin_id, settings in (
        (
            VECTOR,
            {
                "embedding_target": {
                    "provider_id": FIXTURE_PROVIDER_ID,
                    "model_id": FIXTURE_MODEL_ID,
                }
            },
        ),
        (CRM, {"storage_mode": "local"}),
    ):
        snapshots[plugin_id] = replace_plugin_settings(
            home=home,
            plugin_source_roots=(catalog,),
            plugin_id=plugin_id,
            settings=settings,
            expected_revision=None,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
    print(
        "PASS normal install/enable/activate/settings: real vector, CRM and message source",
        flush=True,
    )

    # Deterministic bearer issuance is test-only; normal verification is unchanged.
    token = str(uuid4()) + str(uuid4())
    headers = {"Authorization": "Bearer " + token}

    def mount():
        with patch(
            "branespace.app.server.application.main._generate_http_command_authority_secret",
            return_value=token,
        ):
            app = create_server_app(app_home=home, plugin_source_roots=(catalog,))
        return TestClient(
            app, headers=headers
        ), app.state.services.relevance_federation_endpoint._maintenance_runtime

    client, maintenance = mount()

    def request(method, path, **kwargs):
        response = getattr(client, method)(path, **kwargs)
        assert response.status_code < 300, (path, response.status_code, response.text)
        return response.json()

    def routes():
        return request("get", API + "/maintenance-authorizations")["routes"]

    def indexes():
        return request("get", API + "/indexes")["indexes"]

    def drive():
        for _ in range(30):
            attempt = maintenance.run_once()
            if str(attempt.state) == "idle":
                return
        raise AssertionError("Maintenance did not reach idle within 30 transitions")

    def rebuild(source_id):
        item = next(item for item in indexes() if item["source_plugin_id"] == source_id)
        return request(
            "post",
            API + "/indexes/reindex",
            json={
                "source_plugin_id": source_id,
                "confirmation_digest": item["confirmation_digest"],
                "confirmed": True,
            },
        )

    def authorize():
        for source_id in [route["source_plugin_id"] for route in routes()]:
            # One exact model grant can satisfy several sources. Refresh after
            # each mutation rather than replaying their now-obsolete reviews.
            route = next(route for route in routes() if route["source_plugin_id"] == source_id)
            missing = route.get("embedding_permission")
            if missing:
                request(
                    "post",
                    API + "/embedding-authorizations/grant",
                    json={
                        "source_plugin_id": route["source_plugin_id"],
                        "authority_scope_digest": missing["authority_scope_digest"],
                        "embedding_binding_digest": missing["binding_digest"],
                        "authorize_exact_scope": True,
                    },
                )
        for route in routes():
            assert route["state"] in ("permission_needed", "authorized"), route
            request(
                "post",
                API + "/maintenance-authorizations/grant",
                json={
                    "source_plugin_id": route["source_plugin_id"],
                    "authority_scope_digest": route["authority_scope_digest"],
                    "authorize_exact_scope": True,
                },
            )

    assert all(item["state"] == "permission_needed" for item in indexes()), indexes()
    assert fixture.provider_call_count == 0
    print("PASS inspection before authorization performs no model calls", flush=True)
    authorize()

    records = request("get", "/api/v1/domain-record-types")["record_types"]
    account = next(item for item in records if item["record_type_id"] == "crm.account.v1")
    action_id = str(uuid4())
    request(
        "post",
        "/api/v1/domain-records/create",
        headers={"Idempotency-Key": action_id},
        json={
            "declaring_plugin_id": CRM,
            "record_type_id": account["record_type_id"],
            "declaration_digest": account["declaration_digest"],
            "action_id": action_id,
            "document": {"name": "Disposable reliability account", "lifecycle_stage": "prospect"},
        },
    )
    maintenance.reconcile()
    drive()
    assert all(item["state"] == "ready" for item in indexes()), indexes()
    assert fixture.provider_call_count > 0
    print("PASS authorized historical record indexing and generation promotion", flush=True)
    calls = fixture.provider_call_count
    client.close()
    client, maintenance = mount()
    assert all(item["state"] == "ready" for item in indexes()), indexes()
    assert fixture.provider_call_count == calls
    print(
        "PASS process composition restart preserves promoted indexes without model calls",
        flush=True,
    )

    rebuild(CRM)
    maintenance.run_once()  # A real provider checkpoint, before final promotion.
    route = next(route for route in routes() if route["source_plugin_id"] == CRM)
    request(
        "post",
        API + "/maintenance-authorizations/revoke",
        json={
            "source_plugin_id": CRM,
            "authority_scope_digest": route["authority_scope_digest"],
            "revoke_exact_scope": True,
        },
    )
    calls = fixture.provider_call_count
    client.close()
    client, maintenance = mount()
    drive()
    assert fixture.provider_call_count == calls
    assert (
        next(item for item in indexes() if item["source_plugin_id"] == CRM)["state"]
        == "permission_needed"
    )
    authorize()
    rebuild(CRM)
    drive()
    assert all(item["state"] == "ready" for item in indexes()), indexes()
    print(
        "PASS partial rebuild/revoke/restart blocks further embedding; explicit regrant/rebuild recovers",
        flush=True,
    )

    client.close()
    manifest_path = catalog / "relevance.local_vector" / "plugin.json"
    manifest = json.loads(manifest_path.read_text())
    original_version = manifest["version"]
    major, minor, patch_number = original_version.split(".")
    manifest["version"] = f"{major}.{minor}.{int(patch_number) + 1}"
    manifest_path.write_text(json.dumps(manifest))
    install_enable_activate_plugin(home, VECTOR, catalog)
    client, maintenance = mount()
    assert all(
        route["reason_code"] == "relevance.maintenance.settings_release_stale" for route in routes()
    ), routes()
    assert fixture.provider_call_count >= calls
    before_review = fixture.provider_call_count
    saved = snapshots[VECTOR]
    reviewed = replace_plugin_settings(
        home=home,
        plugin_source_roots=(catalog,),
        plugin_id=VECTOR,
        settings=saved.settings,
        expected_revision=saved.revision,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    assert reviewed.settings == saved.settings
    assert reviewed.plugin_version == manifest["version"]
    # The unchanged model binding keeps its independent grant; the changed
    # relevance release requires new exact source-maintenance authorization.
    assert all(route["state"] == "permission_needed" for route in routes()), routes()
    assert fixture.provider_call_count == before_review
    authorize()
    assert all(item["needs_reindex"] for item in indexes()), indexes()
    maintenance.reconcile()
    assert fixture.provider_call_count == before_review
    for item in indexes():
        rebuild(item["source_plugin_id"])
    drive()
    assert all(item["state"] == "ready" for item in indexes()), indexes()
    print(
        "PASS real version upgrade preserves settings, requires review/new grants/explicit rebuild",
        flush=True,
    )
    previous = [maintenance.service.read_recovery_record(item["job_id"]) for item in indexes()]
    assert all(record.ranking_descriptor.dimensions == 4 for record in previous)
    client.close()
    provider_manifest = fixture.provider_manifest_path
    provider = json.loads(provider_manifest.read_text())
    provider["version"] = "0.1.1"
    provider_manifest.write_text(json.dumps(provider))
    runtime_path = provider_manifest.parent / "runtime.py"
    runtime_path.write_text(
        runtime_path.read_text()
        .replace(FIXTURE_MODEL_ID, "deterministic.embed.v2")
        .replace('"dimensions": 4', '"dimensions": 8')
        .replace("(1.0, 0.0, 0.0, 0.0)", "(1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)")
        .replace('"<ffff"', '"<ffffffff"')
    )
    install_enable_activate_plugin(home, FIXTURE_PROVIDER_PLUGIN_ID, catalog)
    replace_plugin_settings(
        home=home,
        plugin_source_roots=(catalog,),
        plugin_id=VECTOR,
        settings={
            "embedding_target": {
                "provider_id": FIXTURE_PROVIDER_ID,
                "model_id": "deterministic.embed.v2",
            }
        },
        expected_revision=reviewed.revision,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    client, maintenance = mount()
    calls = fixture.provider_call_count
    assert all(item["state"] == "permission_needed" for item in indexes()), indexes()
    assert fixture.provider_call_count == calls
    authorize()
    for item in indexes():
        assert item["needs_reindex"]
        rebuild(item["source_plugin_id"])
    drive()
    assert all(item["state"] == "ready" for item in indexes()), indexes()
    for item in indexes():
        record = maintenance.service.read_recovery_record(item["job_id"])
        assert record.ranking_descriptor.dimensions == 8
        assert record.authorization.target_generation.base_generation_digest is None
    for record in previous:
        historical = maintenance.service.read_recovery_record(record.job_id)
        assert historical.authorization == record.authorization
        assert historical.ranking_descriptor == record.ranking_descriptor
        assert historical.checkpoint == record.checkpoint
    print(
        "PASS model/release/dimension change isolates generations and preserves historic 4D records",
        flush=True,
    )
    print(
        json.dumps({"embedding_calls": fixture.provider_call_count, "indexes": len(indexes())}),
        flush=True,
    )
    client.close()


if __name__ == "__main__":
    main()
