from __future__ import annotations

import asyncio
import io
import json
import shutil
import socket
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.cli.main import main as cli_main
from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.server.features.spatial_semantic_neighborhoods.composition import (
    AppSpatialSemanticNeighborhoodEndpoint,
)
from branespace.app.services.agents.composition_presets import (
    create_agent_run_composition_preset,
)
from branespace.app.services.agents.sessions import AgentSessionService
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadState,
    load_and_mount_plugin_runtime,
    load_plugin_runtime_providers,
)
from branespace.app.services.governance.capabilities.invocations.dtos import (
    CapabilityProviderInvocationResult,
)
from branespace.app.services.relevance import record_neighborhoods as records
from branespace.app.services.relevance.spatial_neighborhoods import (
    SpatialSemanticNeighborhoodService,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnRecord,
    new_worker_generation_id,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.kernel.domain.spatial.semantic_neighborhood_rank import (
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_RESPONSE_SCHEMA_ID,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_SCHEMA_VERSION,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.substrate.status import (
    KernelStatus,
    StatusCheck,
    StatusState,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.integration.spatial.spatial_adversarial_fixtures import (
    _activated_local_lexical_runtime,
    _spatial_storage,
)
from tests.support.agents.runs.session_facts import (
    begin_canonical_agent_run,
    finish_canonical_agent_run,
)
from tests.support.http.fakes import StaticStatusService

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
CORE_PLUGIN_SOURCE_ROOT = REPOSITORY_ROOT / "plugins"
EXTERNAL_PLUGIN_SOURCE_ROOT = REPOSITORY_ROOT.parent / "branespace_plugins"
LOCAL_LEXICAL_PLUGIN_ID = "ai.branespace.spatial.local_lexical"
LOCAL_LEXICAL_PROVIDER_ID = "ai.branespace.spatial.local_lexical.default"
AUTHORITY_SCOPE = "test:disposable-spatial-neighborhood"
AUTHORIZATION = {"Authorization": "Bearer disposable-local-authority"}
PATH = "/api/v1/spatial-semantic-neighborhoods/query"
PRESET_ID = "preset_22222222222222222222222222222222"
ARCHIVED_SENTINEL = "ARCHIVED-VON-NEUMANN-SENTINEL"
FAILED_SENTINEL = "FAILED-VON-NEUMANN-SENTINEL"


class DisposableSpatialSemanticNeighborhoodRehearsalTests(unittest.TestCase):
    def test_paged_query_uses_the_selected_store_for_local_ranking(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, revision = _configured_service(Path(tmpdir))
            home = service.app_home
            with closing(service):
                focus, candidate = (
                    _complete_session(
                        service,
                        preset_id=preset_id,
                        preset_revision=revision,
                        suffix=suffix,
                        prompt="How does lexical ranking work?",
                        output=f"Local lexical ranking example for {suffix}",
                    )
                    for suffix in ("focus", "candidate")
                )
            with _activated_local_lexical_runtime(home) as (roots, runtime):
                endpoint = AppSpatialSemanticNeighborhoodEndpoint(
                    app_home=home,
                    storage_provider=_spatial_storage(home, runtime),
                    plugin_source_roots=roots,
                    runtime_loading_result=runtime,
                )
                result = endpoint.paged_query(
                    focus_session_id=focus.conversation_id,
                    focus_turn_id=None,
                    page_size=1,
                    cursor=None,
                    caller_coordinate=AUTHORITY_SCOPE,
                )
            self.assertEqual(result.state, "ready")
            self.assertEqual(len(result.edges), 1)
            self.assertEqual(
                {node.session_id for node in result.nodes},
                {focus.conversation_id, candidate.conversation_id},
            )

    def test_standalone_record_queries_refuse_a_different_workspace_history(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, revision = _configured_service(Path(tmpdir))
            with closing(service):
                focus = _complete_session(
                    service,
                    preset_id=preset_id,
                    preset_revision=revision,
                    suffix="focus",
                    prompt="Which workspace owns these records?",
                    output="Use the conversation workspace.",
                )
            other = ensure_home(Path(tmpdir) / "other")
            initialize_selected_core(other)
            options = dict(
                storage_provider=_spatial_storage(service.app_home),
                plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
            )
            query = dict(
                focus_session_id=focus.conversation_id, command_origin=LOCAL_HTTP_COMMAND_ORIGIN
            )
            first = records.SpatialSemanticRecordNeighborhoodQuery(**query)
            paged = records.SpatialSemanticRecordNeighborhoodV2Query(
                **query, caller_coordinate=AUTHORITY_SCOPE
            )
            with self.subTest(version=1):
                v1 = records.SpatialSemanticRecordNeighborhoodService
                result = v1(app_home=service.app_home, **options).query(first)
                self.assertEqual(result.reason_code, "provider_unavailable")
                with self.assertRaises(records.SpatialSemanticRecordNeighborhoodUnavailable):
                    v1(app_home=other, **options).query(first)
            with self.subTest(version=2):
                v2 = records.SpatialSemanticRecordNeighborhoodV2Service
                result = v2(app_home=service.app_home, **options).paged_query(paged)
                self.assertEqual(result.reason_code, "provider_unavailable")
                with self.assertRaises(records.SpatialSemanticRecordNeighborhoodUnavailable):
                    v2(app_home=other, **options).paged_query(paged)

    @patch.object(
        socket.socket,
        "connect",
        side_effect=AssertionError("the real local provider attempted network I/O"),
    )
    def test_staged_bundle_plugin_survives_restart_and_runs_through_http(
        self,
        _connect: object,
    ) -> None:
        self.assertTrue(
            (EXTERNAL_PLUGIN_SOURCE_ROOT / "spatial.local_lexical" / "plugin.json").is_file(),
            "the dedicated local lexical plugin repository is unavailable",
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            bundle_root = root / "verified-release-bundle"
            source_roots = _stage_spatial_release_catalogs(bundle_root)
            self.assertNotIn(EXTERNAL_PLUGIN_SOURCE_ROOT, source_roots)
            service, preset_id, preset_revision = _configured_service(root)
            focus = _complete_session(
                service,
                preset_id=preset_id,
                preset_revision=preset_revision,
                suffix="real-provider-focus",
                prompt="John von Neumann",
                output="John von Neumann computing",
            )
            installed = install_plugin(
                home=service.app_home,
                plugin_id=LOCAL_LEXICAL_PLUGIN_ID,
                plugin_source_roots=source_roots,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            enabled = enable_plugin(
                home=service.app_home,
                plugin_id=LOCAL_LEXICAL_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            activated = activate_plugin(
                home=service.app_home,
                plugin_id=LOCAL_LEXICAL_PLUGIN_ID,
                plugin_source_roots=source_roots,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            self.assertEqual(installed.state, "installed")
            self.assertEqual(enabled.state, "enabled")
            self.assertTrue(activated.activated, activated.failure_detail)

            initial_runtime = load_and_mount_plugin_runtime(
                home=service.app_home,
                plugin_source_roots=source_roots,
            )
            asyncio.run(initial_runtime.start())
            try:
                plugin_result = next(
                    result
                    for result in initial_runtime.loading_result.plugin_results
                    if result.plugin_id == LOCAL_LEXICAL_PLUGIN_ID
                )
                self.assertIs(plugin_result.state, PluginRuntimeLoadState.LOADED)
                expected_provider_ids = (
                    LOCAL_LEXICAL_PROVIDER_ID,
                    "ai.branespace.spatial.local_lexical.neighborhood_v2",
                    "ai.branespace.spatial.local_lexical.semantic_record",
                    "ai.branespace.spatial.local_lexical.semantic_record_v2",
                )
                self.assertEqual(plugin_result.provider_ids, expected_provider_ids)
                self.assertEqual(
                    plugin_result.provider_handler_ids,
                    expected_provider_ids,
                )
            finally:
                asyncio.run(initial_runtime.stop())

            restarted_runtime = load_and_mount_plugin_runtime(
                home=service.app_home,
                plugin_source_roots=source_roots,
            )
            asyncio.run(restarted_runtime.start())
            try:
                restarted_plugin_result = next(
                    result
                    for result in restarted_runtime.loading_result.plugin_results
                    if result.plugin_id == LOCAL_LEXICAL_PLUGIN_ID
                )
                self.assertIs(
                    restarted_plugin_result.state,
                    PluginRuntimeLoadState.LOADED,
                )

                endpoint = AppSpatialSemanticNeighborhoodEndpoint(
                    storage_provider=_spatial_storage(
                        service.app_home, restarted_runtime.loading_result
                    ),
                    app_home=service.app_home,
                    plugin_source_roots=source_roots,
                    runtime_loading_result=restarted_runtime.loading_result,
                )
                client = TestClient(_http_app(endpoint))
                request = {
                    "focus_session_id": focus.conversation_id,
                    "max_neighbors": 24,
                }
                empty = client.post(PATH, headers=AUTHORIZATION, json=request)
                self.assertEqual(empty.status_code, 200, empty.text)
                self.assertEqual(empty.json()["state"], "empty")
                self.assertEqual(
                    empty.json()["provider_id"],
                    LOCAL_LEXICAL_PROVIDER_ID,
                )
                self.assertEqual(
                    empty.json()["provider_plugin_id"],
                    LOCAL_LEXICAL_PLUGIN_ID,
                )

                candidate = _complete_session(
                    service,
                    preset_id=preset_id,
                    preset_revision=preset_revision,
                    suffix="staged-provider-candidate",
                    prompt="John von Neumann architecture",
                    output="John von Neumann memory architecture",
                )
                first = client.post(PATH, headers=AUTHORIZATION, json=request)
                second = client.post(PATH, headers=AUTHORIZATION, json=request)
                cli_code, cli_stdout, cli_stderr = _run_cli(
                    [
                        "spatial",
                        "neighborhood",
                        focus.conversation_id,
                        "--max-neighbors",
                        "24",
                        "--home",
                        str(service.app_home),
                        "--plugin-source-root",
                        str(source_roots[0]),
                        "--plugin-source-root",
                        str(source_roots[1]),
                    ]
                )
            finally:
                asyncio.run(restarted_runtime.stop())

        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(cli_code, 0, cli_stdout + cli_stderr)
        self.assertEqual(cli_stderr, "")
        self.assertIn("state: ready", cli_stdout)
        self.assertIn(f'provider_id: "{LOCAL_LEXICAL_PROVIDER_ID}"', cli_stdout)
        self.assertIn(f'provider_plugin_id: "{LOCAL_LEXICAL_PLUGIN_ID}"', cli_stdout)
        self.assertIn("neighbors: 2", cli_stdout)
        self.assertEqual(first.headers["cache-control"], "no-store")
        self.assertEqual(first.json(), second.json())
        payload = first.json()
        self.assertEqual(payload["state"], "ready")
        self.assertEqual(payload["provider_id"], LOCAL_LEXICAL_PROVIDER_ID)
        self.assertEqual(payload["provider_plugin_id"], LOCAL_LEXICAL_PLUGIN_ID)

        nodes = {node["brane_id"]: node for node in payload["nodes"]}
        self.assertEqual(
            {nodes[edge["target_brane_id"]]["session_id"] for edge in payload["edges"]},
            {candidate.conversation_id},
        )
        self.assertEqual(
            sorted(edge["score"] for edge in payload["edges"]),
            [0.7375, 0.841072],
        )
        self.assertEqual(
            [edge["rank"] for edge in payload["edges"]],
            [1, 2],
        )
        _assert_no_private_spatial_material(self, payload)

    @patch.object(
        socket.socket,
        "connect",
        side_effect=AssertionError("the disposable rehearsal attempted network I/O"),
    )
    def test_two_durable_sessions_reopen_as_stable_cross_session_neighborhood(
        self,
        _connect: object,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = _configured_service(Path(tmpdir))
            focus = _complete_session(
                service,
                preset_id=preset_id,
                preset_revision=preset_revision,
                suffix="focus",
                prompt="Who was John von Neumann?",
                output=(
                    "John von Neumann was a mathematician who helped shape modern "
                    "computing, game theory, and quantum mechanics."
                ),
            )

            reopened = AgentSessionService(
                app_home=service.app_home,
                plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
            )
            self.assertEqual(
                reopened.get_turn(
                    session_id=focus.conversation_id,
                    turn_id=focus.turn_id,
                ).state,
                "completed",
            )
            candidate = _complete_session(
                reopened,
                preset_id=preset_id,
                preset_revision=preset_revision,
                suffix="candidate",
                prompt="Explain John von Neumann's stored-program architecture.",
                output=(
                    "The von Neumann architecture stores program instructions and "
                    "data in one addressable memory."
                ),
            )
            _fail_turn(
                reopened,
                session_id=candidate.conversation_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                suffix="failed",
                prompt=FAILED_SENTINEL,
            )
            archived = _complete_session(
                reopened,
                preset_id=preset_id,
                preset_revision=preset_revision,
                suffix="archived",
                prompt=ARCHIVED_SENTINEL,
                output="John von Neumann archived candidate content.",
            )
            reopened.archive_session(
                session_id=archived.conversation_id,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="archive-spatial-sentinel",
            )

            source_roots = (CORE_PLUGIN_SOURCE_ROOT, EXTERNAL_PLUGIN_SOURCE_ROOT)
            installed = install_plugin(
                home=reopened.app_home,
                plugin_id=LOCAL_LEXICAL_PLUGIN_ID,
                plugin_source_roots=source_roots,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            enabled = enable_plugin(
                home=reopened.app_home,
                plugin_id=LOCAL_LEXICAL_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            activated = activate_plugin(
                home=reopened.app_home,
                plugin_id=LOCAL_LEXICAL_PLUGIN_ID,
                plugin_source_roots=source_roots,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            self.assertEqual(installed.state, "installed")
            self.assertEqual(enabled.state, "enabled")
            self.assertTrue(activated.activated, activated.failure_detail)
            runtime = load_plugin_runtime_providers(
                home=reopened.app_home,
                plugin_source_roots=source_roots,
            )
            plugin_result = next(
                result
                for result in runtime.plugin_results
                if result.plugin_id == LOCAL_LEXICAL_PLUGIN_ID
            )
            self.assertIs(plugin_result.state, PluginRuntimeLoadState.LOADED)

            provider = _DeterministicLocalLexicalProvider()
            spatial_service = SpatialSemanticNeighborhoodService(
                storage_provider=_spatial_storage(reopened.app_home, runtime),
                app_home=reopened.app_home,
                plugin_source_roots=source_roots,
                runtime_loading_result=runtime,
                provider_invoker=provider,
            )
            with patch(
                "branespace.app.server.features.spatial_semantic_neighborhoods."
                "composition.SpatialSemanticNeighborhoodService",
                return_value=spatial_service,
            ):
                endpoint = AppSpatialSemanticNeighborhoodEndpoint(
                    storage_provider=_spatial_storage(reopened.app_home, None),
                    app_home=reopened.app_home,
                    plugin_source_roots=source_roots,
                )
            client = TestClient(_http_app(endpoint))
            request = {"focus_session_id": focus.conversation_id, "max_neighbors": 24}

            first = client.post(PATH, headers=AUTHORIZATION, json=request)
            second = client.post(PATH, headers=AUTHORIZATION, json=request)

        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(first.headers["cache-control"], "no-store")
        self.assertEqual(second.headers["cache-control"], "no-store")
        self.assertEqual(first.json(), second.json())

        payload = first.json()
        self.assertEqual(payload["schema_id"], "spatial.semantic_neighborhood.v1")
        self.assertEqual(payload["state"], "ready")
        self.assertEqual(payload["focus_session_id"], focus.conversation_id)
        self.assertGreater(payload["source_watermark"], 0)
        self.assertTrue(payload["edges"])

        nodes = {node["brane_id"]: node for node in payload["nodes"]}
        self.assertEqual(len(nodes), len(payload["nodes"]))
        for node in nodes.values():
            self.assertEqual(len(node["brane_id"]), 36)
            self.assertEqual(len(node["session_id"]), 36)
            self.assertEqual(len(node["turn_id"]), 36)
            self.assertGreater(node["source_event_sequence"], 0)
            if node["is_focus"]:
                self.assertEqual(node["session_id"], focus.conversation_id)

        for edge in payload["edges"]:
            self.assertEqual(nodes[edge["source_brane_id"]]["session_id"], focus.conversation_id)
            self.assertEqual(
                nodes[edge["target_brane_id"]]["session_id"],
                candidate.conversation_id,
            )
            self.assertGreaterEqual(edge["score"], 0.0)
            self.assertLessEqual(edge["score"], 1.0)

        self.assertEqual(
            payload["edges"],
            sorted(
                payload["edges"],
                key=lambda edge: (
                    -edge["score"],
                    nodes[edge["target_brane_id"]]["session_id"],
                    edge["target_brane_id"],
                    edge["source_brane_id"],
                ),
            ),
        )
        self.assertEqual(
            [edge["rank"] for edge in payload["edges"]],
            list(range(1, len(payload["edges"]) + 1)),
        )

        serialized = json.dumps(payload, sort_keys=True)
        self.assertNotIn(archived.conversation_id, serialized)
        self.assertNotIn(ARCHIVED_SENTINEL, serialized)
        self.assertNotIn(FAILED_SENTINEL, serialized)
        _assert_no_private_spatial_material(self, payload)

        self.assertEqual(len(provider.requests), 2)
        for provider_request in provider.requests:
            self.assertNotIn("focus_turn_id", provider_request)
            self.assertEqual(
                {item["session_id"] for item in provider_request["focus_items"]},
                {focus.conversation_id},
            )
            self.assertEqual(
                {item["session_id"] for item in provider_request["candidate_items"]},
                {candidate.conversation_id},
            )
            self.assertTrue(
                all(
                    set(item) == {"message_id", "session_id", "text"}
                    for item in (
                        *provider_request["focus_items"],
                        *provider_request["candidate_items"],
                    )
                )
            )
            provider_serialized = json.dumps(provider_request, sort_keys=True)
            self.assertNotIn(archived.conversation_id, provider_serialized)
            self.assertNotIn(ARCHIVED_SENTINEL, provider_serialized)
            self.assertNotIn(FAILED_SENTINEL, provider_serialized)


class _DeterministicLocalLexicalProvider:
    def __init__(self) -> None:
        self.requests: list[dict[str, object]] = []

    def __call__(self, **kwargs: object) -> CapabilityProviderInvocationResult:
        request = to_json_compatible(kwargs["payload"])
        if type(request) is not dict:
            raise AssertionError("the provider request was not a JSON object")
        self.requests.append(request)
        focus_items = list(request["focus_items"])
        candidate_items = list(request["candidate_items"])
        relations = [
            {
                "source_message_id": focus["message_id"],
                "target_session_id": candidate["session_id"],
                "target_message_id": candidate["message_id"],
                "score_micros": 750_000,
            }
            for candidate in reversed(candidate_items)
            for focus in reversed(focus_items)
            if "von neumann" in str(focus["text"]).lower()
            and "von neumann" in str(candidate["text"]).lower()
        ]
        return CapabilityProviderInvocationResult(
            app_home=None,
            command_name="branespace spatial semantic-neighborhood query",
            command_origin=str(kwargs["command_origin"]),
            command_allowed=True,
            command_reason="command origin allowed.",
            caller_plugin_id=str(kwargs["caller_plugin_id"]),
            capability_name=str(kwargs["capability_name"]),
            requested_provider_id=str(kwargs["provider_id"]),
            invocation_state="succeeded",
            invocation_reason="local deterministic provider returned a bounded result.",
            preparation=None,
            request_envelope=None,
            response_envelope=SimpleNamespace(
                provider_plugin_id="ai.branespace.spatial.local_lexical",
                data={
                    "schema_id": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_RESPONSE_SCHEMA_ID,
                    "schema_version": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_SCHEMA_VERSION,
                    "neighbors": relations,
                },
            ),
            provider_error_type=None,
            provider_error_reason=None,
            response_error=None,
        )


def _stage_spatial_release_catalogs(bundle_root: Path) -> tuple[Path, Path]:
    """Build only the verified-bundle catalog roots passed to the restarted node."""

    catalogs = bundle_root / "catalogs"
    core = catalogs / "core"
    for directory in (
        "core.models",
        "core.agent_runtime",
        "core.memory",
        "core.computer_resources",
        "core.spatial_semantics",
    ):
        _stage_release_plugin(CORE_PLUGIN_SOURCE_ROOT / directory, core / directory)
    spatial = catalogs / "spatial_local_lexical"
    _stage_release_plugin(
        EXTERNAL_PLUGIN_SOURCE_ROOT / "spatial.local_lexical",
        spatial / "spatial.local_lexical",
    )
    return core, spatial


def _stage_release_plugin(source: Path, destination: Path) -> None:
    manifest = json.loads((source / "plugin.json").read_text(encoding="utf-8"))
    destination.mkdir(mode=0o700, parents=True, exist_ok=False)
    for relative in (
        "plugin.json",
        *manifest.get("runtime_artifacts", []),
        *manifest.get("migrations", []),
    ):
        source_path = source / relative
        destination_path = destination / relative
        destination_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        shutil.copyfile(source_path, destination_path)


def _configured_service(root: Path) -> tuple[AgentSessionService, str, str]:
    app_home = ensure_home(root / ".branespace")
    initialize_selected_core(app_home)
    created = create_agent_run_composition_preset(
        home=app_home,
        display_name="Disposable spatial rehearsal profile",
        agent_provider_id="ai.example.agent.default",
        agent_provider_plugin_id="ai.example.agent",
        model_provider_id="ai.example.model.default",
        model_provider_plugin_id="ai.example.model",
        model_id="example-model",
        command_origin="local.cli",
        actor_id="local.node.operator",
        preset_id_factory=lambda: PRESET_ID,
    )
    return (
        AgentSessionService(
            app_home=app_home,
            plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
        ),
        created.preset.preset_id,
        created.preset.revision,
    )


def _complete_session(
    service: AgentSessionService,
    *,
    preset_id: str,
    preset_revision: str,
    suffix: str,
    prompt: str,
    output: str,
) -> AgentSessionTurnRecord:
    created = service.create_session(
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        authority_scope=AUTHORITY_SCOPE,
        idempotency_key=f"create-{suffix}",
    )
    submitted = service.submit_turn(
        session_id=created.session.session_id,
        preset_id=preset_id,
        preset_revision=preset_revision,
        model_id=None,
        text_blocks=(prompt,),
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        authority_scope=AUTHORITY_SCOPE,
        idempotency_key=f"submit-{suffix}",
    )
    generation_id = new_worker_generation_id()
    claimed = service.claim_next_turn(generation_id=generation_id)
    if claimed is None or claimed.turn_id != submitted.turn.turn_id:
        raise AssertionError("the disposable turn was not claimed")
    fixture = begin_canonical_agent_run(
        app_home=service.app_home,
        authority_scope=AUTHORITY_SCOPE,
        idempotency_key=f"agent-session-turn-{claimed.turn_id}",
        agent_provider_id=claimed.selection.agent_provider_id,
        model_provider_id=claimed.selection.model_provider_id,
        model_id=claimed.selection.model_id,
        execution_profile=claimed.execution_profile,
        request_payload={
            "schema_version": 1,
            "goal": [{"type": "text", "text": prompt}],
        },
    )
    history = service.read_bounded_conversation_history(
        claimed=claimed,
        generation_id=generation_id,
        authority_revalidator=lambda _session, _scope: None,
    )
    result = finish_canonical_agent_run(fixture, outcome="completed")
    lifecycle = result.lifecycle
    return service.complete_turn(
        claimed=claimed,
        generation_id=generation_id,
        response_payload={
            "schema_version": 1,
            "job_id": lifecycle.job_id,
            "run_id": lifecycle.run_id,
            "move_id": lifecycle.move_id,
            "output": [{"type": "text", "text": output}],
        },
        agent_run_invocation_id=result.invocation_id,
        model_invocation_terminal_event_id=result.model_terminal_event_id,
        model_input_message_ids=tuple(message.message_id for message in history.messages),
        agent_run_authority_scope=AUTHORITY_SCOPE,
    )


def _fail_turn(
    service: AgentSessionService,
    *,
    session_id: str,
    preset_id: str,
    preset_revision: str,
    suffix: str,
    prompt: str,
) -> AgentSessionTurnRecord:
    submitted = service.submit_turn(
        session_id=session_id,
        preset_id=preset_id,
        preset_revision=preset_revision,
        model_id=None,
        text_blocks=(prompt,),
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        authority_scope=AUTHORITY_SCOPE,
        idempotency_key=f"submit-{suffix}",
    )
    generation_id = new_worker_generation_id()
    claimed = service.claim_next_turn(generation_id=generation_id)
    if claimed is None or claimed.turn_id != submitted.turn.turn_id:
        raise AssertionError("the disposable failed turn was not claimed")
    fixture = begin_canonical_agent_run(
        app_home=service.app_home,
        authority_scope=AUTHORITY_SCOPE,
        idempotency_key=f"agent-session-turn-{claimed.turn_id}",
        agent_provider_id=claimed.selection.agent_provider_id,
        model_provider_id=claimed.selection.model_provider_id,
        model_id=claimed.selection.model_id,
        execution_profile=claimed.execution_profile,
        request_payload={
            "schema_version": 1,
            "goal": [{"type": "text", "text": prompt}],
        },
    )
    history = service.read_bounded_conversation_history(
        claimed=claimed,
        generation_id=generation_id,
        authority_revalidator=lambda _session, _scope: None,
    )
    if tuple(message.role for message in history.messages) != ("user", "assistant"):
        raise AssertionError("the later failed turn did not select one prior completed pair")
    result = finish_canonical_agent_run(fixture, outcome="failed")
    lifecycle = result.lifecycle
    return service.fail_turn(
        claimed=claimed,
        generation_id=generation_id,
        reason_code="agent_run_failed",
        reason="The disposable failed turn is intentionally excluded.",
        outcome_unknown=False,
        agent_run_invocation_id=result.invocation_id,
        job_id=lifecycle.job_id,
        run_id=lifecycle.run_id,
        move_id=lifecycle.move_id,
        model_invocation_terminal_event_id=result.model_terminal_event_id,
        model_input_message_ids=tuple(message.message_id for message in history.messages),
        agent_run_authority_scope=AUTHORITY_SCOPE,
    )


def _http_app(endpoint: AppSpatialSemanticNeighborhoodEndpoint):
    return create_asgi_app(
        services=HttpServices(
            status_service=StaticStatusService(
                KernelStatus(
                    checks=(
                        StatusCheck(
                            name="database",
                            state=StatusState.PASS,
                            detail="ok",
                        ),
                    )
                )
            ),
            local_http_command_authority_verifier=_Verifier(),
            spatial_semantic_neighborhood_endpoint=endpoint,
        )
    )


def _run_cli(arguments: list[str]) -> tuple[int, str, str]:
    stdout = io.StringIO()
    stderr = io.StringIO()
    with patch("sys.stdout", stdout), patch("sys.stderr", stderr):
        try:
            code = cli_main(arguments)
        except SystemExit as exc:
            code = int(exc.code)
    return code, stdout.getvalue(), stderr.getvalue()


class _Verifier:
    def verify(self, *, authorization_header: str | None):
        return LocalHttpCommandAuthorityDecision(
            allowed=authorization_header == AUTHORIZATION["Authorization"],
            reason="allowed",
            authority_scope=AUTHORITY_SCOPE,
        )


def _assert_no_private_spatial_material(
    test: unittest.TestCase,
    value: object,
) -> None:
    forbidden = {
        "content_object_id",
        "projection_id",
        "vector",
        "vectors",
        "embedding",
        "embeddings",
        "coordinate",
        "coordinates",
        "x",
        "y",
        "z",
    }
    if isinstance(value, dict):
        for key, item in value.items():
            test.assertNotIn(key.lower(), forbidden)
            _assert_no_private_spatial_material(test, item)
    elif isinstance(value, list):
        for item in value:
            _assert_no_private_spatial_material(test, item)


if __name__ == "__main__":
    unittest.main()
