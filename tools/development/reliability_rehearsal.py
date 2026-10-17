"""Disposable R&D rehearsal using explicit real plugin sources; no network models.

Run with ``python -m tools.development.reliability_rehearsal --plugin-root PATH``.
Model providers are deterministic local embedding and retention fixtures. All
lifecycle, settings, authority, HTTP, maintenance and storage owners are real.
"""

from __future__ import annotations

import argparse
import json
import shutil
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.server.application.main import create_server_app
from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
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
    storage = select_core_storage(home).conversation_storage()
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
            storage_provider=storage,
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
        # This fixture drives maintenance manually rather than entering lifespan.
        # Run the same bounded query-owner startup reconciliation before reporting.
        query = app.state.services.spatial_semantic_neighborhood_endpoint._query
        assert query._settlement_recovery.reconcile_once()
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

    def drive(*, healthy=False):
        for _ in range(30):
            attempt = maintenance.run_once()
            if healthy:
                assert str(attempt.state) not in ("retry", "outcome_unknown"), attempt.reason_code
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
    # A real conversation source must keep advancing while its shadow index
    # is being built. Canonical turn lifecycle uses a deterministic run fixture.
    from branespace.app.services.relevance.maintenance import worker_protocol
    from branespace.kernel.domain.agents.sessions.session_turns import new_worker_generation_id
    from tests.support.agents.runs.session_facts import (
        begin_canonical_agent_run,
        finish_canonical_agent_run,
    )
    from tests.support.agents.runs.session_service import configured_service

    sessions, preset_id, preset_revision = configured_service(root)
    assert sessions.app_home == home
    scope = "test:reliability-conversation"
    session_id = sessions.create_session(
        command_origin="local.http",
        authority_scope=scope,
        idempotency_key=str(uuid4()),
    ).session.session_id

    def submit():
        return sessions.submit_turn(
            session_id=session_id,
            preset_id=preset_id,
            preset_revision=preset_revision,
            model_id=None,
            text_blocks=("Disposable conversation question",),
            command_origin="local.http",
            authority_scope=scope,
            idempotency_key=str(uuid4()),
        ).turn

    def complete():
        generation = new_worker_generation_id()
        claimed = sessions.claim_next_turn(generation_id=generation)
        assert claimed is not None
        run = begin_canonical_agent_run(
            app_home=home,
            authority_scope=scope,
            idempotency_key=f"agent-session-turn-{claimed.turn_id}",
            agent_provider_id=claimed.selection.agent_provider_id,
            model_provider_id=claimed.selection.model_provider_id,
            model_id=claimed.selection.model_id,
            execution_profile=claimed.execution_profile,
            request_payload={
                "schema_version": 1,
                "goal": [{"type": "text", "text": "Disposable conversation question"}],
            },
        )
        history = sessions.read_bounded_conversation_history(
            claimed=claimed,
            generation_id=generation,
            authority_revalidator=lambda _session, _scope: None,
        )
        result = finish_canonical_agent_run(run, outcome="completed")
        sessions.complete_turn(
            claimed=claimed,
            generation_id=generation,
            response_payload={
                "schema_version": 1,
                "job_id": result.lifecycle.job_id,
                "run_id": result.lifecycle.run_id,
                "move_id": result.lifecycle.move_id,
                "output": [{"type": "text", "text": "Disposable conversation answer"}],
            },
            agent_run_invocation_id=result.invocation_id,
            model_invocation_terminal_event_id=result.model_terminal_event_id,
            model_input_message_ids=tuple(message.message_id for message in history.messages),
            agent_run_authority_scope=scope,
        )

    submit()
    complete()
    maintenance.reconcile()
    drive(healthy=True)
    submit()
    maintenance.reconcile()
    assert str(maintenance.run_once().state) == "seeded"
    complete()  # source target advances after seeding, before applying the batch
    maintenance.reconcile()
    drive(healthy=True)
    submit()
    maintenance.reconcile()
    original_embed = worker_protocol._invoke_presealed_model_embedding
    completed_during_embedding = False

    def embed_with_new_output(**kwargs):
        nonlocal completed_during_embedding
        result = original_embed(**kwargs)
        if not completed_during_embedding:
            completed_during_embedding = True
            complete()  # canonical output arrives while an index batch is in flight
        return result

    with patch.object(worker_protocol, "_invoke_presealed_model_embedding", embed_with_new_output):
        drive(healthy=True)
    assert completed_during_embedding
    maintenance.reconcile()
    drive(healthy=True)
    assert all(item["state"] == "ready" for item in indexes()), indexes()
    assert request("get", "/api/v1/operational-status")["unresolved_count"] == 0
    print(
        "PASS three canonical turns, target coalescing and output during embedding without an incident",
        flush=True,
    )
    submit()
    maintenance.reconcile()
    original_invoke = maintenance.service._worker_invoker.invoke
    completed_during_finalization = False

    def finalize_with_new_output(**kwargs):
        nonlocal completed_during_finalization
        result = original_invoke(**kwargs)
        if (
            kwargs["operation"].operation_kind.value == "finalize"
            and not completed_during_finalization
        ):
            completed_during_finalization = True
            complete()  # the finished shadow is obsolete before Core can promote it
        return result

    with patch.object(maintenance.service._worker_invoker, "invoke", finalize_with_new_output):
        drive(healthy=True)
    assert completed_during_finalization
    maintenance.reconcile()
    drive(healthy=True)
    assert all(item["state"] == "ready" for item in indexes()), indexes()
    assert request("get", "/api/v1/operational-status")["unresolved_count"] == 0
    print("PASS output during finalization replaces the obsolete shadow safely", flush=True)

    # Fail dispatch after the operation is sealed, advancing the source before
    # recovery. Mere append-only source growth is valid for a bounded sealed
    # batch; it is not a refusal fixture. The explicit pre-entry failure below
    # must prove non-dispatch and settle using the original and successor proof.
    from branespace.app.services.operational_failures import relevance as failures

    submit()
    maintenance.reconcile()
    assert str(maintenance.run_once().state) == "seeded"
    before_abort = fixture.provider_call_count

    def advance_before_dispatch(**kwargs):
        assert kwargs["request"].payload["phase"] == "execute"
        assert kwargs["operation"].operation_kind.value == "apply"
        complete()
        raise ConnectionError("deterministic refusal before provider entry")

    with patch.object(maintenance.service._worker_invoker, "invoke", advance_before_dispatch):
        refused = maintenance.run_once()
    assert str(refused.state) == "retry", refused
    assert fixture.provider_call_count == before_abort
    assert str(maintenance.run_once().state) == "invalidated"
    aborted = maintenance.service.read_recovery_record(refused.job_id)
    assert aborted.terminal_provider_outcome == "not_committed"
    assert fixture.provider_call_count == before_abort
    maintenance.reconcile()
    # Retain the exact pre-fix incident to exercise recovery on the next mount.
    with patch.object(failures, "_resolve_promotion"):
        drive(healthy=True)
    assert all(item["state"] == "ready" for item in indexes()), indexes()
    retained = request("get", "/api/v1/operational-status")
    assert retained["mode"] == "alternate" and retained["unresolved_count"] == 1
    calls = fixture.provider_call_count
    client.close()
    client, maintenance = mount()
    assert failures.reconcile_existing_indexing_failures(maintenance.service)
    assert request("get", "/api/v1/operational-status")["mode"] == "normal"
    assert fixture.provider_call_count == calls
    assert maintenance.service.read_recovery_record(aborted.job_id) == aborted
    print(
        "PASS pre-dispatch source advance, exact abort, successor and restart clear only proved incident",
        flush=True,
    )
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

    # Reproduce the retained pre-dispatch hole, then recover through a newer
    # activated release. No private table repair or effect replay is allowed.
    submit()
    maintenance.reconcile()
    assert str(maintenance.run_once().state) == "seeded"
    complete()
    maintenance.reconcile()
    before_fault = fixture.provider_call_count
    with patch.object(
        maintenance.service._worker_invoker, "invoke", side_effect=ConnectionError("fixture")
    ):
        failed = maintenance.run_once()
    assert str(failed.state) == "retry"
    assert fixture.provider_call_count == before_fault
    assert request("get", "/api/v1/operational-status")["unresolved_count"] == 1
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
    assert str(maintenance.run_once().state) == "outcome_unknown"
    frozen = maintenance.service.read_recovery_record(failed.job_id)
    assert fixture.provider_call_count == before_fault
    assert fixture.provider_call_count >= calls
    before_review = fixture.provider_call_count
    saved = snapshots[VECTOR]
    reviewed = replace_plugin_settings(
        storage_provider=storage,
        home=home,
        plugin_source_roots=(catalog,),
        plugin_id=VECTOR,
        settings=saved.settings,
        expected_revision=saved.revision,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    assert reviewed.settings == saved.settings
    assert reviewed.plugin_version == manifest["version"]
    # Source-wide uncertainty blocks compatibility reuse and new authorization
    # across releases until the operator retires the exact unfinished index.
    reviewed_routes = {route["source_plugin_id"]: route for route in routes()}
    assert reviewed_routes[MESSAGES]["reason_code"] == "relevance.maintenance.route_unavailable"
    assert reviewed_routes[CRM]["state"] == "permission_needed"
    assert fixture.provider_call_count == before_review
    failure = request("get", "/api/v1/operational-status")["failures"][0]
    assert any(
        action["id"] == "rebuild_index" and action["available"] for action in failure["actions"]
    )
    retired = request(
        "post",
        f"/api/v1/operational-failures/{failure['id']}/actions",
        json={
            "action_id": "rebuild_index",
            "expected_revision": failure["revision"],
            "request_id": str(uuid4()),
        },
    )
    assert retired["resolved"], retired
    assert maintenance.service.read_recovery_record(failed.job_id) == frozen
    assert fixture.provider_call_count == before_fault
    assert all(route["state"] == "permission_needed" for route in routes()), routes()
    authorize()
    maintenance.reconcile()
    assert fixture.provider_call_count == before_review
    # Unchanged source/vector semantics admit fresh Jobs with the retained base.
    # Retirement is explicit; it neither grants nor dispatches that later work.
    drive(healthy=True)
    assert all(item["state"] == "ready" for item in indexes()), indexes()
    assert request("get", "/api/v1/operational-status")["unresolved_count"] == 0
    print(
        "PASS explicit retirement unlocks upgrade review; fresh grants and Jobs preserve old uncertainty",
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
        storage_provider=storage,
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
    rehearse_query_admission(client, session_id)
    rehearse_query_during_maintenance(client, session_id, maintenance)
    drive(healthy=True)
    assert all(item["state"] == "ready" for item in indexes()), indexes()
    # Match the reported installation as well as the richer CRM fixture: a
    # conversation-only node still has relevance, but no record presentation.
    disable_plugin(
        storage_provider=storage,
        home=home,
        plugin_id=CRM,
        plugin_source_roots=(catalog,),
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    client.close()
    client, maintenance = mount()
    assert request("get", "/api/v1/domain-record-types")["record_types"] == []
    submit()
    complete()
    maintenance.reconcile()
    before_pending_reads = fixture.provider_call_count
    for path, limit_key in (
        (API + "/query", "max_results"),
        ("/api/v1/spatial-semantic-neighborhoods/paged-query", "page_size"),
    ):
        response = client.post(path, json={"focus_session_id": session_id, limit_key: 24})
        assert response.status_code == 425, response.text
        assert response.headers["retry-after"] == "2"
    assert fixture.provider_call_count == before_pending_reads
    drive(healthy=True)
    ready = request(
        "post", API + "/query", json={"focus_session_id": session_id, "max_results": 24}
    )
    assert ready["state"] == "complete" and ready["results"] == [], ready
    assert request("get", "/api/v1/operational-status")["unresolved_count"] == 0
    print(
        "PASS real record-plugin disable, conversation-only catalog, pending reads without effects, and ready recovery",
        flush=True,
    )
    session_id = sessions.create_session(
        command_origin="local.http", authority_scope=scope, idempotency_key=str(uuid4())
    ).session.session_id
    submit()
    complete()
    maintenance.reconcile()
    drive(healthy=True)
    positive = request(
        "post", API + "/query", json={"focus_session_id": session_id, "max_results": 24}
    )
    assert positive["state"] == "complete" and positive["results"], positive
    print("PASS real cross-conversation relevance with validated nonempty claims", flush=True)
    client, maintenance = rehearse_query_availability(client, session_id, fixture, mount)
    from tools.development.selected_memory_rehearsal import rehearse_memory

    client, maintenance = rehearse_memory(
        home=home,
        catalog=catalog,
        plugin_root=plugin_root,
        storage=storage,
        client=client,
        mount=mount,
        session_id=session_id,
        fixture=fixture,
    )
    print(
        json.dumps({"embedding_calls": fixture.provider_call_count, "indexes": len(indexes())}),
        flush=True,
    )
    client.close()


def rehearse_query_availability(client, session_id, fixture, mount):
    """Observe real failure boundaries, restart, then independent HTTP query recovery."""
    from branespace.app.services.relevance.persistence.provider_query import (
        SelectedProjectionQueryController,
    )
    from branespace.app.services.relevance.query import local_execution
    from branespace.data_layer.sqlite.database.manager import (
        SQLiteDatabaseSessionFactory,
        database_path,
    )
    from branespace.data_layer.sqlite.operational_failures.store import (
        SQLiteOperationalFailureStore,
    )
    from branespace.data_layer.sqlite.relevance.queries.store import (
        SQLiteRelevanceQueryOperationStore,
    )

    path = "/api/v1/spatial-semantic-neighborhoods/paged-query"
    body = {"focus_session_id": session_id, "page_size": 24}
    before = fixture.provider_call_count
    with patch.object(
        local_execution,
        "SelectedProjectionQueryController",
        side_effect=RuntimeError("disposable database setup failure"),
    ):
        failed = client.post(path, json=body)
    assert failed.status_code == 503, failed.text
    assert fixture.provider_call_count == before
    assert client.get("/api/v1/operational-status").json()["unresolved_count"] == 0
    with patch.object(
        SelectedProjectionQueryController,
        "with_snapshot",
        side_effect=RuntimeError("disposable dispatched query failure"),
    ):
        failed = client.post(path, json=body)
    assert failed.status_code == 503, failed.text
    status = client.get("/api/v1/operational-status").json()
    assert status["unresolved_count"] == 1, status
    sessions = SQLiteDatabaseSessionFactory(database_path(fixture.app_home))
    with sessions.readonly() as connection:
        (incident,) = SQLiteOperationalFailureStore(connection).list_active()
        operation_id = incident.evidence[0].target_id.removeprefix("capability-invocation:")
        original = SQLiteRelevanceQueryOperationStore(connection).get(operation_id)
        assert original.state.value == "outcome_unknown"
    client.close()
    client, maintenance = mount()
    assert client.get("/api/v1/operational-status").json()["unresolved_count"] == 1
    timings = []
    for _ in range(3):
        started = time.perf_counter()
        recovered = client.post(path, json=body)
        timings.append(round(time.perf_counter() - started, 4))
        assert recovered.status_code == 200, recovered.text
        assert recovered.json()["state"] == "ready", recovered.json()
    assert client.get("/api/v1/operational-status").json()["mode"] == "normal"
    with sessions.readonly() as connection:
        assert SQLiteRelevanceQueryOperationStore(connection).get(operation_id) == original
        resolved = SQLiteOperationalFailureStore(connection).get(incident.failure_id)
        assert not resolved.active and resolved.observation == incident.observation
    print(
        "PASS database setup is not dispatch; restart preserves uncertainty; "
        "new same-scope query restores availability",
        flush=True,
    )
    print(
        json.dumps(
            {"warm_query_seconds": timings, "model_provider": "deterministic local fixture"}
        ),
        flush=True,
    )
    return client, maintenance


def rehearse_query_admission(client, session_id: str) -> None:
    """Overlap real queries at the exact durable nonce boundary, without model substitutes here."""
    query = client.app.state.services.spatial_semantic_neighborhood_endpoint._query
    inspection = client.get(API + "/authorizations", params={"focus_session_id": session_id})
    assert inspection.status_code == 200, inspection.text
    for route in inspection.json()["routes"]:
        if route["state"] != "permission_needed":
            continue
        grant = client.post(
            API + "/authorizations/grant",
            json={
                "focus_session_id": session_id,
                "source_plugin_id": route["source_plugin_id"],
                "authority_scope_digest": route["authority_scope_digest"],
                "authorize_exact_scope": True,
            },
        )
        assert grant.status_code == 200, grant.text
    path = "/api/v1/spatial-semantic-neighborhoods/paged-query"
    body = {"focus_session_id": session_id, "page_size": 24}
    initial = client.post(path, json=body)
    assert initial.status_code == 200, initial.text
    # With one retained conversation there are no cross-conversation candidates.
    assert initial.json()["state"] == "empty"
    entered, release = Event(), Event()
    consume = query._consume_operation_nonce

    def hold_first_dispatch(*args, **kwargs):
        accepted = consume(*args, **kwargs)
        if accepted and not entered.is_set():
            entered.set()
            assert release.wait(10), "query admission fixture did not release"
        return accepted

    with (
        patch.object(query, "_consume_operation_nonce", hold_first_dispatch),
        ThreadPoolExecutor(2) as pool,
    ):
        first = pool.submit(client.post, path, json=body)
        try:
            assert entered.wait(10), "query admission fixture did not enter"
            refused = client.post(path, json=body)
            assert refused.status_code == 429, refused.text
            assert refused.json() == {"detail": "relevance.query_busy"}
            assert refused.headers["retry-after"] == "2"
        finally:
            release.set()
        completed = first.result(timeout=20)
        assert completed.status_code == 200, completed.text
    recovered = client.post(path, json=body)
    assert recovered.status_code == 200, recovered.text
    assert recovered.json()["state"] == "empty"
    assert client.get("/api/v1/operational-status").json()["unresolved_count"] == 0
    print(
        "PASS overlapping real queries refuse before dispatch and recover without reindexing",
        flush=True,
    )


def rehearse_query_during_maintenance(client, session_id: str, maintenance) -> None:
    """Queue a query during a selected-store CRM write, then finish after commit."""
    from branespace.app.services.relevance.persistence.provider_state import (
        SelectedProjectionStateController,
    )

    catalog = client.get("/api/v1/domain-record-types")
    assert catalog.status_code == 200, catalog.text
    account = next(
        item
        for item in catalog.json()["record_types"]
        if item["record_type_id"] == "crm.account.v1"
    )
    action_id = str(uuid4())
    created = client.post(
        "/api/v1/domain-records/create",
        headers={"Idempotency-Key": action_id},
        json={
            "declaring_plugin_id": CRM,
            "record_type_id": account["record_type_id"],
            "declaration_digest": account["declaration_digest"],
            "action_id": action_id,
            "document": {"name": "Concurrent indexing account", "lifecycle_stage": "prospect"},
        },
    )
    assert created.status_code < 300, created.text
    maintenance.reconcile()
    entered, release = Event(), Event()
    transaction = SelectedProjectionStateController.with_transaction

    def hold_write(controller, work):
        def held(database):
            result = work(database)
            if not entered.is_set():
                entered.set()
                assert release.wait(4), "concurrent query did not release indexing writer"
            return result

        return transaction(controller, held)

    with (
        patch.object(SelectedProjectionStateController, "with_transaction", hold_write),
        ThreadPoolExecutor(2) as pool,
    ):
        attempt = pool.submit(maintenance.run_once)
        try:
            assert entered.wait(10), "maintenance did not enter a provider write"
            query = pool.submit(
                client.post,
                "/api/v1/spatial-semantic-neighborhoods/paged-query",
                json={
                    "focus_session_id": session_id,
                    "page_size": 24,
                },
            )
        finally:
            # The query's durable admission uses this same database writer.
            # Release maintenance before waiting for the full HTTP operation.
            release.set()
        response = query.result(timeout=20)
        assert response.status_code == 200, response.text
        assert response.json()["state"] == "empty", response.json()
        result = attempt.result(timeout=10)
        assert str(result.state) not in ("retry", "outcome_unknown"), result.reason_code
    status = client.get("/api/v1/operational-status")
    assert status.status_code == 200 and status.json()["unresolved_count"] == 0, status.text
    print(
        "PASS selected-store indexing and queued query finish after commit without operational failure",
        flush=True,
    )


if __name__ == "__main__":
    main()
