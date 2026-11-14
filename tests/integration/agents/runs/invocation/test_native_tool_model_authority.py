from __future__ import annotations

import asyncio
import tempfile
import unittest
from contextlib import ExitStack, closing
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.server.features.agents.agent_runs.composition import (
    AppAgentRunModelAuthorityEndpoint,
)
from branespace.app.services.agents.runs.core import (
    AgentRunModelAuthorityRejected,
    grant_agent_run_model_authority,
    inspect_agent_run_model_authority,
    revoke_agent_run_model_authority,
)
from branespace.app.services.agents.runs.sequential.callbacks.native.preparation import (
    PreparedSequentialNativeTool,
)
from branespace.app.services.agents.runs.sequential.execution.foreground.artifact_handoff import (
    SequentialGeneratedArtifactHandoff,
)
from branespace.app.services.agents.runs.sequential.memory.preparation.child_authority import (
    PreparedSequentialMemoryChildAuthority,
    PreparedSequentialMemoryChildAuthorityRequirement,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.authority_selection import (
    PreparedSequentialAgentRunAuthoritySelection,
    SequentialAgentRunAuthoritySelectionUnavailable,
)
from branespace.app.services.agents.sessions.runtime.sequential_runtime import (
    ProductionAgentSessionSequentialRunner,
)
from branespace.app.services.extensions.management.update_setup.permission_profiles import (
    ProfilePermissions,
)
from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    load_and_mount_plugin_runtime,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import read_jobs
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunBinding,
    AgentRunModelRequirementDescriptor,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_authority_selection import (
    SEQUENTIAL_AGENT_RUN_AUTHORITY_SELECTION_SCHEMA_ID,
    SequentialAgentRunAuthoritySelection,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_native_tool_bindings import (
    SEQUENTIAL_IMAGE_GENERATION_BINDING_SCHEMA_ID,
    SEQUENTIAL_WEB_SEARCH_BINDING_SCHEMA_ID,
    SequentialNativeToolBinding,
)
from branespace.kernel.domain.agents.sessions.conversation_history_authority import (
    ConversationHistoryEgressAuthorityScope,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_embedding_authority import (
    ModelEmbeddingAuthorityScope,
)
from branespace.kernel.domain.models.model_inference_authority import (
    ModelInferenceAuthorityScope,
)
from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.kernel.domain.tools.capabilities.image_generation_authority_v2 import (
    ImageGenerationAuthorityScope,
)
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    IMAGE_GENERATE_CAPABILITY_NAME,
    IMAGE_GENERATE_CONTRACT_DIGEST,
    IMAGE_GENERATE_CONTRACT_ID,
    IMAGE_GENERATE_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.tools.capabilities.web_search import (
    WEB_SEARCH_CAPABILITY_NAME,
    WEB_SEARCH_CONTRACT_DIGEST,
    WEB_SEARCH_CONTRACT_ID,
    WEB_SEARCH_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.tools.capabilities.web_search_authority import WebSearchAuthorityScope
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.support.http.fakes import StaticStatusService
from tests.support.plugins.lifecycle import initialized_home

PROFILE = AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE
AGENT_PROVIDER_ID = "fixture.agent"
AGENT_PLUGIN_ID = "ai.fixture.agent"
COMPANION_AGENT_PROVIDER_ID = "fixture.agent.conversation_history"
MODEL_PROVIDER_ID = "fixture.model"
MODEL_PLUGIN_ID = "ai.fixture.model"
MODEL_ID = "fixture:model"
TOOL_PLUGIN_ID = "ai.fixture.tools"
TOOL_MODEL_ID = "fixture:tool-model"
MEMORY_PLUGIN_ID = "ai.fixture.memory"
MANIFEST_DIGEST = "sha256:" + "a" * 64
RUNTIME_REVISION = "sha256:" + "b" * 64


class NativeToolModelAuthorityTests(unittest.TestCase):
    def test_review_fences_exact_selection_and_canonical_grant_revisions(self) -> None:
        for native in (False, True):
            with (
                self.subTest(native=native),
                tempfile.TemporaryDirectory() as tmpdir,
                ExitStack() as stack,
            ):
                app_home = initialized_home(Path(tmpdir))
                runtime = load_and_mount_plugin_runtime(
                    home=app_home,
                    plugin_source_roots=(),
                    storage_provider=select_core_storage(app_home).conversation_storage(),
                )
                stack.callback(lambda runtime=runtime: asyncio.run(runtime.stop()))
                selection = _selection(app_home=app_home, runtime=runtime)
                if not native:
                    selection = {
                        key: value
                        for key, value in selection.items()
                        if not key.startswith(("image_generation_", "web_search_"))
                        and "conversation_authority_" not in key
                    }
                    selection.update(
                        agent_provider_id=COMPANION_AGENT_PROVIDER_ID,
                        execution_profile=AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE,
                    )
                for name, value in (
                    ("prepare_sequential_agent_run_authority_selection", _prepared_selection()),
                    ("prepare_agent_run_surface_binding", _prepared_companion()),
                    ("current_runtime_loading_result", runtime.loading_result),
                ):
                    stack.enter_context(
                        patch(
                            "branespace.app.services.agents.runs.core.model_authority." + name,
                            return_value=value,
                        )
                    )
                command = {**selection, "actor_id": "local.node.operator"}
                missing = inspect_agent_run_model_authority(**selection).review
                self.assertIsNotNone(missing)
                self.assertTrue(
                    all(grant.grant_revision is None for grant in missing.required_grants)
                )
                self.assertTrue(all(grant.caller_plugin_id for grant in missing.required_grants))
                with self.assertRaisesRegex(AgentRunModelAuthorityRejected, "permissions changed"):
                    grant_agent_run_model_authority(
                        **command, expected_review=replace(missing, binding_digest="changed")
                    )
                self.assertEqual(inspect_agent_run_model_authority(**selection).state, "missing")
                currentness_checks = []

                def require_current(currentness_checks=currentness_checks, *, storage_session):
                    currentness_checks.append(True)
                    if len(currentness_checks) == 2:
                        raise RuntimeError("Review expired before commit")

                with self.assertRaisesRegex(RuntimeError, "Review expired before commit"):
                    grant_agent_run_model_authority(
                        **command, expected_review=missing, require_review_current=require_current
                    )
                self.assertEqual(len(currentness_checks), 2)
                self.assertEqual(inspect_agent_run_model_authority(**selection).review, missing)
                base = {
                    "home",
                    "runtime_snapshot",
                    "storage_provider",
                    "plugin_source_roots",
                    "command_origin",
                }
                selected = {key: value for key, value in selection.items() if key not in base}
                inspection = SimpleNamespace(
                    home=app_home,
                    mounted=runtime,
                    roots=(),
                    storage_provider=selection["storage_provider"],
                    model_authority_selection=lambda record, native, selected=selected: selected,
                )
                adapter = ProfilePermissions(inspection, router_reviews=None)
                observed = adapter._model(SimpleNamespace(revision="fixture"), native=native)
                self.assertTrue(
                    all(row["recipient"] and row["label"] for row in observed.requirements)
                )
                checks = []
                proof = adapter.authorize(
                    observed,
                    "fixture-model-consent",
                    {},
                    require_review_current=lambda checks=checks, **_: checks.append(True),
                )
                self.assertEqual(len(checks), 2)
                self.assertEqual(set(proof), set(observed.states))
                self.assertTrue(
                    all(state == "active" and revision for state, revision in proof.values())
                )
                granted = inspect_agent_run_model_authority(**selection)
                self.assertTrue(granted.conjunction_active)
                self.assertTrue(
                    all(grant.grant_revision for grant in granted.review.required_grants)
                )

                revoke_agent_run_model_authority(
                    **command, grant_kind="leaf_model" if native else None
                )
                with self.assertRaisesRegex(AgentRunModelAuthorityRejected, "permissions changed"):
                    grant_agent_run_model_authority(**command, expected_review=granted.review)
                fresh = inspect_agent_run_model_authority(**selection)
                self.assertFalse(fresh.conjunction_active)
                reactivated = grant_agent_run_model_authority(
                    **command, expected_review=fresh.review
                )
                self.assertTrue(reactivated.reactivated)
                # Returning to the same active status cannot erase an intervening revocation.
                with self.assertRaisesRegex(AgentRunModelAuthorityRejected, "permissions changed"):
                    grant_agent_run_model_authority(**command, expected_review=granted.review)
                current = inspect_agent_run_model_authority(**selection)
                repeated = grant_agent_run_model_authority(
                    **command, expected_review=current.review
                )
                self.assertTrue(repeated.already_granted)
                self.assertEqual(repeated.review, current.review)

    def test_real_http_app_surface_grants_and_selectively_revokes_v2_authority(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as stack:
            app_home = initialized_home(Path(tmpdir))
            runtime = load_and_mount_plugin_runtime(
                home=app_home,
                plugin_source_roots=(),
                storage_provider=select_core_storage(app_home).conversation_storage(),
            )
            stack.callback(lambda runtime=runtime: asyncio.run(runtime.stop()))
            endpoint = AppAgentRunModelAuthorityEndpoint(
                storage_provider=runtime.loading_result._publication_metadata.storage_provider,
                app_home=app_home,
                plugin_source_roots=(),
                runtime_snapshot=runtime,
            )
            status = KernelStatus(
                checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
            )
            client = TestClient(
                create_asgi_app(
                    services=HttpServices(
                        status_service=StaticStatusService(status),
                        local_http_command_authority_verifier=_AllowingVerifier(),
                        agent_run_model_authority_endpoint=endpoint,
                    )
                )
            )
            body = _http_selection()
            companion = _prepared_companion()
            loading_result = runtime.loading_result
            with (
                patch(
                    "branespace.app.services.agents.runs.core.model_authority."
                    "prepare_sequential_agent_run_authority_selection",
                    return_value=_prepared_selection(),
                ),
                patch(
                    "branespace.app.services.agents.runs.core.model_authority."
                    "prepare_agent_run_surface_binding",
                    return_value=companion,
                ),
                patch(
                    "branespace.app.services.agents.runs.core.model_authority."
                    "current_runtime_loading_result",
                    return_value=loading_result,
                ),
            ):
                granted = client.put(
                    "/api/v1/agent-runs/model-authority",
                    headers={"Authorization": "Bearer local-secret"},
                    json=body,
                )
                revoked = client.request(
                    "DELETE",
                    "/api/v1/agent-runs/model-authority",
                    headers={"Authorization": "Bearer local-secret"},
                    json={**body, "grant_kind": "web_search"},
                )
            runner = ProductionAgentSessionSequentialRunner(
                app_home=app_home,
                authority_scope="local.node",
                host_generation_id="00000000-0000-4000-8000-000000000001",
                shell_origin="http://127.0.0.1:5173",
                presenter_registry=object(),  # type: ignore[arg-type]
                runtime_snapshot=loading_result,  # type: ignore[arg-type]
                computer_resources=object(),  # type: ignore[arg-type]
                challenge_custody=object(),  # type: ignore[arg-type]
                command_coordinator=object(),  # type: ignore[arg-type]
                generated_artifact_handoff=SequentialGeneratedArtifactHandoff(),
            )
            with (
                patch(
                    "branespace.app.services.agents.sessions.runtime.sequential_runtime."
                    "prepare_agent_run_surface_binding",
                    return_value=companion,
                ) as prepare_companion,
                patch(
                    "branespace.app.services.agents.runs.core.model_authority."
                    "revalidate_prepared_agent_run_binding",
                    return_value=companion,
                ),
                closing(connect_database(database_path(app_home))) as connection,
            ):
                connection.execute("BEGIN")
                try:
                    runner.revalidate_conversation_history_authority(
                        claimed=_claimed_v2_turn(),  # type: ignore[arg-type]
                        grants=SQLiteScopedPermissionGrantStore(connection),
                    )
                finally:
                    connection.execute("ROLLBACK")
            jobs = read_jobs(database_path(app_home), limit=20)

        self.assertEqual(granted.status_code, 200, granted.text)
        self.assertEqual(
            [grant["kind"] for grant in granted.json()["required_grants"]],
            ["leaf_model", "conversation_history", "image_generation", "web_search"],
        )
        grants_by_kind = {grant["kind"]: grant for grant in granted.json()["required_grants"]}
        expected_history = ConversationHistoryEgressAuthorityScope.from_parts(
            execution_profile=companion.execution_profile,
            agent_provider_id=companion.agent_provider_id,
            agent_provider_plugin_id=companion.agent_provider_plugin_id,
            model_authority_scope=companion.model_authority_scope,
            agent_run_binding=companion.binding,
        )
        self.assertEqual(
            grants_by_kind["conversation_history"]["authority_scope_digest"],
            expected_history.digest,
        )
        prepare_companion.assert_called_once_with(
            runtime_snapshot=loading_result,
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            agent_provider_id=COMPANION_AGENT_PROVIDER_ID,
            model_provider_id=MODEL_PROVIDER_ID,
            model_id=MODEL_ID,
            execution_profile=(
                AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE
            ),
        )
        self.assertEqual(
            (
                grants_by_kind["image_generation"]["capability_name"],
                grants_by_kind["image_generation"]["provider_id"],
                grants_by_kind["image_generation"]["provider_plugin_id"],
                grants_by_kind["image_generation"]["model_id"],
            ),
            ("image.generate", "fixture.image", TOOL_PLUGIN_ID, TOOL_MODEL_ID),
        )
        self.assertEqual(
            (
                grants_by_kind["web_search"]["capability_name"],
                grants_by_kind["web_search"]["provider_id"],
                grants_by_kind["web_search"]["provider_plugin_id"],
                grants_by_kind["web_search"]["model_id"],
            ),
            ("web.search", "fixture.web", TOOL_PLUGIN_ID, TOOL_MODEL_ID),
        )
        self.assertEqual(revoked.status_code, 200, revoked.text)
        self.assertEqual(
            [grant["state"] for grant in revoked.json()["required_grants"]],
            ["active", "active", "active", "revoked"],
        )
        self.assertEqual(jobs, ())

    def test_grant_inspect_and_exact_revoke_preserve_other_tool_grants(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as stack:
            app_home = initialized_home(Path(tmpdir))
            prepared = _prepared_selection()
            runtime = load_and_mount_plugin_runtime(
                home=app_home,
                plugin_source_roots=(),
                storage_provider=select_core_storage(app_home).conversation_storage(),
            )
            stack.callback(lambda runtime=runtime: asyncio.run(runtime.stop()))
            with (
                patch(
                    "branespace.app.services.agents.runs.core.model_authority."
                    "prepare_sequential_agent_run_authority_selection",
                    return_value=prepared,
                ),
                patch(
                    "branespace.app.services.agents.runs.core.model_authority."
                    "prepare_agent_run_surface_binding",
                    return_value=_prepared_companion(),
                ),
                patch(
                    "branespace.app.services.agents.runs.core.model_authority."
                    "current_runtime_loading_result",
                    return_value=runtime.loading_result,
                ),
            ):
                granted = grant_agent_run_model_authority(
                    **_command(app_home=app_home, runtime=runtime),
                    actor_id="local.node.operator",
                )
                inspected = inspect_agent_run_model_authority(
                    **_selection(app_home=app_home, runtime=runtime)
                )
                revoked = revoke_agent_run_model_authority(
                    **_command(app_home=app_home, runtime=runtime),
                    actor_id="local.node.operator",
                    grant_kind="image_generation",
                )

        self.assertEqual(
            tuple(grant.kind for grant in granted.required_grants),
            ("leaf_model", "conversation_history", "image_generation", "web_search"),
        )
        self.assertTrue(granted.conjunction_active)
        self.assertTrue(inspected.conjunction_active)
        self.assertTrue(all(grant.state == "active" for grant in inspected.required_grants))
        self.assertEqual(
            tuple(grant.state for grant in revoked.required_grants),
            ("active", "active", "revoked", "active"),
        )
        self.assertFalse(revoked.conjunction_active)
        self.assertTrue(
            all(
                grant.capability_name is not None
                and grant.provider_id is not None
                and grant.model_id is not None
                for grant in granted.required_grants
            )
        )

    def test_bound_memory_child_grants_use_memory_caller_and_revoke_atomically(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as stack:
            app_home = initialized_home(Path(tmpdir))
            prepared = _prepared_selection(memory=_prepared_memory())
            runtime = load_and_mount_plugin_runtime(
                home=app_home,
                plugin_source_roots=(),
                storage_provider=select_core_storage(app_home).conversation_storage(),
            )
            stack.callback(lambda runtime=runtime: asyncio.run(runtime.stop()))
            selection = _selection(app_home=app_home, runtime=runtime)
            selection.update(
                {
                    "memory_mode": "bound",
                    "memory_plugin_id": MEMORY_PLUGIN_ID,
                    "memory_recall_provider_id": "fixture.memory.recall",
                    "memory_observe_provider_id": "fixture.memory.observe",
                    "memory_scope_id": "fixture.memory.scope",
                }
            )
            with (
                patch(
                    "branespace.app.services.agents.runs.core.model_authority."
                    "prepare_sequential_agent_run_authority_selection",
                    return_value=prepared,
                ),
                patch(
                    "branespace.app.services.agents.runs.core.model_authority."
                    "prepare_agent_run_surface_binding",
                    return_value=_prepared_companion(),
                ),
                patch(
                    "branespace.app.services.agents.runs.core.model_authority."
                    "current_runtime_loading_result",
                    return_value=runtime.loading_result,
                ),
            ):
                granted = grant_agent_run_model_authority(
                    **selection,
                    actor_id="local.node.operator",
                )
                revoked = revoke_agent_run_model_authority(
                    **selection,
                    actor_id="local.node.operator",
                    grant_kind="memory_embedding",
                )

        self.assertEqual(
            tuple(grant.kind for grant in granted.required_grants),
            (
                "leaf_model",
                "conversation_history",
                "memory_retention",
                "memory_embedding",
                "image_generation",
                "web_search",
            ),
        )
        self.assertEqual(
            tuple(grant.caller_plugin_id for grant in granted.required_grants),
            (
                AGENT_PLUGIN_ID,
                AGENT_PLUGIN_ID,
                MEMORY_PLUGIN_ID,
                MEMORY_PLUGIN_ID,
                AGENT_PLUGIN_ID,
                AGENT_PLUGIN_ID,
            ),
        )
        self.assertEqual(
            tuple(grant.state for grant in revoked.required_grants),
            ("active", "active", "active", "revoked", "active", "active"),
        )

    def test_v2_revoke_requires_a_bound_exact_grant_kind(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as stack:
            app_home = initialized_home(Path(tmpdir))
            runtime = load_and_mount_plugin_runtime(
                home=app_home,
                plugin_source_roots=(),
                storage_provider=select_core_storage(app_home).conversation_storage(),
            )
            stack.callback(lambda runtime=runtime: asyncio.run(runtime.stop()))
            with (
                patch(
                    "branespace.app.services.agents.runs.core.model_authority."
                    "prepare_sequential_agent_run_authority_selection",
                    return_value=_prepared_selection(),
                ),
                patch(
                    "branespace.app.services.agents.runs.core.model_authority."
                    "prepare_agent_run_surface_binding",
                    return_value=_prepared_companion(),
                ),
                patch(
                    "branespace.app.services.agents.runs.core.model_authority."
                    "current_runtime_loading_result",
                    return_value=runtime.loading_result,
                ),
            ):
                for grant_kind in (None, "unknown"):
                    with (
                        self.subTest(grant_kind=grant_kind),
                        self.assertRaises(AgentRunModelAuthorityRejected),
                    ):
                        revoke_agent_run_model_authority(
                            **_command(app_home=app_home, runtime=runtime),
                            actor_id="local.node.operator",
                            grant_kind=grant_kind,
                        )

    def test_current_role_preflight_and_provider_ownership_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as stack:
            app_home = initialized_home(Path(tmpdir))
            runtime = load_and_mount_plugin_runtime(
                home=app_home,
                plugin_source_roots=(),
                storage_provider=select_core_storage(app_home).conversation_storage(),
            )
            stack.callback(lambda runtime=runtime: asyncio.run(runtime.stop()))
            with (
                patch(
                    "branespace.app.services.agents.runs.core.model_authority."
                    "prepare_sequential_agent_run_authority_selection",
                    side_effect=SequentialAgentRunAuthoritySelectionUnavailable("unavailable"),
                ),
                patch(
                    "branespace.app.services.agents.runs.core.model_authority."
                    "prepare_agent_run_surface_binding",
                    return_value=_prepared_companion(),
                ),
                patch(
                    "branespace.app.services.agents.runs.core.model_authority."
                    "current_runtime_loading_result",
                    return_value=runtime.loading_result,
                ),
                self.assertRaises(AgentRunModelAuthorityRejected),
            ):
                inspect_agent_run_model_authority(**_selection(app_home=app_home, runtime=runtime))

            drifted = _selection(app_home=app_home, runtime=runtime)
            drifted["expected_model_provider_plugin_id"] = "ai.fixture.replaced"
            with (
                patch(
                    "branespace.app.services.agents.runs.core.model_authority."
                    "prepare_sequential_agent_run_authority_selection",
                    return_value=_prepared_selection(),
                ),
                patch(
                    "branespace.app.services.agents.runs.core.model_authority."
                    "prepare_agent_run_surface_binding",
                    return_value=_prepared_companion(),
                ),
                patch(
                    "branespace.app.services.agents.runs.core.model_authority."
                    "current_runtime_loading_result",
                    return_value=runtime.loading_result,
                ),
                self.assertRaises(AgentRunModelAuthorityRejected),
            ):
                inspect_agent_run_model_authority(**drifted)

            with (
                patch(
                    "branespace.app.services.agents.runs.core.model_authority."
                    "prepare_sequential_agent_run_authority_selection",
                    return_value=_prepared_selection(),
                ),
                patch(
                    "branespace.app.services.agents.runs.core.model_authority."
                    "prepare_agent_run_surface_binding",
                    return_value=_prepared_companion(agent_provider_id=AGENT_PROVIDER_ID),
                ),
                patch(
                    "branespace.app.services.agents.runs.core.model_authority."
                    "current_runtime_loading_result",
                    return_value=runtime.loading_result,
                ),
                self.assertRaises(AgentRunModelAuthorityRejected),
            ):
                inspect_agent_run_model_authority(**_selection(app_home=app_home, runtime=runtime))


def _selection(
    *,
    app_home: Path,
    runtime: MountedPluginRuntime,
) -> dict[str, object]:
    return {
        "home": app_home,
        "runtime_snapshot": runtime,
        "storage_provider": runtime.loading_result._publication_metadata.storage_provider,
        "plugin_source_roots": (),
        "command_origin": LOCAL_HTTP_COMMAND_ORIGIN,
        "agent_provider_id": AGENT_PROVIDER_ID,
        "expected_agent_provider_plugin_id": AGENT_PLUGIN_ID,
        "model_provider_id": MODEL_PROVIDER_ID,
        "expected_model_provider_plugin_id": MODEL_PLUGIN_ID,
        "model_id": MODEL_ID,
        "execution_profile": PROFILE,
        "conversation_authority_agent_provider_id": COMPANION_AGENT_PROVIDER_ID,
        "expected_conversation_authority_agent_provider_plugin_id": AGENT_PLUGIN_ID,
        "image_generation_provider_id": "fixture.image",
        "image_generation_provider_plugin_id": TOOL_PLUGIN_ID,
        "image_generation_model_id": TOOL_MODEL_ID,
        "web_search_provider_id": "fixture.web",
        "web_search_provider_plugin_id": TOOL_PLUGIN_ID,
        "web_search_model_id": TOOL_MODEL_ID,
    }


def _command(
    *,
    app_home: Path,
    runtime: MountedPluginRuntime,
) -> dict[str, object]:
    return _selection(app_home=app_home, runtime=runtime)


def _http_selection() -> dict[str, str]:
    return {
        "agent_provider_id": AGENT_PROVIDER_ID,
        "expected_agent_provider_plugin_id": AGENT_PLUGIN_ID,
        "model_provider_id": MODEL_PROVIDER_ID,
        "expected_model_provider_plugin_id": MODEL_PLUGIN_ID,
        "model_id": MODEL_ID,
        "execution_profile": PROFILE,
        "conversation_authority_agent_provider_id": COMPANION_AGENT_PROVIDER_ID,
        "expected_conversation_authority_agent_provider_plugin_id": AGENT_PLUGIN_ID,
        "image_generation_provider_id": "fixture.image",
        "image_generation_provider_plugin_id": TOOL_PLUGIN_ID,
        "image_generation_model_id": TOOL_MODEL_ID,
        "web_search_provider_id": "fixture.web",
        "web_search_provider_plugin_id": TOOL_PLUGIN_ID,
        "web_search_model_id": TOOL_MODEL_ID,
    }


def _prepared_selection(
    *,
    memory: PreparedSequentialMemoryChildAuthority | None = None,
) -> PreparedSequentialAgentRunAuthoritySelection:
    model_scope = ModelInferenceAuthorityScope.from_parts(
        provider_id=MODEL_PROVIDER_ID,
        provider_plugin_id=MODEL_PLUGIN_ID,
        provider_class="cloud_api",
        model_id=MODEL_ID,
        data_egress_class="external_provider",
        connection_type_id="fixture.connection",
    )
    image = _prepared_tool(IMAGE_GENERATE_CAPABILITY_NAME)
    web = _prepared_tool(WEB_SEARCH_CAPABILITY_NAME)
    selection = SequentialAgentRunAuthoritySelection(
        {
            "schema_id": SEQUENTIAL_AGENT_RUN_AUTHORITY_SELECTION_SCHEMA_ID,
            "schema_version": 1,
            "execution_profile": PROFILE,
            "agent_provider": {
                "provider_id": AGENT_PROVIDER_ID,
                "provider_plugin_id": AGENT_PLUGIN_ID,
            },
            "model_provider": {
                "provider_id": MODEL_PROVIDER_ID,
                "provider_plugin_id": MODEL_PLUGIN_ID,
                "model_id": MODEL_ID,
            },
            "model_authority_scope": {
                "schema_id": model_scope.schema_id,
                "scope": model_scope.payload,
                "digest": model_scope.digest,
            },
            "image_generation_binding": image.binding.payload,
            "web_search_binding": web.binding.payload,
        }
    )
    return PreparedSequentialAgentRunAuthoritySelection(
        selection=selection,
        model_authority_scope=model_scope,
        model_provider_risk_class=RiskClass.HIGH,
        model_provider_class="cloud_api",
        model_data_egress_class="external_provider",
        model_connection_type_id="fixture.connection",
        memory=memory,
        image_generation=image,
        web_search=web,
    )


def _prepared_memory() -> PreparedSequentialMemoryChildAuthority:
    retention = ModelInferenceAuthorityScope.from_parts(
        provider_id="fixture.retention",
        provider_plugin_id=MODEL_PLUGIN_ID,
        provider_class="cloud_api",
        model_id="fixture:retention-model",
        data_egress_class="external_provider",
        connection_type_id="fixture.connection",
    )
    embedding = ModelEmbeddingAuthorityScope.from_parts(
        provider_id="fixture.embedding",
        provider_plugin_id=MODEL_PLUGIN_ID,
        provider_class="cloud_api",
        model_id="fixture:embedding-model",
        vector_space_digest="sha256:" + "c" * 64,
        data_egress_class="external_provider",
        connection_type_id="fixture.connection",
    )
    return PreparedSequentialMemoryChildAuthority(
        memory_plugin_id=MEMORY_PLUGIN_ID,
        requirements=(
            PreparedSequentialMemoryChildAuthorityRequirement(
                kind="memory_retention",
                caller_plugin_id=MEMORY_PLUGIN_ID,
                capability_name="model.infer",
                risk_class=RiskClass.HIGH,
                authority_scope_schema_id=retention.schema_id,
                authority_scope=retention.payload,
                authority_scope_digest=retention.digest,
                provider_id="fixture.retention",
                provider_plugin_id=MODEL_PLUGIN_ID,
                model_id="fixture:retention-model",
                provider_class="cloud_api",
                data_egress_class="external_provider",
                connection_type_id="fixture.connection",
            ),
            PreparedSequentialMemoryChildAuthorityRequirement(
                kind="memory_embedding",
                caller_plugin_id=MEMORY_PLUGIN_ID,
                capability_name="model.embed",
                risk_class=RiskClass.HIGH,
                authority_scope_schema_id=embedding.schema_id,
                authority_scope=embedding.payload,
                authority_scope_digest=embedding.digest,
                provider_id="fixture.embedding",
                provider_plugin_id=MODEL_PLUGIN_ID,
                model_id="fixture:embedding-model",
                provider_class="cloud_api",
                data_egress_class="external_provider",
                connection_type_id="fixture.connection",
            ),
        ),
    )


def _prepared_companion(
    *,
    agent_provider_id: str = COMPANION_AGENT_PROVIDER_ID,
) -> SimpleNamespace:
    execution_profile = AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE
    model_scope = ModelInferenceAuthorityScope.from_parts(
        provider_id=MODEL_PROVIDER_ID,
        provider_plugin_id=MODEL_PLUGIN_ID,
        provider_class="cloud_api",
        model_id=MODEL_ID,
        data_egress_class="external_provider",
        connection_type_id="fixture.connection",
    )
    runtime_requirement = AgentRunModelRequirementDescriptor(
        provider_id=agent_provider_id,
        provider_plugin_id=AGENT_PLUGIN_ID,
        execution_profile=execution_profile,
    )
    binding = AgentRunBinding.from_parts(
        agent_provider_id=agent_provider_id,
        agent_provider_plugin_id=AGENT_PLUGIN_ID,
        agent_activated_manifest_digest=MANIFEST_DIGEST,
        model_provider_id=MODEL_PROVIDER_ID,
        model_provider_plugin_id=MODEL_PLUGIN_ID,
        model_activated_manifest_digest=MANIFEST_DIGEST,
        model_provider_class="cloud_api",
        model_data_egress_class="external_provider",
        model_connection_type_id="fixture.connection",
        selected_model_id=MODEL_ID,
        model_authority_scope_digest=model_scope.digest,
        runtime_requirement_digest=runtime_requirement.digest,
        execution_profile=execution_profile,
    )
    return SimpleNamespace(
        agent_provider_id=agent_provider_id,
        agent_provider_plugin_id=AGENT_PLUGIN_ID,
        model_provider_id=MODEL_PROVIDER_ID,
        model_provider_plugin_id=MODEL_PLUGIN_ID,
        selected_model_id=MODEL_ID,
        execution_profile=execution_profile,
        model_authority_scope=model_scope,
        binding=binding,
        model_provider=SimpleNamespace(risk_class=RiskClass.HIGH),
        model_authority=SimpleNamespace(
            provider_class="cloud_api",
            data_egress_class="external_provider",
            connection_type_id="fixture.connection",
        ),
    )


def _claimed_v2_turn() -> SimpleNamespace:
    return SimpleNamespace(
        attachments=(),
        conversation_authority_agent_provider_id=COMPANION_AGENT_PROVIDER_ID,
        conversation_authority_agent_provider_plugin_id=AGENT_PLUGIN_ID,
        selection=SimpleNamespace(
            model_provider_id=MODEL_PROVIDER_ID,
            model_provider_plugin_id=MODEL_PLUGIN_ID,
            model_id=MODEL_ID,
        ),
    )


def _prepared_tool(capability_name: str) -> PreparedSequentialNativeTool:
    if capability_name == IMAGE_GENERATE_CAPABILITY_NAME:
        provider_id = "fixture.image"
        schema_id = SEQUENTIAL_IMAGE_GENERATION_BINDING_SCHEMA_ID
        steward = IMAGE_GENERATE_CONTRACT_STEWARD_PLUGIN_ID
        contract_id = IMAGE_GENERATE_CONTRACT_ID
        contract_digest = IMAGE_GENERATE_CONTRACT_DIGEST
        authority = ImageGenerationAuthorityScope.from_parts(
            provider_id=provider_id,
            provider_plugin_id=TOOL_PLUGIN_ID,
            provider_class="cloud_api",
            model_id=TOOL_MODEL_ID,
            data_egress_class="external_provider",
            connection_type_id="fixture.connection",
        )
        binding_schema_version = 2
    else:
        provider_id = "fixture.web"
        schema_id = SEQUENTIAL_WEB_SEARCH_BINDING_SCHEMA_ID
        steward = WEB_SEARCH_CONTRACT_STEWARD_PLUGIN_ID
        contract_id = WEB_SEARCH_CONTRACT_ID
        contract_digest = WEB_SEARCH_CONTRACT_DIGEST
        authority = WebSearchAuthorityScope.from_parts(
            provider_id=provider_id,
            provider_plugin_id=TOOL_PLUGIN_ID,
            provider_class="cloud_api",
            model_id=TOOL_MODEL_ID,
            data_egress_class="external_provider",
            connection_type_id="fixture.connection",
        )
        binding_schema_version = 1
    binding = SequentialNativeToolBinding(
        {
            "schema_id": schema_id,
            "schema_version": binding_schema_version,
            "capability_name": capability_name,
            "provider_id": provider_id,
            "provider_plugin_id": TOOL_PLUGIN_ID,
            "model_id": TOOL_MODEL_ID,
            "activated_manifest_digest": MANIFEST_DIGEST,
            "runtime_artifact_revision": RUNTIME_REVISION,
            "contract_steward_plugin_id": steward,
            "contract_id": contract_id,
            "contract_digest": contract_digest,
            "runtime_sidecar_steward_plugin_id": steward,
            "runtime_sidecar_contract_id": contract_id,
            "runtime_sidecar_contract_digest": contract_digest,
            "provider_class": "cloud_api",
            "data_egress_class": "external_provider",
            "connection_type_id": "fixture.connection",
            "authority_scope_schema_id": authority.schema_id,
            "authority_scope_digest": authority.digest,
        }
    )
    resolved = SimpleNamespace(provider=SimpleNamespace(risk_class=RiskClass.HIGH))
    return PreparedSequentialNativeTool(
        binding=binding,
        authority_scope=authority,
        resolved=resolved,
    )


class _AllowingVerifier:
    def verify(self, *, authorization_header: str | None) -> LocalHttpCommandAuthorityDecision:
        del authorization_header
        return LocalHttpCommandAuthorityDecision(
            allowed=True,
            reason="allowed",
            authority_scope="test",
        )

    def idempotency_key_collides_with_authority(self, *, idempotency_key: str) -> bool:
        del idempotency_key
        return False


if __name__ == "__main__":
    unittest.main()
